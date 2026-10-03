#!/usr/bin/env python3
"""Where a window's time goes, per case x stack. Read-only.
  python3 tools/latency_breakdown.py [since_epoch] [until_epoch]
Maps streams to (case, stack) through /var/lib/hapi/campaigns/log.jsonl, then splits each HAPI window's latency into
queue (door -> dispatcher), placement compute (plan), admission wait (admit), and the stage critical path; per-stage
medians of lease / golden / run / verify / release. Naive windows report queue and wall only (no stages)."""
import json, os, statistics, sys, collections
STATE = os.environ.get("HAPI_STATE", "/var/lib/hapi")
lo = float(sys.argv[1]) if len(sys.argv) > 1 else 0; hi = float(sys.argv[2]) if len(sys.argv) > 2 else 9e12
med = lambda xs: round(statistics.median(xs), 2) if xs else None
recs = []
for line in open(os.path.join(STATE, "campaigns", "log.jsonl")):
    try: r = json.loads(line)
    except ValueError: continue
    if r.get("stream") and lo <= r.get("t", 0) <= hi: recs.append(r)
G = collections.defaultdict(lambda: collections.defaultdict(list))
for r in recs:
    p = os.path.join(STATE, "streams", r["stream"] + ".jsonl")
    if not os.path.exists(p): continue
    g = G[(r["case"], r["mode"])]
    for line in open(p):
        try: w = json.loads(line)
        except ValueError: continue
        if w.get("latency_s") is not None: g["latency"].append(w["latency_s"])
        if w.get("t") and w.get("t_in"): g["queue"].append(w["t"] - w["t_in"])
        if w.get("wall_ms") is not None: g["wall"].append(w["wall_ms"] / 1000)
        st = w.get("stages") or {}
        for k in ("place", "admit", "plan"):
            if st.get(k) is not None: g[k].append(st[k] / 1000)
        for n in (w.get("nodes") or {}).values():
            for k, v in (n.get("stages") or {}).items():
                if isinstance(v, (int, float)): g["stage." + k].append(v / 1000)
        g["replaced"].append(1 if w.get("replaced") else 0)
cols = ["latency", "queue", "place", "plan", "admit", "wall", "stage.lease", "stage.golden", "stage.run", "stage.verify", "stage.release"]
print("median seconds per window (stage.* = per stage);  campaigns: %d" % len(recs))
print("%-9s %-6s %5s " % ("case", "stack", "win") + " ".join("%8s" % c.replace("stage.", "s.") for c in cols) + "  replaced%")
for (c, m) in sorted(G):
    g = G[(c, m)]
    print("%-9s %-6s %5d " % (c, m, len(g["latency"])) + " ".join("%8s" % (med(g[k]) if g[k] else "-") for k in cols)
          + "  %5.1f" % (100.0 * sum(g["replaced"]) / max(len(g["replaced"]), 1)))
