#!/usr/bin/env python3
"""Reliability metrics from the overnight matrix. Read-only: touches nothing running.
usage: python3 metrics.py [campaign_dir]
Part 1: outcomes per case x stack (progress.jsonl summaries; run-log SUMMARY lines as fallback).
Part 2: F_R / F_N and false-ready exposure per referee stack (referee.jsonl)."""
import sys, os, re, json, glob, math, collections
# usage: metrics.py DIR[:A-B] [DIR[:A-B] ...]   A-B keeps only runs A..B of that campaign (and its referee samples
# inside those runs' time span) -- e.g. drop a rep that ran against a dead board and add its rerun from another folder.
SPECS = sys.argv[1:] or [os.path.expanduser("~/hapi/docs/campaigns/2026-09-20-matrix")]
def _spec(x):
    if ":" in x and os.path.isdir(x.rsplit(":", 1)[0]):
        d, r = x.rsplit(":", 1); a, b = r.split("-"); return d, int(a), int(b)
    return x, 1, 10 ** 9
SPECS = [_spec(x) for x in SPECS]; D = ", ".join("%s%s" % (d, "" if (a, b) == (1, 10 ** 9) else ":%d-%d" % (a, b)) for d, a, b in SPECS)
KV = re.compile(r"([a-zA-Z][\w-]*)=([0-9.]+)")

def ub95(k, n):  # one-sided 95% upper bound on a rate; k=0 -> rule of three
    if n == 0: return float("nan")
    if k == 0: return 3.0 / n
    p = k / n; return min(1.0, p + 1.645 * math.sqrt(p * (1 - p) / n))

def flat(d, pre=""):
    out = {}
    for k, v in (d or {}).items():
        k2 = (pre + "." + k) if pre else k
        if isinstance(v, dict): out.update(flat(v, k2))
        elif isinstance(v, (int, float)) and not isinstance(v, bool): out[k2] = float(v)
    return out

def pick(s, *names):
    for n in names:
        for k, v in s.items():
            if k.split(".")[-1].lower().replace("-", "_").replace(" ", "_") == n: return v
    return None

# ---------- Part 1: harness outcomes ----------
runs, warn, schema_shown = {}, set(), False; SPANS = []
for si, (DD, A_, B_) in enumerate(SPECS):
  P = os.path.join(DD, "progress.jsonl"); t_lo, t_hi = None, None
  if os.path.exists(P):
    for line in open(P):
        try: j = json.loads(line)
        except ValueError: continue
        rn = j.get("run")
        if rn is None or not (A_ <= rn <= B_): continue
        key = (si, rn)
        if "warn" in j or j.get("stall"): warn.add(key); continue          # HAPI-STALL: stalled run is excluded
        if "case" in j:
            if j.get("rc") not in (None, 0): warn.add(key)                      # HAPI-RC: nonzero campaign rc -> excluded
            runs[key] = dict(run=key, case=j["case"], stack=j["stack"], board=j.get("board"),
                                  rc=j.get("rc"), s=flat(j["summary"]) if isinstance(j.get("summary"), dict) else None,
                                  raw=j.get("summary"))
            t0 = float(j.get("t", 0)); t1 = t0 + float(j.get("dur") or 0)
            t_lo = t0 if t_lo is None else min(t_lo, t0); t_hi = t1 if t_hi is None else max(t_hi, t1)
  SPANS.append((DD, t_lo, t_hi, (A_, B_) != (1, 10 ** 9)))
  for f in glob.glob(os.path.join(DD, "run[0-9]*-*.log")):
    m = re.match(r"run(\d+)-(\w+)-(.+)-(khnum-b\d|pynq-khnum|soc-\w|aup\d)\.log", os.path.basename(f))
    if not m or not (A_ <= int(m[1]) <= B_): continue
    r = runs.setdefault((si, int(m[1])), dict(run=(si, int(m[1])), case=m[2], stack=m[3], board=m[4], rc=None, s=None, raw=None))
    if r["s"]: continue
    for line in open(f, errors="replace"):
        if "accounted=" in line:
            kv = {}
            for k, v in KV.findall(line): kv.setdefault(k, float(v))
            acc = re.search(r"accounted=(\d+)/(\d+)", line)
            if acc: kv["windows"] = float(acc[2])
            r["s"] = kv

print(f"campaign: {D}")
have = [r for r in runs.values() if r["s"]]
print(f"runs: {len(runs)}   with outcomes: {len(have)}   excluded (gate warn / stall / rc!=0): {sorted(x for x in warn if x)}  (run ids are (folder#, run#))")
ex = next((r for r in sorted(runs.values(), key=lambda r: r['run']) if r["raw"] is not None), None)
if ex: print(f"summary schema (run {ex['run']}): {json.dumps(ex['raw'])[:400]}")
g = collections.defaultdict(list)
for r in have:
    if r["run"] not in warn: g[(r["case"], r["stack"])].append(r["s"])
hdr = f"{'case':8} {'stack':6} {'runs':>4} {'windows':>7} {'wrong':>5} {'lost':>4} {'ontime%':>7} {'late':>4} {'p50 s':>6} {'p95 s':>6} {'max s':>6}  P(wrong)<95%"
print(); print(hdr); print("-" * len(hdr))
tot = collections.Counter()
for (c, st) in sorted(g):
    S = g[(c, st)]
    val = lambda s, *n: pick(s, *n) or 0.0
    n = sum(val(s, "windows", "accounted", "n", "total") for s in S)
    wrong = sum(val(s, "wrong") for s in S); lost = sum(val(s, "lost") for s in S)
    ont = sum(val(s, "on_time", "ontime") for s in S); late = sum(val(s, "late") for s in S)
    def med(*k):
        xs = sorted(x for x in (pick(s, *k) for s in S) if x is not None)
        return xs[len(xs) // 2] if xs else float("nan")
    mx = max((pick(s, "max") or 0) for s in S)
    print(f"{c:8} {st:6} {len(S):4d} {int(n):7d} {int(wrong):5d} {int(lost):4d} {100*ont/max(n,1):7.1f} {int(late):4d} {med('p50'):6.1f} {med('p95'):6.1f} {mx:6.1f}  {ub95(wrong, n):.4f}")
    tot[st, "n"] += n; tot[st, "wrong"] += wrong; tot[st, "lost"] += lost
print()
for st in sorted({k[0] for k in tot}):
    n, w = tot[st, "n"], tot[st, "wrong"]
    print(f"{st:6} all cases: {int(w)} wrong / {int(n)} windows, {int(tot[st,'lost'])} lost  ->  P(wrong) < {ub95(w, n):.4f} (95%)")
miss = sorted(r["run"] for r in runs.values() if not r["s"])
if miss: print(f"no outcome found: runs {miss}")

# ---------- Part 2: referee (four stacks vs independent golden) ----------
samples = []
for DD, t_lo, t_hi, ranged in SPANS:
    R = os.path.join(DD, "referee.jsonl")
    if not os.path.exists(R): continue
    for line in open(R):
        try: x = json.loads(line)
        except ValueError: continue
        if "t" not in x or "nodes" not in x: continue
        if ranged and (t_lo is None or not (t_lo <= x["t"] <= t_hi)): continue
        samples.append(x)
if not samples: sys.exit()
samples.sort(key=lambda x: x["t"])
STACKS = ["A", "B", "B+", "HAPI"]
nodes = sorted({n for s in samples for n in s.get("nodes", {})})
cnt = {k: collections.Counter() for k in STACKS}
expo = {k: collections.defaultdict(float) for k in STACKS}   # false-ready seconds per node
fail_ns = 0; total_ns = 0
episodes = collections.defaultdict(list)                       # node -> [(t0, t1)]
prev_t = {}; open_ep = {}
for s in samples:
    t = s["t"]
    for n, d in s.get("nodes", {}).items():
        gold = d.get("golden") == 1
        dt = min(t - prev_t.get(n, t), 90.0)                   # cap gaps (sampler paused)
        prev_t[n] = t; total_ns += 1
        if not gold:
            fail_ns += 1
            if n not in open_ep: open_ep[n] = t
        elif n in open_ep:
            episodes[n].append((open_ep.pop(n), t))
        for k in STACKS:
            rep = (d.get("stacks") or {}).get(k) == 1
            if rep and not gold: cnt[k]["FR"] += 1; expo[k][n] += dt
            elif (not rep) and gold: cnt[k]["FN"] += 1
            elif rep and gold: cnt[k]["TR"] += 1
            else: cnt[k]["TN"] += 1
for n, t0 in open_ep.items(): episodes[n].append((t0, samples[-1]["t"]))
span_h = (samples[-1]["t"] - samples[0]["t"]) / 3600 if samples else 0
print(f"\nreferee: {len(samples)} samples over {span_h:.1f} h, {len(nodes)} nodes, "
      f"{total_ns} node-samples, golden FAIL in {fail_ns}; golden-fail episodes: "
      + ", ".join(f"{n}={len(v)}" for n, v in sorted(episodes.items())))
h2 = f"{'stack':5} {'F_R':>5} {'F_N':>5} {'P(ready|golden fails)':>22} {'P(not ready|golden ok)':>23} {'false-ready s':>13}"
print(h2); print("-" * len(h2))
for k in STACKS:
    c = cnt[k]; fr, fn = c["FR"], c["FN"]
    pr = fr / max(fr + c["TN"], 1); pn = fn / max(fn + c["TR"], 1)
    print(f"{k:5} {fr:5d} {fn:5d} {pr:22.3f} {pn:23.4f} {sum(expo[k].values()):13.0f}")
print("\nfalse-ready seconds by node (nonzero only):")
for k in STACKS:
    nz = {n: v for n, v in expo[k].items() if v > 0}
    print(f"  {k:5} " + (", ".join(f"{n} {v:.0f}s" for n, v in sorted(nz.items())) or "none"))
print("\nsampling resolution ~30 s: F_R counts are node-samples, exposure is sample-weighted (gaps capped at 90 s).")
