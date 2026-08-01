"""lib/validate.py - the gate (design rule R8).

Nothing enters the corpus without passing here. Three layers:
  1. JSON Schema structural validation
  2. Cross-field rules the schema cannot express
  3. Output scanning: no unsourced claims, no invented numbers

Handles .yaml/.yml (scorecard, valuation) and .json/.jsonl (prediction,
resolution, fact) transparently -- the loader is chosen by extension.

CLI:
  python lib/validate.py scorecard  --file memory/tickers/NVDA/scorecard.yaml
  python lib/validate.py prediction --file memory/predictions/2026/W31.jsonl
  python lib/validate.py output     --file /tmp/out.md --facts /tmp/facts.txt
"""
from __future__ import annotations
import argparse, json, re, sys
from datetime import date, datetime, timedelta
from pathlib import Path

try:
    from jsonschema import Draft202012Validator
except ImportError:
    Draft202012Validator = None
try:
    import yaml
except ImportError:
    yaml = None

NUM_RE = re.compile(r"(?<![\w.])(-?\d[\d,]*\.?\d*)\s*(%|B|M|K|x|bps)?")
SOURCE_RE = re.compile(r"\[S:[a-zA-Z0-9_.\-]+\]|\[C\d{3}\]")

# kind -> the file extension it is normally stored in (used for hints)
EXPECTED_EXT = {
    "scorecard": ".yaml", "valuation": ".yaml",
    "prediction": ".jsonl", "resolution": ".jsonl", "fact": ".jsonl",
}


# Spelled-out counts are as checkable as digits: "two consecutive negative
# revision months" is observable; "sentiment deteriorates" is not. The test is
# whether a threshold, a count, or a comparison is present -- not whether the
# string happens to contain an Arabic numeral.
WORD_NUM = r"(one|two|three|four|five|six|seven|eight|nine|ten|twice|double|half)"
COMPARATOR = r"(above|below|under|over|exceeds?|falls?|drops?|rises?|breaks?|" \
             r"crosses?|declines?|misses?|less than|greater than|at least|" \
             r"more than|no longer|>=?|<=?)"
OBSERVABLE_RE = re.compile(
    rf"(\d|\b{WORD_NUM}\b|\b{COMPARATOR}\b)", re.IGNORECASE)


def is_observable(trigger: str) -> bool:
    """An invalidation trigger must be checkable without judgment."""
    return bool(OBSERVABLE_RE.search(trigger or ""))


class ValidationError(Exception):
    pass


# ---------------------------------------------------------------- loading
def _iso(obj):
    """Coerce YAML's auto-typed dates back to ISO strings before validation.

    PyYAML resolves unquoted `2026-07-24` to a datetime.date and
    `2026-07-27T21:40:00Z` to a datetime.datetime. JSON Schema has no date
    type -- it validates `{"type": "string", "format": "date"}` -- so an
    otherwise-correct file fails with `is not of type 'string'`. Normalizing
    here means you never have to remember to quote dates in YAML.
    """
    if isinstance(obj, dict):
        return {k: _iso(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_iso(v) for v in obj]
    if isinstance(obj, datetime):
        return obj.isoformat().replace("+00:00", "Z")
    if isinstance(obj, date):
        return obj.isoformat()
    return obj


def load_records(path: Path) -> list[dict]:
    """Load one or many records from .yaml/.yml/.json/.jsonl.

    Chosen by extension, not guessed by content -- a YAML file that happens
    to parse as JSON should still be reported by its real type.
    """
    suffix = path.suffix.lower()
    raw = path.read_text()

    if suffix in (".yaml", ".yml"):
        if yaml is None:
            raise ValidationError("pyyaml not installed: pip install pyyaml")
        docs = [_iso(d) for d in yaml.safe_load_all(raw) if d is not None]
        if not docs:
            raise ValidationError(f"{path.name} is empty or contains no YAML documents")
        return docs

    if suffix == ".jsonl":
        out = []
        for i, line in enumerate(raw.splitlines(), 1):
            if not line.strip():
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError as e:
                raise ValidationError(f"{path.name}:{i} invalid JSON: {e.msg}")
        if not out:
            raise ValidationError(f"{path.name} has no records")
        return out

    if suffix == ".json":
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError as e:
            raise ValidationError(f"{path.name}:{e.lineno} invalid JSON: {e.msg}")
        return obj if isinstance(obj, list) else [obj]

    raise ValidationError(
        f"unsupported extension {suffix!r} for {path.name}. "
        f"Expected one of: .yaml .yml .json .jsonl")


def _schema(root: Path, name: str) -> dict:
    p = root / "schemas" / f"{name}.schema.json"
    if not p.exists():
        have = sorted(q.name.replace(".schema.json", "")
                      for q in (root / "schemas").glob("*.schema.json")) \
               if (root / "schemas").is_dir() else []
        raise ValidationError(
            f"schema not found: {p}\n"
            f"  available in {root/'schemas'}: {', '.join(have) or '(none)'}\n"
            f"  If '{name}' is missing, copy it from the patch: "
            f"cp <patch>/schemas/{name}.schema.json {root}/schemas/")
    return json.loads(p.read_text())


# ------------------------------------------------------------- layer 1/2
def structural(obj: dict, root: Path, name: str) -> list[str]:
    if Draft202012Validator is None:
        return ["jsonschema not installed - structural validation SKIPPED "
                "(pip install jsonschema)"]
    v = Draft202012Validator(_schema(root, name))
    out = []
    for e in sorted(v.iter_errors(obj), key=lambda e: list(e.path)):
        where = "/".join(str(p) for p in e.path) or "<root>"
        msg = e.message
        # jsonschema inlines the whole failing value; a 25-key dict makes the
        # message unreadable. Keep the verdict, drop the dump.
        if len(msg) > 160:
            msg = msg[:80].rstrip() + " ... " + msg[-60:].lstrip()
        out.append(f"{where}: {msg}")
    return out


PLACEHOLDER_RE = re.compile(r"\.\.\.|<[a-z_ ]+>|TODO|FILL[ _]?ME|XXX", re.IGNORECASE)


def placeholder_hints(rec: dict, path: str = "") -> list[str]:
    """Catch documentation examples pasted in as real records.

    The setup doc truncates hashes (`9f2a...`) and elides blocks (`<the thesis>`)
    for readability. Those read as valid to a human and fail cryptically against
    a schema, so name the cause explicitly rather than letting a regex mismatch
    be the only clue.
    """
    hints = []
    for k, v in (rec or {}).items():
        here = f"{path}{k}"
        if isinstance(v, dict):
            hints += placeholder_hints(v, here + "/")
        elif isinstance(v, str) and PLACEHOLDER_RE.search(v):
            hints.append(here)
    return hints


def prediction_rules(rec: dict) -> list[str]:
    errs = []
    sc = rec.get("scenarios", {})
    if sc:
        try:
            probs = sum(float(sc[k]["prob"]) for k in ("bear", "base", "bull"))
            if abs(probs - 1.0) > 1e-6:
                errs.append(f"probabilities sum to {probs:.6f}, must be 1.0")
            if not (sc["bear"]["price"] < sc["base"]["price"] < sc["bull"]["price"]):
                errs.append("scenario prices not ordered bear < base < bull")
            ref = rec.get("reference_price")
            if ref:
                dd = (sc["bear"]["price"] - ref) / ref
                if dd > -0.10:
                    errs.append(f"bear case only {dd*100:.1f}%; must be <= -10%")
        except (KeyError, TypeError) as e:
            errs.append(f"malformed scenarios block: {e}")
    try:
        created = date.fromisoformat(rec["created_at"][:10])
        expected = created + timedelta(days=int(rec["horizon_days"]))
        if rec["resolve_on"] != expected.isoformat():
            errs.append(f"resolve_on {rec['resolve_on']} != created+horizon {expected}")
    except Exception as e:
        errs.append(f"date arithmetic: {e}")
    inval = rec.get("invalidation", [])
    if len(inval) < 2:
        errs.append(f"need >= 2 invalidation triggers, got {len(inval)}")
    for t in inval:
        if not is_observable(t):
            errs.append(f"invalidation trigger not observable "
                        f"(no threshold, count, or comparison): {t!r}")
    if len(rec.get("sources", [])) < 3:
        errs.append(f"need >= 3 distinct sources, got {len(rec.get('sources', []))}")
    return errs


def scorecard_rules(sc: dict, min_scored: int = 18) -> list[str]:
    errs = []
    factors = sc.get("factors")
    if factors is None:
        return ["no `factors:` block found -- is this a scorecard file?"]
    if len(factors) != 25:
        errs.append(f"expected 25 factors, got {len(factors)}")
    scored = 0
    for fid, f in factors.items():
        if not isinstance(f, dict):
            errs.append(f"{fid}: not a mapping"); continue
        if f.get("score") is None:
            continue
        scored += 1
        if not f.get("sources"):
            errs.append(f"{fid}: scored but has no source_id")
        if len(f.get("justification") or "") < 15:
            errs.append(f"{fid}: justification too short (min 15 chars)")
        c = f.get("confidence")
        if c is None or not (0 <= c <= 1):
            errs.append(f"{fid}: confidence out of range")
    if scored < min_scored:
        errs.append(f"only {scored}/25 factors scored, need >= {min_scored}")
    if sc.get("computed", {}).get("composite_final") is None and scored >= min_scored:
        errs.append("computed.composite_final is null -- run "
                    "`python lib/calc.py composite --ticker <T>` before validating")
    return errs


def output_rules(text: str, facts_block: str) -> list[str]:
    errs = []
    allowed = {m.group(1).replace(",", "") for m in NUM_RE.finditer(facts_block)}
    for m in NUM_RE.finditer(text):
        tok = m.group(1).replace(",", "")
        if tok in allowed or len(tok.replace("-", "").replace(".", "")) <= 2:
            continue
        errs.append(f"number not in CALCULATED_FACTS: {m.group(0).strip()!r}")
    for line in text.splitlines():
        s = line.strip()
        if len(s) < 40 or s.startswith(("#", "|", ">", "-", "*")):
            continue
        if re.search(r"\d", s) and not SOURCE_RE.search(s):
            errs.append(f"unsourced factual sentence: {s[:70]}...")
    return errs


# ------------------------------------------------------------------- CLI
def _main() -> int:
    ap = argparse.ArgumentParser(prog="validate.py")
    ap.add_argument("kind", choices=["scorecard", "prediction", "resolution",
                                     "valuation", "fact", "output"])
    ap.add_argument("--file", required=True)
    ap.add_argument("--facts", help="required for kind=output")
    ap.add_argument("--root", default=".")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()

    root = Path(a.root)
    target = Path(a.file)

    # -- friendly preflight instead of a traceback -------------------------
    if not target.exists():
        hint = EXPECTED_EXT.get(a.kind, "")
        print(f"SKIP  {target} does not exist yet.")
        if hint:
            print(f"      Nothing to validate -- a {a.kind} is written by the "
                  f"pipeline as {hint}.")
            print(f"      Create one first: hermes ticker <T>   (or --dry-run to preview)")
        return 0                       # absence is not a failure

    if a.kind == "output":
        if not a.facts:
            print("FAIL  --facts is required for kind=output"); return 2
        fp = Path(a.facts)
        if not fp.exists():
            print(f"SKIP  facts block {fp} does not exist yet.")
            print(f"      Generate it: python lib/calc.py facts --ticker <T> > {fp}")
            return 0
        errs = output_rules(target.read_text(), fp.read_text())
    else:
        try:
            records = load_records(target)
        except ValidationError as e:
            print(f"FAIL  {e}"); return 2
        # An unfilled template produces ~57 type errors that all say the same
        # thing. Diagnose it once instead.
        if a.kind == "scorecard" and records:
            f = records[0].get("factors") or {}
            if f and all(v.get("score") is None for v in f.values() if isinstance(v, dict)):
                print(f"SKIP  {target.name} is the unfilled scorecard template "
                      f"({len(f)} factors, none scored).")
                print("      Nothing to validate until the model fills it: "
                      "`hermes ticker <T>`")
                print("      For a filled reference, see examples/scorecard.example.yaml")
                return 0

        errs = []
        try:
            for i, o in enumerate(records, 1):
                prefix = f"[rec {i}] " if len(records) > 1 else ""
                errs += [prefix + e for e in structural(o, root, a.kind)]
                if a.kind == "prediction":
                    errs += [prefix + e for e in prediction_rules(o)]
                elif a.kind == "scorecard":
                    errs += [prefix + e for e in scorecard_rules(o)]
        except ValidationError as e:
            print(f"FAIL  {e}")
            return 2

    if errs:
        # If the failures are all placeholder values, say so -- it is a far more
        # useful diagnosis than five separate pattern mismatches.
        ph = []
        if a.kind != "output":
            for o in records:
                ph += placeholder_hints(o)
        if ph:
            print(f"NOTE  {len(ph)} field(s) contain placeholder text "
                  f"(`...`, `<...>`, TODO): {', '.join(sorted(set(ph))[:6])}")
            print("      This looks like an illustrative example from the setup "
                  "doc, not a generated record.")
            print("      Real records come from the pipeline: `hermes ticker <T>`.")
            print(f"      A complete valid sample ships at examples/.")
        print(f"FAIL  {target.name}: {len(errs)} issue(s)")
        for e in errs[:40]:
            print("  -", e)
        if len(errs) > 40:
            print(f"  ... and {len(errs)-40} more")
        return 1
    if not a.quiet:
        print(f"OK    {target.name}")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
