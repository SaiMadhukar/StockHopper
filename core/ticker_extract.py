"""
Extracts stock tickers from text, gated against the watchlist.

Bare-word matching alone produces garbage ("A", "IT", "ALL" are all real
tickers), so every candidate — whether written as $NVDA or bare NVDA —
must also appear in the watchlist to count.
"""
import re

DOLLAR_TICKER_RE = re.compile(r'\$([A-Z]{1,5})\b')


def extract_tickers(text: str, watchlist: list[str]) -> list[str]:
    if not text:
        return []

    watchlist_set = {w.upper() for w in watchlist}
    upper_text = text.upper()

    found = set(DOLLAR_TICKER_RE.findall(upper_text))

    for ticker in watchlist_set:
        if re.search(rf'\b{re.escape(ticker)}\b', upper_text):
            found.add(ticker)

    return sorted(t for t in found if t in watchlist_set)