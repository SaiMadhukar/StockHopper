"""lib/cfg.py - one config loader for every entrypoint.

Solves two real problems:
  1. `~/hermes/config.yaml` may be the Hermes FRAMEWORK config, not Hermes-Trader's.
     If so, we look for `hermes.yaml` next to it, then fall back to defaults --
     with a message that says exactly what happened, never a KeyError traceback.
  2. Missing sub-keys should degrade to a documented default, not crash a
     monthly job at 07:00 while you are asleep.
"""
from __future__ import annotations
import os, sys
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:
    yaml = None

ROOT = Path(os.environ.get("HERMES_ROOT", Path.home() / "hermes"))

# Every default here is also documented in the setup doc. Keep them in sync.
DEFAULTS: dict[str, Any] = {
    "context_budget": {"tier0_max_tokens": 6000, "chars_per_token_estimate": 3.6},
    "memory": {"memory_md_max_lines": 200, "dossier_recent_events_max": 8,
               "timeline_full_quarters": 8},
    "pipeline": {"min_sources_per_ticker": 3, "min_factors_scored": 18,
                 "min_quarters": 12, "redteam_min_arguments": 2,
                 "reward_risk_gate": 2.0, "bear_case_min_drawdown": -0.10,
                 "universe_max_active": 60, "max_retries_per_stage": 2},
    "learning": {"cycle_days": 14, "min_resolved_for_attribution": 20,
                 "weight_damping": 0.80, "weight_max_delta_per_cycle": 0.20,
                 "benchmark_default": "SPY", "benchmark_by_sector": {}},
    "git": {"auto_commit": True, "commit_prefix": "hermes"},
}

# Candidate filenames, in priority order.
#
# config.yaml is first by preference. There is no real collision with the
# Hermes FRAMEWORK config, which lives at ~/.hermes/config.yaml -- a different
# directory. hermes.yaml stays in the list only as an escape hatch if you ever
# do end up with two configs fighting over one path.
CANDIDATES = ["config.yaml", "hermes.yaml", "hermes.config.yaml"]

_cache: dict | None = None
_source: str = "<unloaded>"


def _is_trader_config(d: dict) -> bool:
    """Ours has at least one of these top-level sections."""
    return isinstance(d, dict) and bool(
        {"learning", "pipeline", "context_budget"} & set(d))


def load(verbose: bool = False) -> dict:
    global _cache, _source
    if _cache is not None:
        return _cache
    if yaml is None:
        raise SystemExit("pyyaml not installed: pip install pyyaml")

    found: list[tuple[Path, dict]] = []
    for name in CANDIDATES:
        p = ROOT / name
        if not p.exists():
            continue
        try:
            d = yaml.safe_load(p.read_text()) or {}
        except yaml.YAMLError as e:
            print(f"warn: {p} is not valid YAML ({e}); skipping", file=sys.stderr)
            continue
        found.append((p, d))
        if _is_trader_config(d):
            _cache, _source = _merge(DEFAULTS, d), str(p)
            if verbose:
                print(f"config: {_source}")
            return _cache

    # Nothing usable. Say precisely why, then run on defaults rather than die.
    if found:
        p, d = found[0]
        print(f"warn: {p} exists but has no Hermes-Trader sections "
              f"(top-level keys: {sorted(d)[:8]}).", file=sys.stderr)
        print(f"      That looks like the Hermes FRAMEWORK config. "
              f"Put the trader config at {ROOT/'hermes.yaml'} to keep them separate.",
              file=sys.stderr)
    else:
        print(f"warn: no config found in {ROOT} "
              f"(looked for: {', '.join(CANDIDATES)})", file=sys.stderr)
    print("      Falling back to built-in defaults. This is safe but not what "
          "you want long-term.", file=sys.stderr)
    _cache, _source = dict(DEFAULTS), "<defaults>"
    return _cache


def _merge(base: dict, over: dict) -> dict:
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in base.items()}
    for k, v in (over or {}).items():
        out[k] = {**out.get(k, {}), **v} if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def section(name: str, verbose: bool = False) -> dict:
    """Never raises KeyError. Missing sections fall back to DEFAULTS."""
    c = load(verbose)
    if name in c:
        return c[name]
    if name in DEFAULTS:
        print(f"warn: config section '{name}' missing from {_source}; using defaults",
              file=sys.stderr)
        return DEFAULTS[name]
    raise KeyError(f"unknown config section: {name}")


def source() -> str:
    load(); return _source


if __name__ == "__main__":
    import json
    c = load(verbose=True)
    print(f"source: {source()}")
    print(json.dumps({k: c[k] for k in ("pipeline", "learning") if k in c}, indent=2))
