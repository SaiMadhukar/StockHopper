import feedparser, time, sqlite3
from datetime import datetime, timedelta

HEADERS = {"User-Agent": "hermes-research-bot/0.1 (personal use; contact: you@email.com)"}
SUBS = "stocks+investing+wallstreetbets+SecurityAnalysis+ValueInvesting+options+thetagang+Daytrading+RealDayTrading"
WINDOW_MIN = 110          # leave 10 min buffer inside the 10PM-12AM slot
TARGET_POSTS = 95         # not 100 — leaves retry slack
MIN_INTERVAL = 62         # seconds; pad 1/min slightly to avoid edge-of-window 429s

def run_nightly_harvest():
    start = datetime.now()
    deadline = start + timedelta(minutes=WINDOW_MIN)

    # 1. Discovery — one request
    feed = feedparser.parse(
        f"https://www.reddit.com/r/{SUBS}/new/.rss?limit=100",
        request_headers=HEADERS,
    )
    candidates = []
    last_run = get_last_run("reddit")
    for entry in feed.entries:
        created = time.mktime(entry.updated_parsed)
        if created <= last_run:
            break
        post_id = entry.id.split("_")[-1]
        if seen(post_id):
            continue
        tickers = extract_tickers(entry.title + " " + entry.get("content", [{}])[0].get("value", ""))
        if not tickers:
            continue
        candidates.append({"id": post_id, "link": entry.link, "created": created, "tickers": tickers})

    candidates = candidates[:TARGET_POSTS]
    print(f"[{datetime.now()}] {len(candidates)} candidates queued for enrichment")

    # 2. Paced comment enrichment — 1/min
    enriched = 0
    for c in candidates:
        if datetime.now() >= deadline:
            print(f"Window closing — stopping after {enriched}/{len(candidates)}. "
                  f"Remainder picked up next run (dedup unaffected).")
            break

        t0 = time.time()
        record = fetch_comment_rss(c["link"])   # see below
        if record is not None:
            write_raw_record(c, record)
            mark_seen(c["id"])
            enriched += 1

        elapsed = time.time() - t0
        time.sleep(max(0, MIN_INTERVAL - elapsed))

    set_last_run("reddit", start.timestamp())
    print(f"[{datetime.now()}] Nightly harvest done: {enriched} posts enriched")


def fetch_comment_rss(post_permalink, retries=2):
    url = post_permalink.rstrip("/") + "/.rss?sort=top"
    for attempt in range(retries):
        feed = feedparser.parse(url, request_headers=HEADERS)
        if feed.get("status") == 429:
            time.sleep(65)   # eat a full extra minute, then retry once
            continue
        comments = [
            {"author": e.get("author", "unknown"),
             "body": e.get("summary", "")[:500],
             "published": e.get("updated", "")}
            for e in feed.entries[:5]
        ]
        return {"comment_count": len(feed.entries), "top_comments": comments}
    return None