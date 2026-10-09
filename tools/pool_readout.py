#!/usr/bin/env python3
"""Where did the challenge's time go? Reads the per-window provenance (/var/lib/hapi/results/<jid>.json) written since
a given time and prints, per board class, the challenge split HAPI-POOL records in pre_dispatch_golden:
  ms       the request on the board (what the ledger always recorded)
  twin_ms  expected answers computed inline in the dispatcher (0 when the pool served the whole challenge)
  wall_ms  the challenge as its thread saw it: twin + pace + request (+ waiting for the interpreter lock)
  pool     [hit, miss] pairs drawn from the pool / made up inline
and the stage ticks around it: stages.lease (stage start -> lease done) and stages.golden (lease done -> challenge joined,
the overhang the 26 Sep records charged as "the challenge"). Read-only.
Usage: python3 tools/pool_readout.py [--since SECONDS_AGO | --since-file PATH] [--results DIR]"""
import glob, json, os, statistics, sys, time

def q(xs, p):
    xs = sorted(x for x in xs if x is not None)
    return xs[min(len(xs) - 1, int(p * len(xs)))] if xs else None
def fmt(x): return "-" if x is None else ("%.0f" % x)

def main(argv):
    res = "/var/lib/hapi/results"; since = time.time() - 2 * 3600
    i = 0
    while i < len(argv):
        if argv[i] == "--since": since = time.time() - float(argv[i + 1]); i += 2
        elif argv[i] == "--since-file": since = os.path.getmtime(argv[i + 1]); i += 2
        elif argv[i] == "--results": res = argv[i + 1]; i += 2
        else: print(__doc__); return 2
    rows = []; windows = 0
    for f in glob.glob(os.path.join(res, "*.json")):
        try:
            if os.path.getmtime(f) < since: continue
            p = json.load(open(f))["provenance"]
        except Exception: continue
        windows += 1
        for k, n in (p.get("nodes") or {}).items():
            g = n.get("pre_dispatch_golden") or {}
            if g.get("ok") is None: continue                       # no challenge on this stage (policy without one)
            node = n.get("node") or ""; cls = "R1" if node.startswith("aup") else ("soft" if node.startswith("soc") else "R2")
            st = n.get("stages") or {}; pool = g.get("pool") or [None, None]
            rows.append((cls, g.get("ms"), g.get("twin_ms"), g.get("wall_ms"), pool[0], pool[1], st.get("golden"), st.get("lease"), st.get("run"), st.get("verify")))
    print("%d windows, %d challenged stages since %s" % (windows, len(rows), time.strftime("%H:%M:%S", time.localtime(since))))
    if not rows: return 1
    print("%-5s %5s | %-17s | %-17s | %-17s | %-11s | %-17s | %-17s | %-8s | %-8s" % ("class", "n", "request ms p50/p90", "twin ms p50/p90", "wall ms p50/p90", "pool hit%", "stages.golden p50/p90", "stages.lease p50/p90", "run p50", "verify p50"))
    for cls in ("R2", "R1", "soft"):
        R = [r for r in rows if r[0] == cls]
        if not R: continue
        hit = sum(r[4] or 0 for r in R); tot = sum((r[4] or 0) + (r[5] or 0) for r in R)
        print("%-5s %5d | %8s / %-8s | %8s / %-8s | %8s / %-8s | %-11s | %8s / %-8s | %8s / %-8s | %-8s | %-8s" % (
            cls, len(R), fmt(q([r[1] for r in R], .5)), fmt(q([r[1] for r in R], .9)),
            fmt(q([r[2] for r in R], .5)), fmt(q([r[2] for r in R], .9)),
            fmt(q([r[3] for r in R], .5)), fmt(q([r[3] for r in R], .9)),
            ("%.1f%% of %d" % (100.0 * hit / tot, tot)) if tot else "n/a",
            fmt(q([r[6] for r in R], .5)), fmt(q([r[6] for r in R], .9)),
            fmt(q([r[7] for r in R], .5)), fmt(q([r[7] for r in R], .9)),
            fmt(q([r[8] for r in R], .5)), fmt(q([r[9] for r in R], .5))))
    miss = [r for r in rows if r[5]]
    if miss: print("stages with pool misses: %d of %d (first windows fill the stock; more than that means the pool starved or its child died -- check the dispatcher log for 'pool: child')" % (len(miss), len(rows)))
    return 0

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
