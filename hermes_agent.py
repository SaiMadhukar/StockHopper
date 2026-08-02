import asyncio, json, logging, os, subprocess
from datetime import datetime, timezone
from openai import OpenAI
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamablehttp_client
 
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
# AGENT_MODEL drives the tool-calling loop (Chroma/Obsidian/scheduler).
# Set this to whatever passed the tool_calls curl test with a real,
# populated tool_calls array — confirmed so far: Gemma. Swap in the
# uncensored model here ONLY after it passes the identical test; until
# then it stays on CHAT_MODEL duty where tool-calling isn't required.
AGENT_MODEL = "mlx-community--gemma-4-e4b-it-4bit"
CHAT_MODEL = "TheCluster--Qwen3.5-9B-Claude-4.6-HighIQ-INSTRUCT-HERETIC-UNCENSORED-MLX-mxfp8"  # confirm exact name in oMLX dashboard

USER_MD_PATH = "/Users/madhukar/HermesVault/00_System/USER.md"  # confirmed real vault path
 
# A process launched via Automator/nohup inherits a minimal PATH, not your
# interactive shell's. Fix: give the chroma subprocess an explicit PATH that
# includes Homebrew's bin dir, regardless of what this process started with.
_MCP_SUBPROCESS_ENV = {
    **os.environ,
    "PATH": "/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
}
 
# CORRECTION, round 2: this Obsidian plugin ("Local REST API with MCP" by
# Adam Coddington, v5.1.0+) speaks MCP natively over HTTP — no subprocess
# bridge needed at all. Confirmed via curl: the plugin's own HTTP server
# (not HTTPS, avoiding the self-signed cert entirely) is live and
# authenticated at port 27123. This eliminates the uvx/mcp-obsidian layer
# completely — no npx, no uvx, no PATH resolution, nothing that can be
# "not found" anymore, because there's no subprocess to find.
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
 
NATIVE_TOOLS = [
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
]
 
def mcp_tool_to_openai(tool):
    return {"type": "function", "function": {
        "name": tool.name, "description": tool.description or "",
        "parameters": tool.inputSchema}}
 
def call_native_tool(name, args):
    if name == "schedule_task":
        tid = tasks_db.add_task(args["description"], args["due_utc"])
        return json.dumps({"task_id": tid, "status": "scheduled"})
    if name == "list_tasks":
        return json.dumps(tasks_db.list_pending())
    if name == "cancel_task":
        ok = tasks_db.cancel_task(args["task_id"])
        return json.dumps({"cancelled": ok})
    return json.dumps({"error": f"unknown native tool {name}"})
 
 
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
 
                # stdio_client yields (read, write); streamablehttp_client yields
                # (read, write, get_session_id) — only the first two matter here,
                # so unpacking the first two elements works for both transports.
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
                            "(schedule_task, list_tasks, cancel_task) will be available")
        return self
 
    async def __aexit__(self, *exc):
        for ctx in reversed(self._contexts):
            await ctx.__aexit__(*exc)
 
    async def all_tools(self):
        tools = list(NATIVE_TOOLS)
        for session in self.sessions.values():
            tools += [mcp_tool_to_openai(t) for t in (await session.list_tools()).tools]
        return tools
 
    async def call_tool(self, name, args):
        if name in ("schedule_task", "list_tasks", "cancel_task"):
            return call_native_tool(name, args)
        session = self.sessions[self.tool_index[name]]
        result = await session.call_tool(name, args)
        return result.content[0].text if result.content else ""
 
    def system_prompt(self):
        with open(USER_MD_PATH) as f:
            user_rules = f.read()
        now = datetime.now(timezone.utc).isoformat()
        return (
            f"You are Hermes, a personal local assistant. Current UTC time: {now}.\n"
            f"You have tools to search Reddit/news evidence (Chroma), read/write "
            f"an Obsidian research vault, and schedule reminders. Answer only from "
            f"retrieved context when discussing stocks or evidence; if the context "
            f"doesn't contain it, say so. For scheduling, always convert relative "
            f"times ('remind me in an hour') to an absolute due_utc using the "
            f"current time above.\n\n---\n{user_rules}"
        )
 
    async def run(self, user_msg: str, model: str = AGENT_MODEL) -> str:
        """model defaults to AGENT_MODEL (verified tool-calling). Pass
        model=CHAT_MODEL explicitly for turns that don't need tools, once
        you've decided how you want to route between the two."""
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
 