"""lib/sources/robinhood_mcp.py - READ ONLY broker adapter.

Three independent layers prevent trading:
  1. OAuth scope granted at authorization time
  2. allowed_tools/denied_tools in config.yaml
  3. ALLOWED set below, enforced in code
One config typo must never be sufficient to let an agent trade.
"""
from __future__ import annotations
from datetime import datetime, date

source_kind = "broker"; reliability = 0.95

ALLOWED = {"get_quote", "get_options_chain", "get_positions", "get_account"}
DENIED  = {"place_order", "cancel_order", "place_options_order", "transfer_funds"}


class TradingAttemptError(RuntimeError):
    """Raised if anything ever tries to call an order tool. Should never fire."""


def call(client, tool: str, **kwargs):
    if tool in DENIED or tool not in ALLOWED:
        raise TradingAttemptError(f"BLOCKED: {tool} is not read-only")
    return client.call_tool(tool, kwargs)


def snapshot(client, today: date | None = None) -> dict:
    """Normalize MCP responses into schemas/portfolio snapshot shape.

    TODO(day-9): map the live MCP field names into the normalized keys below.
    Field names are intentionally NOT guessed here -- run
    `hermes mcp describe robinhood` first and fill the mapping from the
    actual response, rather than trusting an assumed schema.
    """
    today = today or date.today()
    acct = call(client, "get_account")
    pos = call(client, "get_positions")

    positions = []
    for p in pos:                       # <-- MAP REAL FIELDS HERE
        positions.append({
            "ticker": p["symbol"],
            "quantity": float(p["quantity"]),
            "avg_cost": float(p["average_buy_price"]),
            "market_value": float(p["market_value"]),
            "unrealized_pnl_pct": None,
            "weight_pct": None,
            "days_held": None,
            "opened_on": None,
            "linked_prediction": None,   # filled by the runner from universe.csv
        })
    equity = float(acct["equity"])
    for p in positions:
        p["weight_pct"] = round(p["market_value"] / equity * 100, 2) if equity else 0.0
        p["unrealized_pnl_pct"] = round(
            (p["market_value"] / (p["avg_cost"] * p["quantity"]) - 1) * 100, 2
        ) if p["avg_cost"] and p["quantity"] else None

    return {"schema_version": "1.0.0",
            "snapshot_id": f"PF-{today.isoformat()}",
            "captured_at": datetime.utcnow().isoformat() + "Z",
            "source": "robinhood_mcp_readonly",
            "account": {"total_equity": equity,
                        "cash": float(acct.get("cash", 0)),
                        "buying_power": float(acct.get("buying_power", 0))},
            "positions": positions,
            "derived": {}}
