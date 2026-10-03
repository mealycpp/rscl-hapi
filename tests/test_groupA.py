#!/usr/bin/env python3
"""Group-A fixes: HAPI-MSGB (placer refuses wrong-size lanes), HAPI-SKEW (console streams, black-box naming)."""
import os, sys, json, time, tempfile
S = tempfile.mkdtemp(); os.environ["HAPI_STATE"] = S
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hapid"))
FAIL = []
def check(n, c):
    print(("PASS " if c else "FAIL ") + n)
    if not c: FAIL.append(n)
import place, job as jobmod, assure, ingest, blackbox
# ---- HAPI-MSGB
IM32 = {"impl": "lanes", "msg_bytes": 32, "request_key": "jobs", "op": "jobs", "unit": "fabric"}
MAN = {"assignments": {"b1": {"role": "k@1"}, "b2": {"role": "k@1"}}}
jobmod.validate = lambda js, man: ([], None)
jobmod.functions_available = lambda man: {"hash": [("k@1", IM32)]}
place.ok_for = lambda row, im: (1.0, {}, None)
place.profile_s = lambda n, im, rows: 0.01
place.measured = lambda *a: None
def job(nbytes):
    return {"deadline_s": 30, "correctness": "none", "input": {"m": [["ab" * nbytes, 7], ["cd" * nbytes, 7]]},
            "graph": {"nodes": {"h": {"fn": "hash", "in": "$input.m"}}, "edges": []}}
d = place.place(job(32), MAN, {"b1": {}, "b2": {}})
check("32-byte messages on a 32-byte lane: placed", d["chosen"] is not None)
d = place.place(job(256), MAN, {"b1": {}, "b2": {}})
check("256-byte messages on a 32-byte lane: held at placement, not refused at run time", d["chosen"] is None and
      any("hashes exactly 32 B" in w for c in d["cuts"] for w in (c["rejected"] or [])))
# ---- HAPI-SKEW: console streams
D = S + "/streams"; os.makedirs(D)
def mk(name, recs, mtime):
    p = os.path.join(D, name + ".jsonl"); open(p, "w").write("".join(json.dumps(r) + "\n" for r in recs)); os.utime(p, (mtime, mtime))
now = time.time(); rec = {"status": "DONE", "t": now - 5, "latency_s": 1.0, "met": True, "wall_ms": 100}
for i in range(3): mk("real%d" % i, [rec], now - 100 - i)
for i in range(6): mk("future%d" % i, [], now + 86400 * 365 * (11 + i))     # empty and dated 2037+
mk("futurefull", [rec], now + 86400 * 400)
got = [s["sid"] for s in ingest.streams(limit=6, ttl=0)]
check("console shows the real streams, not empty or future-dated ones (%s)" % got, sorted(got) == ["real0", "real1", "real2"])
# ---- HAPI-SKEW: black box
os.makedirs(blackbox.DIR, exist_ok=True)
p = os.path.join(blackbox.DIR, "nile-2026-09-20.hapi"); open(p, "wb").write(b"x"); os.utime(p, (now - 3600, now - 3600))
check("sane clock -> dated file", "clockskew" not in blackbox._path())
_t = time.time; time.time = lambda: now + 86400 * 365 * 11
check("clock jumped to 2037 -> nile-clockskew.hapi", blackbox._path().endswith("nile-clockskew.hapi"))
time.time = _t
print("\n%d failure(s)" % len(FAIL)); sys.exit(1 if FAIL else 0)
