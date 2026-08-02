import asyncio, calendar, json, logging, os, re, subprocess, threading, time
from datetime import datetime, timezone
from pathlib import Path

import feedparser
import requests
import yaml
from bs4 import BeautifulSoup
from openai import OpenAI
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamablehttp_client

from core import config_loader
from core.contracts import HarvestRequest
from sources.reddit import state_db
from sources.reddit.reddit_harvest import run_harvest
from scheduler import tasks_db

def _keychain(service: str) -> str:
    return subprocess.check_output(
        ["security", "find-generic-password", "-a", "hermes", "-s", service, "-w"]
    ).decode().strip()

# --- oMLX connection ---------------------------------------------------
OMLX_BASE_URL = "http://localhost:8000/v1"
OMLX_API_KEY = _keychain("omlx_api_key")
LOCAL_LLM = OpenAI(base_url=OMLX_BASE_URL, api_key=OMLX_API_KEY)

# --- Model roles ---------------------------------------------------------
AGENT_MODEL = "mlx-community--gemma-4-e4b-it-4bit"
CHAT_MODEL = "TheCluster--Qwen3.5-9B-Claude-4.6-HighIQ-INSTRUCT-HERETIC-UNCENSORED-MLX-mxfp8"

USER_MD_PATH = "/Users/madhukar/HermesVault/00_System/USER.md"

_MCP_SUBPROCESS_ENV = {
    **os.environ,
    "PATH": "/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
}

OBSIDIAN_API_KEY = _keychain("obsidian_api_key")
OBSIDIAN_MCP_URL = "http://127.0.0.1:27123/mcp/"

MCP_SERVERS = {
    "obsidian": {"type": "http", "url": OBSIDIAN_MCP_URL,
                 "headers": {"Authorization": f"Bearer {OBSIDIAN_API_KEY}"}},
    "chroma":   {"type": "stdio", "params": StdioServerParameters(
                    command="/opt/homebrew/bin/uvx", args=["chroma-mcp",
                    "--path", "/Users/madhukar/hermes/chroma"],
                    env=_MCP_SUBPROCESS_ENV)},
}

# --- Config paths --------------------------------------------------------
WATCHLIST_FILE = config_loader.WATCHLIST_FILE
GROUPS_FILE = config_loader.GROUPS_FILE

# --- Reddit quick-fetch constants ----------------------------------------
_REDDIT_UA = "hermes-research-bot/1.0 (personal use; contact: saimadhukarsomu@gmail.com)"
_REDDIT_HEADERS = {"User-Agent": _REDDIT_UA}
_FETCH_TIMEOUT = 15

# ---------------------------------------------------------------------------
#  NATIVE TOOLS — everything the LLM can call without an MCP server
# ---------------------------------------------------------------------------
NATIVE_TOOLS = [
    # --- Scheduling ---
    {"type": "function", "function": {
        "name": "schedule_task",
        "description": "Create a reminder that will be pushed to the user via Telegram at a future time.",
        "parameters": {"type": "object", "properties": {
            "description": {"type": "string"},
            "due_utc": {"type": "integer", "description": "Unix epoch seconds (UTC) when this is due."},
        }, "required": ["description", "due_utc"]}}},
    {"type": "function", "function": {
        "name": "list_tasks",
        "description": "List all pending reminders/tasks.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "cancel_task",
        "description": "Cancel a pending task by its id.",
        "parameters": {"type": "object", "properties": {
            "task_id": {"type": "integer"}}, "required": ["task_id"]}}},

    # --- Watchlist management ---
    {"type": "function", "function": {
        "name": "list_watchlist",
        "description": "Show all stock tickers currently on the watchlist.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "add_ticker",
        "description": "Add a stock ticker to the watchlist so Reddit posts mentioning it get harvested.",
        "parameters": {"type": "object", "properties": {
            "ticker": {"type": "string", "description": "Stock ticker symbol, e.g. AAPL"},
        }, "required": ["ticker"]}}},
    {"type": "function", "function": {
        "name": "remove_ticker",
        "description": "Remove a stock ticker from the watchlist.",
        "parameters": {"type": "object", "properties": {
            "ticker": {"type": "string", "description": "Stock ticker symbol to remove"},
        }, "required": ["ticker"]}}},

    # --- Reddit group management ---
    {"type": "function", "function": {
        "name": "list_reddit_groups",
        "description": "Show all configured Reddit groups and their subreddits.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "add_subreddit",
        "description": "Add a subreddit to a Reddit group. Creates the group if it doesn't exist.",
        "parameters": {"type": "object", "properties": {
            "group": {"type": "string", "description": "Group name, e.g. 'core', 'ticker', or a new group name"},
            "subreddit": {"type": "string", "description": "Subreddit name without r/, e.g. 'stocks'"},
        }, "required": ["group", "subreddit"]}}},
    {"type": "function", "function": {
        "name": "remove_subreddit",
        "description": "Remove a subreddit from a Reddit group.",
        "parameters": {"type": "object", "properties": {
            "group": {"type": "string", "description": "Group name"},
            "subreddit": {"type": "string", "description": "Subreddit name to remove"},
        }, "required": ["group", "subreddit"]}}},

    # --- Reddit fetching & harvesting ---
    {"type": "function", "function": {
        "name": "fetch_reddit_posts",
        "description": (
            "Quick-fetch the latest posts from Reddit. Can fetch by subreddit name, "
            "by group name (fetches all subs in that group), or filter by a stock ticker. "
            "Returns up to 10 posts with their top comments. This is a fast read-only fetch — "
            "it does NOT go through the full harvest pipeline or dedup."
        ),
        "parameters": {"type": "object", "properties": {
            "subreddit": {"type": "string", "description": "Single subreddit name, e.g. 'wallstreetbets'. Optional if group is provided."},
            "group": {"type": "string", "description": "Reddit group name (e.g. 'core', 'ticker'). Optional if subreddit is provided."},
            "ticker": {"type": "string", "description": "Optional stock ticker to filter posts by, e.g. 'NVDA'. Only returns posts mentioning this ticker."},
        }}}},
    {"type": "function", "function": {
        "name": "trigger_harvest",
        "description": (
            "Trigger a full Reddit harvest run (with dedup, enrichment, and storage). "
            "Runs in the background — returns immediately with a confirmation. "
            "Use this for scheduled or thorough scraping. Use fetch_reddit_posts for quick lookups."
        ),
        "parameters": {"type": "object", "properties": {
            "group": {"type": "string", "description": "Reddit group to harvest, e.g. 'test', 'core', 'breadth', 'ticker'"},
            "max_posts": {"type": "integer", "description": "Max posts to enrich this run (default 10)"},
        }, "required": ["group"]}}},

    # --- Harvest history ---
    {"type": "function", "function": {
        "name": "harvest_history",
        "description": "Show recent harvest run history — when they ran, how many posts were found, status, etc.",
        "parameters": {"type": "object", "properties": {
            "limit": {"type": "integer", "description": "Number of recent runs to show (default 10)"},
            "group": {"type": "string", "description": "Optional: filter history to a specific group"},
        }}}},

    # --- General-purpose Reddit search ---
    {"type": "function", "function": {
        "name": "search_reddit",
        "description": (
            "Search Reddit for ANY topic — not limited to stocks. Use this when the user asks a question "
            "you don't know the answer to, or when they want opinions/discussions/recommendations from Reddit. "
            "Searches via Reddit's search RSS feed and returns top results with comments. "
            "Good for: product recommendations, tech questions, how-tos, opinions, comparisons, "
            "troubleshooting, news, or anything people discuss on Reddit."
        ),
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "Search query, e.g. 'best mechanical keyboard 2026' or 'how to fix macOS sleep issue'"},
            "subreddit": {"type": "string", "description": "Optional: limit search to a specific subreddit, e.g. 'MechanicalKeyboards'"},
            "sort": {"type": "string", "enum": ["relevance", "hot", "top", "new", "comments"], "description": "Sort order (default: relevance)"},
            "limit": {"type": "integer", "description": "Max results to return (default 10, max 10)"},
        }, "required": ["query"]}}},
]

_NATIVE_TOOL_NAMES = {t["function"]["name"] for t in NATIVE_TOOLS}


# ---------------------------------------------------------------------------
#  Tool implementations
# ---------------------------------------------------------------------------

def _load_watchlist_yaml() -> list[str]:
    data = yaml.safe_load(WATCHLIST_FILE.read_text()) or {}
    return data.get("watchlist", [])


def _save_watchlist_yaml(tickers: list[str]):
    WATCHLIST_FILE.write_text(yaml.dump({"watchlist": sorted(tickers)}, default_flow_style=True))


def _load_groups_yaml() -> dict:
    data = yaml.safe_load(GROUPS_FILE.read_text()) or {}
    return data.get("groups", {})


def _save_groups_yaml(groups: dict):
    GROUPS_FILE.write_text(yaml.dump({"groups": groups}, default_flow_style=False, sort_keys=False))


def _html_to_text(html: str, max_chars: int = None) -> str:
    if not html:
        return ""
    text = BeautifulSoup(html, "lxml").get_text(" ", strip=True)
    return text[:max_chars] if max_chars else text


def _quick_fetch_rss(subs: list[str], ticker: str = None, limit: int = 10) -> list[dict]:
    """Fetch latest posts from subreddit(s) via RSS. No throttle state, no dedup.
    Returns up to `limit` posts with title, text, comments, tickers found."""
    sub_path = "+".join(subs)
    url = f"https://www.reddit.com/r/{sub_path}/new/.rss?limit=50"
    try:
        resp = requests.get(url, headers=_REDDIT_HEADERS, timeout=_FETCH_TIMEOUT)
        resp.raise_for_status()
    except requests.RequestException as e:
        return [{"error": f"Failed to fetch RSS: {e}"}]

    feed = feedparser.parse(resp.content)
    watchlist = _load_watchlist_yaml()
    ticker_upper = ticker.upper() if ticker else None
    if ticker_upper and ticker_upper not in [w.upper() for w in watchlist]:
        watchlist.append(ticker_upper)

    post_id_re = re.compile(r'/comments/([a-z0-9]+)/')
    results = []
    for entry in feed.entries:
        title = getattr(entry, "title", "") or ""
        selftext = _html_to_text(getattr(entry, "summary", "") or "", 2000)
        combined = f"{title} {selftext}".upper()

        if ticker_upper and ticker_upper not in combined:
            if f"${ticker_upper}" not in combined:
                continue

        link = getattr(entry, "link", "") or ""
        m = post_id_re.search(link)
        post_id = m.group(1) if m else ""

        parsed = getattr(entry, "published_parsed", None) or getattr(entry, "updated_parsed", None)
        created_utc = calendar.timegm(parsed) if parsed else int(time.time())

        subreddit = ""
        for s in subs:
            if f"/r/{s}/" in link:
                subreddit = s
                break

        found_tickers = []
        for w in watchlist:
            wu = w.upper()
            if re.search(rf'\b{re.escape(wu)}\b', combined) or f"${wu}" in combined:
                found_tickers.append(wu)

        results.append({
            "post_id": post_id,
            "subreddit": subreddit,
            "title": title,
            "selftext": selftext[:500],
            "url": link,
            "created_utc": created_utc,
            "created_at": datetime.fromtimestamp(created_utc, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "tickers": sorted(set(found_tickers)),
        })
        if len(results) >= limit:
            break

    # Fetch comments for up to the first 3 posts (to stay fast)
    for post in results[:3]:
        if not post.get("url"):
            continue
        comment_url = post["url"].rstrip("/") + "/.rss?sort=top"
        try:
            cresp = requests.get(comment_url, headers=_REDDIT_HEADERS, timeout=_FETCH_TIMEOUT)
            cresp.raise_for_status()
            cfeed = feedparser.parse(cresp.content)
            comment_entries = [
                e for e in cfeed.entries
                if (getattr(e, "link", "") or "").rstrip("/") != post["url"].rstrip("/")
            ]
            comments = []
            for i, ce in enumerate(comment_entries[:5]):
                text = _html_to_text(getattr(ce, "summary", ""), 500)
                if text:
                    comments.append({"rank": i + 1, "text": text})
            post["top_comments"] = comments
            time.sleep(2)  # brief pause between comment fetches
        except Exception:
            post["top_comments"] = []

    return results


def _search_reddit(query: str, subreddit: str = None, sort: str = "relevance", limit: int = 10) -> list[dict]:
    """Search Reddit via its search RSS feed. Returns posts with comments.
    Works for any topic — not limited to stocks."""
    limit = min(limit, 10)
    q_encoded = requests.utils.quote(query)
    if subreddit:
        url = f"https://www.reddit.com/r/{subreddit}/search/.rss?q={q_encoded}&sort={sort}&restrict_sr=on&limit=25"
    else:
        url = f"https://www.reddit.com/search/.rss?q={q_encoded}&sort={sort}&limit=25"

    try:
        resp = requests.get(url, headers=_REDDIT_HEADERS, timeout=_FETCH_TIMEOUT)
        resp.raise_for_status()
    except requests.RequestException as e:
        return [{"error": f"Reddit search failed: {e}"}]

    feed = feedparser.parse(resp.content)
    results = []
    for entry in feed.entries[:limit]:
        title = getattr(entry, "title", "") or ""
        selftext = _html_to_text(getattr(entry, "summary", "") or "", 2000)
        link = getattr(entry, "link", "") or ""
        parsed = getattr(entry, "published_parsed", None) or getattr(entry, "updated_parsed", None)
        created_utc = calendar.timegm(parsed) if parsed else int(time.time())

        # Extract subreddit from link
        sub_match = re.search(r'/r/([^/]+)/', link)
        sub_name = sub_match.group(1) if sub_match else ""

        results.append({
            "title": title,
            "subreddit": sub_name,
            "selftext": selftext[:800],
            "url": link,
            "created_at": datetime.fromtimestamp(created_utc, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        })

    # Fetch comments for top 3 results
    for post in results[:3]:
        if not post.get("url"):
            continue
        comment_url = post["url"].rstrip("/") + "/.rss?sort=top"
        try:
            cresp = requests.get(comment_url, headers=_REDDIT_HEADERS, timeout=_FETCH_TIMEOUT)
            cresp.raise_for_status()
            cfeed = feedparser.parse(cresp.content)
            comment_entries = [
                e for e in cfeed.entries
                if (getattr(e, "link", "") or "").rstrip("/") != post["url"].rstrip("/")
            ]
            comments = []
            for i, ce in enumerate(comment_entries[:5]):
                text = _html_to_text(getattr(ce, "summary", ""), 500)
                if text:
                    comments.append({"rank": i + 1, "text": text})
            post["top_comments"] = comments
            time.sleep(2)
        except Exception:
            post["top_comments"] = []

    return results


def _trigger_harvest_background(group: str, max_posts: int):
    """Run a full harvest in a background thread."""
    def _run():
        try:
            req = HarvestRequest(group=group, max_posts=max_posts, window_min=45, mode="agent")
            result = run_harvest(req)
            logging.info(f"Background harvest done: group={group} status={result.status} "
                         f"enriched={result.posts_enriched}")
        except Exception:
            logging.exception(f"Background harvest failed: group={group}")
    t = threading.Thread(target=_run, daemon=True, name=f"Harvest-{group}")
    t.start()


def _get_harvest_history(limit: int = 10, group: str = None) -> list[dict]:
    state_db.init_state_db()
    with state_db.connect() as conn:
        if group:
            cur = conn.execute(
                "SELECT harvest_run_id, mode, group_name, started_at, ended_at, "
                "posts_enriched, status FROM run_log WHERE group_name = ? "
                "ORDER BY started_at DESC LIMIT ?", (group, limit))
        else:
            cur = conn.execute(
                "SELECT harvest_run_id, mode, group_name, started_at, ended_at, "
                "posts_enriched, status FROM run_log "
                "ORDER BY started_at DESC LIMIT ?", (limit,))
        rows = cur.fetchall()
    return [
        {
            "run_id": r[0], "mode": r[1], "group": r[2],
            "started": datetime.fromtimestamp(r[3], tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if r[3] else None,
            "ended": datetime.fromtimestamp(r[4], tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if r[4] else None,
            "posts_enriched": r[5], "status": r[6],
        }
        for r in rows
    ]


def call_native_tool(name, args):
    try:
        # --- Scheduling ---
        if name == "schedule_task":
            tid = tasks_db.add_task(args["description"], args["due_utc"])
            return json.dumps({"task_id": tid, "status": "scheduled"})
        if name == "list_tasks":
            return json.dumps(tasks_db.list_pending())
        if name == "cancel_task":
            ok = tasks_db.cancel_task(args["task_id"])
            return json.dumps({"cancelled": ok})

        # --- Watchlist ---
        if name == "list_watchlist":
            return json.dumps({"watchlist": _load_watchlist_yaml()})
        if name == "add_ticker":
            ticker = args["ticker"].upper().strip()
            wl = _load_watchlist_yaml()
            if ticker in [w.upper() for w in wl]:
                return json.dumps({"status": "already_exists", "watchlist": wl})
            wl.append(ticker)
            _save_watchlist_yaml(wl)
            return json.dumps({"status": "added", "ticker": ticker, "watchlist": sorted(wl)})
        if name == "remove_ticker":
            ticker = args["ticker"].upper().strip()
            wl = _load_watchlist_yaml()
            new_wl = [w for w in wl if w.upper() != ticker]
            if len(new_wl) == len(wl):
                return json.dumps({"status": "not_found", "ticker": ticker, "watchlist": wl})
            _save_watchlist_yaml(new_wl)
            return json.dumps({"status": "removed", "ticker": ticker, "watchlist": sorted(new_wl)})

        # --- Reddit groups ---
        if name == "list_reddit_groups":
            groups = _load_groups_yaml()
            summary = {g: info.get("subs", []) for g, info in groups.items()}
            return json.dumps(summary)
        if name == "add_subreddit":
            group = args["group"].strip()
            sub = args["subreddit"].strip().replace("r/", "")
            groups = _load_groups_yaml()
            if group not in groups:
                groups[group] = {"subs": []}
            subs = groups[group].get("subs", [])
            if sub.lower() in [s.lower() for s in subs]:
                return json.dumps({"status": "already_exists", "group": group, "subreddit": sub, "subs": subs})
            subs.append(sub)
            groups[group]["subs"] = subs
            _save_groups_yaml(groups)
            return json.dumps({"status": "added", "group": group, "subreddit": sub, "subs": subs})
        if name == "remove_subreddit":
            group = args["group"].strip()
            sub = args["subreddit"].strip().replace("r/", "")
            groups = _load_groups_yaml()
            if group not in groups:
                return json.dumps({"status": "group_not_found", "group": group})
            subs = groups[group].get("subs", [])
            new_subs = [s for s in subs if s.lower() != sub.lower()]
            if len(new_subs) == len(subs):
                return json.dumps({"status": "not_found", "group": group, "subreddit": sub, "subs": subs})
            groups[group]["subs"] = new_subs
            _save_groups_yaml(groups)
            return json.dumps({"status": "removed", "group": group, "subreddit": sub, "subs": new_subs})

        # --- Reddit fetch & harvest ---
        if name == "fetch_reddit_posts":
            subreddit = args.get("subreddit", "").strip()
            group = args.get("group", "").strip()
            ticker = args.get("ticker", "").strip() or None

            if not subreddit and not group:
                return json.dumps({"error": "Provide either 'subreddit' or 'group' (or both)."})

            subs = []
            if group:
                groups = _load_groups_yaml()
                if group not in groups:
                    return json.dumps({"error": f"Unknown group '{group}'. Available: {list(groups.keys())}"})
                subs = groups[group].get("subs", [])
            if subreddit:
                if subreddit not in subs:
                    subs = [subreddit]  # specific sub overrides group if both given

            posts = _quick_fetch_rss(subs, ticker=ticker, limit=10)
            return json.dumps({"subreddits": subs, "ticker_filter": ticker, "posts": posts, "count": len(posts)})

        if name == "trigger_harvest":
            group = args["group"].strip()
            max_posts = args.get("max_posts", 10)
            groups = _load_groups_yaml()
            if group not in groups:
                return json.dumps({"error": f"Unknown group '{group}'. Available: {list(groups.keys())}"})
            _trigger_harvest_background(group, max_posts)
            return json.dumps({
                "status": "started",
                "group": group,
                "max_posts": max_posts,
                "message": f"Harvest for '{group}' started in background. Use harvest_history to check results."
            })

        # --- Harvest history ---
        if name == "harvest_history":
            limit = args.get("limit", 10)
            group = args.get("group")
            runs = _get_harvest_history(limit=limit, group=group)
            return json.dumps({"runs": runs, "count": len(runs)})

        # --- General Reddit search ---
        if name == "search_reddit":
            query = args["query"]
            subreddit = args.get("subreddit", "").strip() or None
            sort = args.get("sort", "relevance")
            limit = min(args.get("limit", 10), 10)
            posts = _search_reddit(query, subreddit=subreddit, sort=sort, limit=limit)
            return json.dumps({"query": query, "subreddit": subreddit, "sort": sort, "results": posts, "count": len(posts)})

        return json.dumps({"error": f"unknown native tool {name}"})
    except Exception as e:
        logging.exception(f"native tool '{name}' failed")
        return json.dumps({"error": f"tool '{name}' failed: {e}"})


def mcp_tool_to_openai(tool):
    return {"type": "function", "function": {
        "name": tool.name, "description": tool.description or "",
        "parameters": tool.inputSchema}}


class Hermes:
    async def __aenter__(self):
        tasks_db.init_db()
        self.sessions, self.tool_index = {}, {}
        self._contexts = []
        for label, cfg in MCP_SERVERS.items():
            logging.info(f"Hermes: connecting MCP server '{label}' (type={cfg['type']})")
            try:
                if cfg["type"] == "stdio":
                    ctx = stdio_client(cfg["params"])
                elif cfg["type"] == "http":
                    ctx = streamablehttp_client(cfg["url"], headers=cfg.get("headers"))
                else:
                    raise ValueError(f"unknown MCP server type for '{label}': {cfg['type']!r}")

                conn = await asyncio.wait_for(ctx.__aenter__(), timeout=30)
                self._contexts.append(ctx)
                read, write = conn[0], conn[1]

                session_ctx = ClientSession(read, write)
                session = await asyncio.wait_for(session_ctx.__aenter__(), timeout=30)
                self._contexts.append(session_ctx)
                logging.info(f"Hermes: '{label}' connected, sending MCP initialize")
                await asyncio.wait_for(session.initialize(), timeout=30)
                logging.info(f"Hermes: '{label}' initialized, listing tools")
                tools = (await asyncio.wait_for(session.list_tools(), timeout=30)).tools
                for t in tools:
                    self.tool_index[t.name] = label
                self.sessions[label] = session
                logging.info(f"Hermes: '{label}' ready — {len(tools)} tool(s): "
                             f"{[t.name for t in tools]}")
            except asyncio.TimeoutError:
                logging.error(f"Hermes: MCP server '{label}' timed out after 30s — "
                               f"check whether its target service is reachable "
                               f"(e.g. Obsidian app running with Local REST API plugin "
                               f"enabled for 'obsidian').")
            except Exception as e:
                logging.error(f"Hermes: MCP server '{label}' failed to connect: {e} — "
                               f"continuing without it. Tools from this server won't "
                               f"be available.")
        if not self.sessions:
            logging.warning("Hermes: no MCP servers connected — only native tools "
                            "will be available")
        return self

    async def __aexit__(self, *exc):
        for ctx in reversed(self._contexts):
            await ctx.__aexit__(*exc)

    async def all_tools(self):
        tools = list(NATIVE_TOOLS)
        dead = []
        for label, session in self.sessions.items():
            try:
                tools += [mcp_tool_to_openai(t) for t in (await session.list_tools()).tools]
            except Exception as e:
                logging.error(f"Hermes: MCP server '{label}' died mid-session: {e} — "
                               f"dropping it from this run")
                dead.append(label)
        for label in dead:
            del self.sessions[label]
            self.tool_index = {k: v for k, v in self.tool_index.items() if v != label}
        return tools

    async def call_tool(self, name, args):
        if name in _NATIVE_TOOL_NAMES:
            return call_native_tool(name, args)
        label = self.tool_index.get(name)
        if not label or label not in self.sessions:
            return json.dumps({"error": f"tool '{name}' unavailable — its MCP server is not connected"})
        try:
            session = self.sessions[label]
            result = await session.call_tool(name, args)
            return result.content[0].text if result.content else ""
        except Exception as e:
            logging.error(f"Hermes: tool '{name}' call failed on MCP server '{label}': {e}")
            return json.dumps({"error": f"tool '{name}' failed: {e}"})

    def system_prompt(self):
        with open(USER_MD_PATH) as f:
            user_rules = f.read()
        now = datetime.now(timezone.utc).isoformat()
        watchlist = _load_watchlist_yaml()
        groups = list(_load_groups_yaml().keys())
        return (
            f"You are Hermes, a personal assistant. Current UTC time: {now}.\n\n"
            f"CURRENT WATCHLIST: {', '.join(watchlist)}\n"
            f"REDDIT GROUPS: {', '.join(groups)}\n\n"
            f"You can:\n"
            f"- Manage the stock watchlist (add/remove tickers)\n"
            f"- Manage Reddit groups (add/remove subreddits)\n"
            f"- Fetch latest Reddit posts by subreddit, group, or stock ticker\n"
            f"- Trigger full harvest runs and view their history\n"
            f"- Schedule reminders\n"
            f"- Search evidence via Chroma and read/write Obsidian vault (when available)\n"
            f"- **Search Reddit for ANY topic** using search_reddit\n\n"
            f"IMPORTANT: When you don't know the answer to a question, or the user asks for "
            f"recommendations, opinions, comparisons, troubleshooting help, or anything you're "
            f"unsure about — use search_reddit to find relevant Reddit discussions. Something "
            f"from Reddit is better than nothing. Summarize what you find and cite which "
            f"subreddit/post it came from.\n\n"
            f"For fetch_reddit_posts: use 'subreddit' for a single sub, 'group' for all subs "
            f"in a configured group, and 'ticker' to filter by stock. You can combine group+ticker.\n"
            f"For scheduling, convert relative times ('remind me in an hour') to absolute "
            f"due_utc using the current time above.\n\n---\n{user_rules}"
        )

    async def run(self, user_msg: str, model: str = AGENT_MODEL) -> str:
        tools = await self.all_tools()
        messages = [{"role": "system", "content": self.system_prompt()},
                    {"role": "user", "content": user_msg}]
        for _ in range(6):
            resp = LOCAL_LLM.chat.completions.create(
                model=model, messages=messages, tools=tools, temperature=0.0)
            msg = resp.choices[0].message
            if not msg.tool_calls:
                return msg.content
            messages.append(msg)
            for call in msg.tool_calls:
                args = json.loads(call.function.arguments)
                result = await self.call_tool(call.function.name, args)
                messages.append({"role": "tool", "tool_call_id": call.id, "content": result})
        return "Ran out of tool-call budget on that one — try narrowing the question."
