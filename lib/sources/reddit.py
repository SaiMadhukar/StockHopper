"""lib/sources/reddit.py - SENTIMENT MAGNITUDE ONLY. Never a factual source.

Hard rule: this adapter may only emit facts with kind='market' and
field='sentiment_*'. If it ever emits a financial fact, validate.py rejects it.
Reddit sentiment has poor documented predictive power at 90-day horizons;
F-sentiment is weighted low deliberately. Do not raise it because it feels informative.
"""
from __future__ import annotations
import time
from datetime import datetime, timezone
import praw

source_kind = "social"; reliability = 0.30
ALLOWED_FACT_FIELDS = {"sentiment_volume", "sentiment_polarity", "sentiment_velocity"}

def client(cid: str, secret: str, ua: str):
    return praw.Reddit(client_id=cid, client_secret=secret, user_agent=ua)

def scan(rd, subs: list[str], ticker: str, limit: int = 40, sleep_s: float = 3.0):
    """Sequential, not concurrent. PRAW self-throttles; the sleep is belt-and-braces."""
    out = []
    for sub in subs:
        try:
            for post in rd.subreddit(sub).search(ticker, limit=limit, sort="new"):
                out.append({
                    "source_id": f"S:reddit-{sub}-{post.id}",
                    "url": f"https://reddit.com{post.permalink}",
                    "subreddit": sub,
                    "posted_on": datetime.fromtimestamp(post.created_utc, timezone.utc)
                                 .date().isoformat(),
                    "score": post.score,
                    "title": post.title,
                    "text": (post.selftext or "")[:1500],
                })
        except Exception as e:
            out.append({"error": str(e), "subreddit": sub})
        time.sleep(sleep_s)
    return out
