#!/usr/bin/env python3
"""HAPI-LEDGERINC: incremental history/profile must equal a full recompute, and stay fast as the ledger grows."""
import os, sys, json, time, tempfile, random, statistics
D = tempfile.mkdtemp(); os.environ["HAPI_STATE"] = D
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hapid"))
import ledger
FAIL = []
def check(n, c):
    print(("PASS " if c else "FAIL ") + n)
    if not c: FAIL.append(n)
os.makedirs(ledger.DIR, exist_ok=True)
NODES = ["n%d" % i for i in range(10)]; rnd = random.Random(1)
def rec(ts):
    n = rnd.choice(NODES); k = rnd.random()
    if k < 0.45: return {"kind": "golden", "node": n, "ok": rnd.random() > 0.05, "ms": rnd.uniform(50, 150), "ts": ts}
    if k < 0.98: return {"kind": "job", "node": n, "impl": "lanes", "verified": rnd.random() > 0.03, "ms": rnd.uniform(80, 300), "ts": ts}
    return {"kind": "repair", "node": n, "ts": ts}
now = time.time(); per_day = 60000
for d in range(3, -1, -1):   # 4 day-files, 240k records
    t0 = now - d * 86400
    with open(os.path.join(ledger.DIR, time.strftime("%Y-%m-%d", time.gmtime(t0)) + ".jsonl"), "w") as f:
        for i in range(per_day): f.write(json.dumps(rec(t0 - 86000 + i)) + "\n")
t = time.time(); [ledger.history(n) for n in NODES]; [ledger.profile(n, "lanes") for n in NODES]; cold = time.time() - t
print("cold (first placement of a stream): %.2f s" % cold)
# a window's worth of appends, then a placement's worth of reads -- 20 rounds
worst = 0
for rnd_i in range(20):
    for _ in range(30): r = rec(time.time()); ledger.append(r.pop("kind"), **{k: v for k, v in r.items() if k != "ts"})
    t = time.time()
    for _ in range(9):   # place() calls history ~88x, profile ~20x
        for n in NODES: ledger.history(n); ledger.profile(n, "lanes"); ledger.profile(n, "golden")
    worst = max(worst, time.time() - t)
check("warm placement reads after appends stay fast (worst %.3f s < 2 s; 0.1 s on x86)" % worst, worst < 2.0)
e = ledger._snapshot(ledger.HDAYS, ledger.TAIL)
ok = True
for n in NODES:
    full = ledger._history(n, e["by_node"].get(n, []))
    if full != ledger.history(n): ok = False; print("  mismatch", n, full, ledger.history(n))
check("incremental history == full recompute for every node", ok)
ok = True
for n in NODES:
    xs = [r["ms"] for r in sorted(e["by_node"].get(n, []), key=lambda r: r.get("ts", 0)) if ledger._counts(r, "lanes")][-ledger.PROF_N:]
    if ledger.profile(n, "lanes")[0] != statistics.median(xs): ok = False
check("profile == median of the last %d verified runs" % ledger.PROF_N, ok)
# ---- noise in the ledger directory must never force a full re-parse (the Sep 21 failure: 15 s every window)
FULL = [0]; _orig = ledger._records_read
def _count(*a, **k): FULL[0] += 1; return _orig(*a, **k)
ledger._records_read = _count; _count.offs = {}
import types
ledger._records_read.__dict__["offs"] = {}
tmp = os.path.join(ledger.DIR, "state.json")
for i in range(5):
    open(tmp, "w").write("x" * (100 - 10 * i))                     # a non-ledger file rewritten smaller each time
    open(os.path.join(ledger.DIR, "junk.tmp"), "w").close() if i % 2 == 0 else (os.path.exists(os.path.join(ledger.DIR, "junk.tmp")) and os.remove(os.path.join(ledger.DIR, "junk.tmp")))
    ledger.append("job", node="n1", impl="lanes", verified=True, ms=100.0)
    for n in NODES: ledger.history(n)
check("non-ledger files changing in the directory cause no full re-parse (got %d)" % FULL[0], FULL[0] == 0)
# ---- a half-written last line is picked up later, not lost
day = sorted(f for f in os.listdir(ledger.DIR) if f.endswith(".jsonl"))[-1]
before = len(ledger._snapshot(ledger.HDAYS, ledger.TAIL)["val"])
line = json.dumps({"kind": "job", "node": "n2", "impl": "lanes", "verified": True, "ms": 1.0, "ts": time.time()})
with open(os.path.join(ledger.DIR, day), "a") as f: f.write(line[:20]); f.flush()
ledger.history("n2")
with open(os.path.join(ledger.DIR, day), "a") as f: f.write(line[20:] + "\n")
ledger.history("n2")
check("a record read while half-written is kept, not dropped", len(ledger._snapshot(ledger.HDAYS, ledger.TAIL)["val"]) == before + 1)
# ---- the cold read is bounded by TAIL bytes
ledger._rc.clear(); os.environ["X"] = "1"
t = time.time(); v = ledger._orig if False else _orig(ledger.HDAYS, 1 << 20); dt = time.time() - t
check("cold read with a 1 MB tail parses ~1 MB of records (%d records in %.2f s)" % (len(v), dt), 3000 < len(v) < 12000)
print("\n%d failure(s)" % len(FAIL)); sys.exit(1 if FAIL else 0)
