"""
reddit_harvest.py — Stage 2 orchestrator.

This file owns NO HTTP calls (reddit_client.py does that) and NO storage
format decisions (storage.py / contracts.py do that). Its only job is to
wire the pieces together in the right order and turn failures into a
well-formed HarvestResult instead of a raised exception, so a caller
(the CLI today, Hermes later) always gets a structured answer back.

Public entry point: run_harvest(request: HarvestRequest) -> HarvestResult
"""
import argparse
import calendar
import logging
import re
import sys
import time
from datetime import datetime, timezone

from bs4 import BeautifulSoup

from core import paths, config_loader, storage
from core.contracts import HarvestRequest, HarvestResult, PostRecord, ContractError
from core.ticker_extract import extract_tickers
from sources.reddit import state_db, reddit_client

SELFTEXT_MAX_CHARS = 2000
TOP_COMMENTS_N = 5
MIN_REQUEST_INTERVAL_SEC = 62  # confirmed-safe pace against Reddit's comment-RSS endpoint

POST_ID_RE = re.compile(r'/comments/([a-z0-9]+)/')


def _setup_logging() -> None:
    paths.ensure_dirs()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[logging.FileHandler(paths.LOG_PATH), logging.StreamHandler(sys.stdout)],
    )


def _html_to_text(html: str, max_chars: int = None) -> str:
    if not html:
        return ""
    text = BeautifulSoup(html, "lxml").get_text(" ", strip=True)
    return text[:max_chars] if max_chars else text


def _extract_post_id(entry) -> str | None:
    link = getattr(entry, "link", "") or ""
    m = POST_ID_RE.search(link)
    if m:
        return m.group(1)
    entry_id = getattr(entry, "id", "") or ""
    m = POST_ID_RE.search(entry_id)
    return m.group(1) if m else None


def _entry_created_utc(entry) -> int:
    # feedparser's published_parsed/updated_parsed is already a UTC struct_time.
    # time.mktime() would interpret it as LOCAL time and convert using this
    # machine's timezone, silently shifting every timestamp by the local UTC
    # offset. calendar.timegm() treats the struct_time as UTC with no
    # conversion, which is what we actually want here.
    parsed = getattr(entry, "published_parsed", None) or getattr(entry, "updated_parsed", None)
    return calendar.timegm(parsed) if parsed else int(time.time())


def _guess_subreddit(entry, subs: list[str]) -> str:
    link = getattr(entry, "link", "") or ""
    for s in subs:
        if f"/r/{s}/" in link:
            return s
    return subs[0] if subs else ""


def run_harvest(request: HarvestRequest,
                 _discovery_url: str = None,
                 _comment_url_fn=None,
                 _sleep_fn=time.sleep,
                 _cancel_check=None) -> HarvestResult:
    """
    The single harvest entry point. Every trigger — manual CLI, nightly
    scheduler, or the Hermes agent — builds a HarvestRequest and calls this.
    Always returns a HarvestResult; never raises for a bad input or a
    network failure (those become status="failed" with an error message
    instead), so a caller never has to wrap this in its own try/except
    just to keep going.

    _discovery_url, _comment_url_fn, _sleep_fn -- testing hooks only.
    Leave as None/default for real runs.

    _cancel_check -- optional zero-arg callable returning True when the run
    should stop (e.g. threading.Event().is_set). Checked between candidates
    in the enrichment loop only — this is a SOFT, cooperative cancel: a
    request already in flight, or a throttle sleep already started, still
    completes before the check fires. That's deliberate; killing an HTTP
    request or a sleep mid-flight risks leaving reddit_client's global
    _last_request_ts throttle state inconsistent with what actually
    happened. Expect "Stop" to take up to ~65s to actually stop, not be
    instant — surface that in the UI rather than promising instant cancel.
    """
    run_started = datetime.now(timezone.utc)
    harvest_run_id = run_started.strftime("%Y%m%d-%H%M%S")

    result = HarvestResult(
        harvest_run_id=harvest_run_id,
        mode=request.mode,
        group=request.group,
        started_at=run_started.isoformat(),
        window_min_budget=request.window_min,
        max_posts_target=request.max_posts,
    )

    # --- Input contract validation. Bad input -> failed result, never a raised exception. ---
    try:
        request.validate()
    except ContractError as e:
        logging.error(f"invalid HarvestRequest: {e}")
        result.mark_failed(f"invalid_request: {e}")
        result.ended_at = datetime.now(timezone.utc).isoformat()
        return result

    paths.ensure_dirs()
    state_db.init_state_db()

    try:
        subs = config_loader.load_subs(request.group)
        watchlist = config_loader.load_watchlist()
    except (FileNotFoundError, ValueError) as e:
        logging.error(f"config load failed: {e}")
        result.mark_failed(f"config_error: {e}")
        result.ended_at = datetime.now(timezone.utc).isoformat()
        return result

    source_key = f"reddit:{request.group}"
    deadline = time.time() + request.window_min * 60

    date_dir = paths.RAW_REDDIT_DIR / run_started.strftime("%Y-%m-%d")
    run_file = date_dir / f"run_{run_started.strftime('%H%M%S')}.jsonl"
    manifest_file = date_dir / f"run_{run_started.strftime('%H%M%S')}_manifest.json"
    result.output_file = str(run_file)

    with state_db.connect() as conn:
        last_run = state_db.get_last_run(conn, source_key)

        # --- Discovery fetch. Isolated network call, retried internally by reddit_client. ---
        try:
            feed, retries = reddit_client.fetch_discovery_feed(subs, discovery_url=_discovery_url,
                                                                  sleep_fn=_sleep_fn)
            result.requests_made += 1
            result.retries_made += retries
        except reddit_client.FetchError as e:
            logging.exception("discovery feed fetch failed after retries")
            result.mark_failed(f"discovery_fetch_failed: {e}")
            result.ended_at = datetime.now(timezone.utc).isoformat()
            storage.write_manifest(manifest_file, result.to_dict())
            state_db.log_run(conn, harvest_run_id, request.mode, request.group,
                              int(run_started.timestamp()), int(time.time()), 0, "failed")
            return result

        result.posts_discovered = len(feed.entries)
        logging.info(f"[{harvest_run_id}] group={request.group} discovered {len(feed.entries)} candidates")

        # --- Filter candidates: freshness watermark, dedup, ticker gate. Pure logic, no I/O. ---
        candidates = []
        for entry in feed.entries:
            created_utc = _entry_created_utc(entry)
            if created_utc <= last_run:
                break  # sorted newest-first: stop as soon as we hit already-covered territory
            post_id = _extract_post_id(entry)
            if not post_id:
                continue
            if state_db.seen(conn, post_id):
                result.posts_skipped_seen += 1
                continue

            title = getattr(entry, "title", "") or ""
            selftext = _html_to_text(getattr(entry, "summary", "") or "", SELFTEXT_MAX_CHARS)
            subreddit = entry.get("reddit_subreddit") or _guess_subreddit(entry, subs)

            tickers = extract_tickers(f"{title} {selftext}", watchlist)
            if not tickers:
                result.posts_skipped_no_ticker += 1
                continue

            candidates.append({
                "post_id": post_id, "subreddit": subreddit, "title": title,
                "selftext": selftext, "link": entry.link, "created_utc": created_utc,
                "tickers": tickers,
            })
            if len(candidates) >= request.max_posts:
                break

        logging.info(f"[{harvest_run_id}] {len(candidates)} candidates queued for enrichment")

        # newest_utc_committed tracks the freshness watermark independently of `candidates`.
        # It only advances when a post is actually enriched and written — never for a post
        # that was merely selected as a candidate. A post that gets queued but then fails
        # (429s exhausted, window deadline hit, etc.) must NOT be allowed to push last_run
        # past it, or it becomes permanently unreachable: next run's discovery pass would
        # see created_utc <= last_run on that same post and skip it before ever retrying.
        newest_utc_committed = last_run

        # --- Paced enrichment. Each fetch isolated + retried; one post's failure never kills the run. ---
        cancelled = False
        for c in candidates:
            if time.time() >= deadline:
                logging.warning(f"[{harvest_run_id}] window closing — stopping after "
                                 f"{result.posts_enriched}/{len(candidates)}; remainder picked up next run")
                break
            if _cancel_check and _cancel_check():
                logging.info(f"[{harvest_run_id}] cancelled by user after "
                             f"{result.posts_enriched}/{len(candidates)}")
                cancelled = True
                break

            try:
                comment_feed, retries = reddit_client.fetch_comment_feed(
                    c["link"], comment_url_fn=_comment_url_fn, sleep_fn=_sleep_fn)
                result.requests_made += 1
                result.retries_made += retries
            except reddit_client.FetchError as e:
                logging.warning(f"comment fetch failed for post {c['post_id']} after retries: {e}")
                result.errors.append(f"comment_fetch_failed:{c['post_id']}: {e}")
                # Deliberately NOT touching newest_utc_committed here — this post stays
                # eligible for discovery again on the next run.
                if c is not candidates[-1]:
                    _sleep_fn(MIN_REQUEST_INTERVAL_SEC)
                continue

            # Reddit's comment RSS feed lists the submission itself as the FIRST entry,
            # ahead of any real comments (same link as the post's own permalink). Left
            # unfiltered, this duplicates the post's own selftext as "top comment #1"
            # and inflates comment_count by one. Filter it out before selecting/counting.
            comment_entries = [
                e for e in comment_feed.entries
                if (getattr(e, "link", "") or "").rstrip("/") != c["link"].rstrip("/")
            ]

            top_comments = []
            for i, centry in enumerate(comment_entries[:TOP_COMMENTS_N]):
                text = _html_to_text(getattr(centry, "summary", ""), 1000)
                if text:
                    top_comments.append({"text": text, "rank": i + 1})

            record = PostRecord(
                schema_version=1, source="reddit_rss", post_id=c["post_id"],
                subreddit=c["subreddit"], title=c["title"], selftext=c["selftext"],
                url=c["link"], permalink=c["link"], created_utc=c["created_utc"],
                retrieved_at=int(time.time()), tickers=c["tickers"],
                comment_count=len(comment_entries), top_comments=top_comments,
                harvest_run_id=harvest_run_id, harvest_group=request.group, harvest_mode=request.mode,
            )

            storage.write_post_jsonl(run_file, record.to_dict())
            state_db.mark_seen(conn, c["post_id"], c["subreddit"], c["created_utc"])
            result.posts_enriched += 1
            newest_utc_committed = max(newest_utc_committed, c["created_utc"])  # advance only on success
            logging.info(f"[{harvest_run_id}] enriched {result.posts_enriched}/{len(candidates)}: "
                         f"{c['post_id']} ({','.join(c['tickers'])})")

            if c is not candidates[-1]:
                _sleep_fn(MIN_REQUEST_INTERVAL_SEC)

        state_db.set_last_run(conn, source_key, newest_utc_committed)

        if cancelled:
            # Not a failure — partial progress is still saved (newest_utc_committed
            # only advanced past posts that actually succeeded, per the earlier
            # watermark fix), just recorded distinctly from a clean finish.
            result.errors.append("cancelled_by_user")

        result.ended_at = datetime.now(timezone.utc).isoformat()
        result.finalize_status()

        storage.write_manifest(manifest_file, result.to_dict())
        state_db.log_run(conn, harvest_run_id, request.mode, request.group,
                          int(run_started.timestamp()),
                          int(datetime.fromisoformat(result.ended_at).timestamp()),
                          result.posts_enriched, result.status)

    logging.info(f"[{harvest_run_id}] done. status={result.status} "
                 f"enriched={result.posts_enriched} retries={result.retries_made} errors={len(result.errors)}")
    return result


def _parse_args() -> HarvestRequest:
    p = argparse.ArgumentParser(description="Hermes Stage 2 — Reddit RSS harvester")
    p.add_argument("--group", default="test")
    p.add_argument("--mode", default="manual", choices=["manual", "nightly", "agent"])
    p.add_argument("--max-posts", type=int, default=5)
    p.add_argument("--window-min", type=int, default=6)
    args = p.parse_args()
    return HarvestRequest(group=args.group, max_posts=args.max_posts,
                           window_min=args.window_min, mode=args.mode)


if __name__ == "__main__":
    _setup_logging()
    request = _parse_args()
    result = run_harvest(request)
    print(f"\nstatus={result.status}  enriched={result.posts_enriched}  "
          f"retries={result.retries_made}  errors={len(result.errors)}")
    if result.status == "failed":
        sys.exit(1)