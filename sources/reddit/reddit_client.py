"""
reddit_client.py — the ONLY module in this codebase allowed to make an HTTP
request to reddit.com. Everything else (ticker extraction, storage, state,
orchestration) is pure logic and never touches the network directly.

Separation of concerns:
    - This file: fetch bytes over HTTP, retry transient failures, raise
      typed errors on permanent failure. Knows nothing about posts, tickers,
      or JSONL.
    - reddit_harvest.py: turns those bytes into PostRecords. Knows nothing
      about HTTP, retries, or backoff.
"""
import logging
import time

import feedparser
import requests

USER_AGENT = "hermes-research-bot/1.0 (personal use; contact: saimadhukarsomu@gmail.com)"
HEADERS = {"User-Agent": USER_AGENT}

REQUEST_TIMEOUT_SEC = 15
MAX_ATTEMPTS = 3
BASE_BACKOFF_SEC = 2       # doubles each retry when the server gives us no guidance: 2s, 4s
MAX_HONORED_RETRY_AFTER_SEC = 300   # refuse to blindly sleep more than 5 min on a single fetch;
                                     # beyond this, fail fast and let the run move on / surface it

MIN_REQUEST_INTERVAL_SEC = 65  # global pace across ALL reddit.com requests this process makes —
                                # anonymous RSS appears to be one shared bucket, not per-endpoint,
                                # so discovery and comment fetches draw from the same budget

_last_request_ts: float = 0.0


def _throttle(sleep_fn=time.sleep) -> None:
    """Enforce a minimum gap since the last request THIS PROCESS made to
    reddit.com, no matter which function triggered it."""
    global _last_request_ts
    elapsed = time.monotonic() - _last_request_ts
    if elapsed < MIN_REQUEST_INTERVAL_SEC:
        sleep_fn(MIN_REQUEST_INTERVAL_SEC - elapsed)
    _last_request_ts = time.monotonic()


def _fetch_bytes_with_retry(url: str, sleep_fn=time.sleep) -> tuple[bytes, int]:
    last_exc = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        _throttle(sleep_fn)  # <-- NEW: paced before every attempt, not just after a 429
        try:
            resp = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT_SEC)
            if resp.status_code == 429:
                retry_after = _parse_retry_after(resp)
                logging.warning(
                    f"429 on attempt {attempt}/{MAX_ATTEMPTS} for {url} — "
                    f"server-supplied retry-after: {retry_after!r}s "
                    f"(headers seen: Retry-After={resp.headers.get('Retry-After')!r}, "
                    f"x-ratelimit-remaining={resp.headers.get('x-ratelimit-remaining')!r}, "
                    f"x-ratelimit-reset={resp.headers.get('x-ratelimit-reset')!r})"
                )
                raise RateLimitedError(f"429 rate limited: {url}", retry_after_sec=retry_after)
            resp.raise_for_status()
            return resp.content, attempt - 1
        except (requests.RequestException, FetchError) as e:
            last_exc = e
            if attempt >= MAX_ATTEMPTS:
                break
            if isinstance(e, RateLimitedError) and e.retry_after_sec:  # <-- CHANGED: falsy 0 now falls through
                if e.retry_after_sec > MAX_HONORED_RETRY_AFTER_SEC:
                    logging.warning(
                        f"server asked for {e.retry_after_sec}s, exceeds "
                        f"{MAX_HONORED_RETRY_AFTER_SEC}s cap — failing fast instead of blocking the run"
                    )
                    break
                delay = e.retry_after_sec
            else:
                # No usable guidance (including retry_after_sec == 0, which we no longer trust).
                # Floor at MIN_REQUEST_INTERVAL_SEC — we already know from experience that
                # anything shorter isn't a real recovery window for this endpoint.
                delay = max(MIN_REQUEST_INTERVAL_SEC, BASE_BACKOFF_SEC * (2 ** (attempt - 1)))
                logging.warning(f"fetch attempt {attempt}/{MAX_ATTEMPTS} failed for {url}: {e}")
            sleep_fn(delay)
    raise FetchError(f"all {MAX_ATTEMPTS} attempts failed for {url}: {last_exc}") from last_exc

class FetchError(Exception):
    """A feed could not be fetched after all retry attempts were exhausted."""


class RateLimitedError(FetchError):
    """The server returned 429. Distinct from other failures so callers can
    choose to back off harder or surface it distinctly in the manifest."""

    def __init__(self, message: str, retry_after_sec: float = None):
        super().__init__(message)
        self.retry_after_sec = retry_after_sec


def _parse_retry_after(resp) -> float | None:
    """
    Reads whatever rate-limit guidance the server actually sent, rather than
    guessing. Checks the standard Retry-After header first (seconds or an
    HTTP-date), then falls back to Reddit's own x-ratelimit-reset header
    (seconds until the rate-limit window resets) if present.
    """
    ra = resp.headers.get("Retry-After")
    if ra:
        try:
            return float(ra)
        except ValueError:
            pass  # it's an HTTP-date, not worth parsing for our purposes — fall through

    reset = resp.headers.get("x-ratelimit-reset")
    if reset:
        try:
            return float(reset)
        except ValueError:
            pass

    return None

def fetch_discovery_feed(subs: list[str], discovery_url: str = None, sleep_fn=time.sleep):
    """
    Fetch the combined multireddit 'new' feed for a list of subreddits.

    discovery_url -- test-only override. If set, bypasses HTTP entirely and
                     parses a local file/URL directly (no retry, no network).
                     Leave None for real runs.

    Returns (parsed_feed, retries_used).
    """
    if discovery_url is not None:
        return feedparser.parse(discovery_url), 0

    sub_path = "+".join(subs)
    url = f"https://www.reddit.com/r/{sub_path}/new/.rss?limit=100"
    content, retries = _fetch_bytes_with_retry(url, sleep_fn=sleep_fn)
    return feedparser.parse(content), retries


def fetch_comment_feed(post_link: str, comment_url_fn=None, sleep_fn=time.sleep):
    """
    Fetch a single post's comment feed, sorted by Reddit's own 'top'.

    comment_url_fn -- test-only override, maps post_link -> a local file/URL
                       to parse directly. Leave None for real runs.

    Returns (parsed_feed, retries_used).
    """
    if comment_url_fn is not None:
        return feedparser.parse(comment_url_fn(post_link)), 0

    url = post_link.rstrip("/") + "/.rss?sort=top"
    content, retries = _fetch_bytes_with_retry(url, sleep_fn=sleep_fn)
    return feedparser.parse(content), retries