#!/usr/bin/env python3
"""L5 Assurance: evidence becomes a number. assure(row, hist, now) -> (score, factors).
READY is the floor (anything False or unknown -> 0), never the ceiling.
Deterministic, no learned weights; every factor is returned so a decision can be explained."""
import json, os, time
try:
    import ledger
except ImportError:
    ledger = None
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COORDS = ("P", "S", "E", "D", "H", "M")

def catalog(spec):
    name, ver = spec.split("@")
    p = os.path.join(ROOT, "roles", name, ver, "catalog.json")
    return json.load(open(p)) if os.path.exists(p) else {"functions": {}}

def assure(row, hist=None, now=None, max_age_s=120.0):
    """When hist is None, it is read from the ledger for row["node"].
    row: a verdict row. hist: {"streak": k passed goldens/verified jobs in a row,
    "last_repair_ts": epoch or None, "attested": "name"|"content"}."""
    if hist is None and ledger is not None and row.get("node"): hist = ledger.history(row["node"])
    hist = hist or {}; now = now if now is not None else time.time()
    f = {}
    if any(row.get(k) is not True for k in COORDS):
        f["ready"] = 0.0; return 0.0, f
    f["ready"] = 1.0
    f["attestation"] = 1.0 if hist.get("attested") == "content" else 0.7
    f["attested_by"] = hist.get("attested") or "name"
    age = max(0.0, now - float(row.get("received", now)))  # master-clock receive time, never the node clock
    f["age"] = max(0.5, 1.0 - 0.5 * min(1.0, age / max_age_s))
    k = int(hist.get("streak", 0)); f["streak"] = 1.0 - 0.5 ** min(k, 8) if k > 0 else 0.5
    lr = hist.get("last_repair_ts")
    f["stability"] = 1.0 if lr is None else min(1.0, max(0.0, now - float(lr)) / 600.0)
    s = f["attestation"] * f["age"] * f["streak"] * f["stability"]
    return round(s, 4), f
