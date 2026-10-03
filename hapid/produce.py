#!/usr/bin/env python3
"""Producer: an external source pushing work through HAPI's door -- what a telemetry pipeline would do.
  hapi produce J.json --n 20 [--rate 2] [--vary b1[0][0],b2[0][0]] [--wait] [--forever]
Pushes n copies of J with the named input paths rewritten per window (sha256 of run/seq/path), at --rate jobs/s,
via POST /jobs. With --wait, polls until every job settles and reports door-to-answer latency. Talks HTTP only."""
import sys as _sys, os as _os; _sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".")); import cfg
import hashlib, json, os, re, sys, time, uuid, urllib.request
PORT = cfg.DOOR_PORT; HOST = cfg.DOOR_HOST

def set_path(root, path, val):
    toks = [(a if a else int(b)) for a, b in re.findall(r"([A-Za-z0-9_]+)|\[(\d+)\]", path)]
    v = root
    for t in toks[:-1]: v = v[t]
    v[toks[-1]] = val

def main(argv):
    if not argv: print(__doc__); return 2
    spec0 = json.load(open(argv[0])); a = argv[1:]
    alts = [spec0] + [json.load(open(x)) for x in (a[a.index("--alt") + 1].split(",") if "--alt" in a else [])]
    def opt(k, d=None): return a[a.index(k) + 1] if k in a else d
    n = int(opt("--n", 10)); rate = float(opt("--rate", 0) or 0); vary = [x for x in (opt("--vary", "") or "").split(",") if x]; run = str(uuid.uuid4())[:8]
    base = "http://%s:%d" % (HOST, PORT); ids = []; t_push = {}
    print("PRODUCE %s: %d x %s at %s/s vary=%s -> %s" % (run, n, argv[0], rate or "max", vary or "-", base), flush=True)
    forever = "--forever" in a; i = -1
    while True:
        i += 1
        if not forever and i >= n: break
        spec = json.loads(json.dumps(alts[i % len(alts)]))
        for p in vary:
            try: set_path(spec["input"], p, hashlib.sha256(("%s/%d/%s" % (run, i, p)).encode()).hexdigest())
            except (KeyError, IndexError, TypeError): pass   # path not in this template
        req = urllib.request.Request(base + "/jobs", data=json.dumps(spec).encode(), headers={"Content-Type": "application/json"})
        t0 = time.time()
        try: r = json.load(urllib.request.urlopen(req, timeout=10)); ids.append(r["job"]); t_push[r["job"]] = t0
        except Exception as e: print("  push %d REFUSED: %s" % (i, e), flush=True)
        if forever and i % 10 == 9: print("  pushed %d so far" % (i + 1), flush=True)
        if rate: time.sleep(max(0.0, (t0 + 1.0 / rate) - time.time()))
    print("  pushed %d/%d in %.1f s" % (len(ids), n, time.time() - min(t_push.values()) if t_push else 0), flush=True)
    os.makedirs(cfg.STATE + "/streams", exist_ok=True); json.dump({"run": run, "jobs": ids, "t_push": t_push}, open(cfg.STATE + "/streams/produce-%s.json" % run, "w"))
    if "--wait" not in a: return 0
    done = {}; t_end = time.time() + 600
    while len(done) < len(ids) and time.time() < t_end:
        for j in ids:
            if j in done: continue
            try: s = json.load(urllib.request.urlopen(base + "/jobs/" + j, timeout=10))
            except Exception: continue
            if s.get("status") not in ("queued", "running"): done[j] = s; done[j]["latency_s"] = round(time.time() - t_push[j], 2)
        time.sleep(0.3)
    ok = [j for j in ids if done.get(j, {}).get("status") == "DONE" and done[j].get("verified") is not False]
    wrong = [j for j in ids if done.get(j, {}).get("verified") is False]; lost = [j for j in ids if j not in done or done[j].get("status") != "DONE"]
    lat = sorted(d["latency_s"] for d in done.values()); met = [j for j in ids if done.get(j, {}).get("met") is True]
    print("PRODUCE %s SUMMARY: pushed=%d answered=%d ok=%d wrong=%d lost=%d  on-time=%d late=%d wrong=%d lost=%d (deadline %ss)  latency s: min=%.1f median=%.1f p95=%.1f max=%.1f" %
          (run, len(ids), len(done), len(ok), len(wrong), len(lost), len(met), len(ids) - len(met) - len(wrong) - len(lost), len(wrong), len(lost), spec0.get("deadline_s"), lat[0] if lat else 0, lat[len(lat) // 2] if lat else 0,
           lat[min(len(lat) - 1, int(round(0.95 * (len(lat) - 1))))] if lat else 0, lat[-1] if lat else 0), flush=True)
    for j in wrong + lost: print("   ", j, done.get(j, {}).get("status", "unanswered"), done.get(j, {}).get("why", ""))
    return 0 if len(ok) == len(ids) else 1

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
