"""lib/sources/edgar.py - SEC filings. Ground truth: reliability 1.00, wins all conflicts."""
from __future__ import annotations
import httpx
from datetime import datetime

source_kind = "filing"; reliability = 1.00
BASE = "https://data.sec.gov"
FORMS = {"10-K", "10-Q", "8-K", "DEF 14A", "4", "S-3"}

def _hdr(ua: str) -> dict:
    return {"User-Agent": ua, "Accept-Encoding": "gzip, deflate"}

def submissions(cik: str, ua: str) -> dict:
    r = httpx.get(f"{BASE}/submissions/CIK{cik.zfill(10)}.json",
                  headers=_hdr(ua), timeout=30)
    r.raise_for_status(); return r.json()

def companyfacts(cik: str, ua: str) -> dict:
    """XBRL facts -> the raw material for quarters.csv. Deterministic, no parsing LLM."""
    r = httpx.get(f"{BASE}/api/xbrl/companyfacts/CIK{cik.zfill(10)}.json",
                  headers=_hdr(ua), timeout=60)
    r.raise_for_status(); return r.json()

XBRL_MAP = {   # us-gaap tag -> quarters.csv column
    "Revenues": "revenue", "RevenueFromContractWithCustomerExcludingAssessedTax": "revenue",
    "GrossProfit": "gross_profit", "OperatingIncomeLoss": "operating_income",
    "NetIncomeLoss": "net_income",
    "NetCashProvidedByUsedInOperatingActivities": "ocf",
    "PaymentsToAcquirePropertyPlantAndEquipment": "capex",
    "WeightedAverageNumberOfDilutedSharesOutstanding": "shares_diluted",
    "CashAndCashEquivalentsAtCarryingValue": "cash",
    "EarningsPerShareDiluted": "eps_actual",
}

def detect_dilution_risk(subs: dict) -> bool:
    """An active S-3/ATM hard-caps F16_dilution at 2. See graveyard/PLUG.md lesson."""
    recent = subs.get("filings", {}).get("recent", {})
    return any(f in ("S-3", "S-3ASR", "424B5") for f in recent.get("form", []))
