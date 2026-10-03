#!/usr/bin/env python3
"""Referee sampler. Every INTERVAL s, scores the four readiness stacks (A, B, B+, HAPI) against the
referee's own live golden, from the evidence snapshot the production probe timer keeps. It does NOT
refresh evidence, so HAPI's detection cadence is exactly production's. Injects nothing.
Runs while tools/matrix.sh is alive; stops on /tmp/matrix.stop."""
import json, os, subprocess, sys, time
R = os.path.expanduser("~/hapi")
OUT = sys.argv[1] if len(sys.argv) > 1 else R + "/docs/campaigns/2026-09-20-matrix"
I = float(os.environ.get("INTERVAL", "30")); S = ("A", "B", "B+", "HAPI")
alive = lambda: subprocess.run(["pgrep", "-f", "tools/matrix.sh"], capture_output=True).returncode == 0
with open(os.path.join(OUT, "referee.jsonl"), "a") as f:
    while alive() and not os.path.exists("/tmp/matrix.stop"):
        t = time.time()
        try:
            p = subprocess.run([sys.executable, R + "/referee/compare.py", "--json"], capture_output=True, text=True, timeout=90)
            rec = json.loads(p.stdout); N = rec["nodes"].values()
            fr = {s: sum(1 for n in N if n["stacks"].get(s) == 1 and n["golden"] == 0) for s in S}
            fn = {s: sum(1 for n in N if n["stacks"].get(s) == 0 and n["golden"] == 1) for s in S}
            f.write(json.dumps({"t": round(t, 3), "dur": round(time.time() - t, 2), "FR": fr, "FN": fn, "nodes": rec["nodes"]}) + "\n")
        except Exception as e:
            f.write(json.dumps({"t": round(t, 3), "error": "%s: %s" % (type(e).__name__, str(e)[:200])}) + "\n")
        f.flush(); time.sleep(max(3.0, I - (time.time() - t)))
