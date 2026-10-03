#!/usr/bin/env python3
"""Campaign data: hapi report [stream-id|latest] -> /var/lib/hapi/reports/<sid>.csv (one row per window) + <sid>.json (summary).
Columns: seq job status verified latency_s deadline_s met place_ms replaced cut nodes(board:run_ms;...)"""
import sys as _sys, os as _os; _sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".")); import cfg
import csv, json, os, sys
SDIR = cfg.STATE + "/streams"; RDIR = cfg.STATE + "/reports"

def pct(v, p):
    if not v: return None
    v = sorted(v); return v[min(len(v) - 1, int(round(p / 100.0 * (len(v) - 1))))]

def summary(L):
    lat = [r["latency_s"] for r in L if r.get("latency_s") is not None]
    done = [r for r in L if r.get("status") == "DONE"]; ok = [r for r in done if r.get("verified") is not False]
    return {"n": len(L), "done": len(done), "ok": len(ok), "wrong": sum(1 for r in L if r.get("verified") is False), "lost": len(L) - len(done),
            "met": sum(1 for r in L if r.get("met") is True), "missed": sum(1 for r in L if r.get("met") is False), "late": sum(1 for r in L if r.get("outcome") == "late"),
            "replaced": sum(1 for r in L if r.get("replaced")), "latency_p50": pct(lat, 50), "latency_p95": pct(lat, 95), "latency_max": max(lat) if lat else None,
            "place_ms_p50": pct([(r.get("stages") or {}).get("place") for r in L if (r.get("stages") or {}).get("place") is not None], 50)}

def main(argv):
    sid = argv[0] if argv and argv[0] != "latest" else None
    if not sid:
        fs = sorted((f for f in os.listdir(SDIR) if f.endswith(".jsonl")), key=lambda f: os.stat(os.path.join(SDIR, f)).st_mtime)
        if not fs: print("no streams"); return 1
        sid = fs[-1][:-6]
    L = [json.loads(l) for l in open(os.path.join(SDIR, sid + ".jsonl"))]
    os.makedirs(RDIR, exist_ok=True)
    with open(os.path.join(RDIR, sid + ".csv"), "w", newline="") as f:
        w = csv.writer(f); w.writerow(["seq", "job", "status", "verified", "latency_s", "deadline_s", "met", "place_ms", "replaced", "cut", "nodes"])
        for r in sorted(L, key=lambda r: r.get("seq", 0)):
            nd = r.get("nodes") or {}
            w.writerow([r.get("seq"), r.get("job"), r.get("status"), r.get("verified"), r.get("latency_s"), r.get("deadline_s"), r.get("met"),
                        (r.get("stages") or {}).get("place"), ";".join("%s:%s>%s" % (k, a[0].get("node"), a[-1].get("node")) for k, a in (r.get("replaced") or {}).items()),
                        " ".join("%s=%s" % (k, v) for k, v in (r.get("cut") or {}).items()),
                        ";".join("%s:%s:%s" % (k, v.get("node"), v.get("ms")) for k, v in nd.items())])
    S = summary(L); S["stream"] = sid; json.dump(S, open(os.path.join(RDIR, sid + ".json"), "w"), indent=1, sort_keys=True)
    print("REPORT %s: n=%d ok=%d wrong=%d lost=%d on-time=%d late=%d replaced=%d  latency s p50=%s p95=%s max=%s  place ms p50=%s  -> %s/%s.{csv,json}"
          % (sid, S["n"], S["ok"], S["wrong"], S["lost"], S["met"], S["late"], S["replaced"], S["latency_p50"], S["latency_p95"], S["latency_max"], S["place_ms_p50"], RDIR, sid))
    return 0

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
