#!/usr/bin/env python3
"""HAPI-T2: five-category outcomes per policy, graded by the OFFLINE ORACLE (the master's software twins, no board),
for every policy including naive. Reads the campaign folder's progress.jsonl to find its time span, then the runs in
$HAPI_STATE/campaigns/log.jsonl in that span (stream id, policy, fault interval), the stream rows, and the result files.
  python3 tools/grade_policy.py <campaign folder> [--json out.json]
Categories (per window):
  accepted-wrong   delivered as correct (status DONE, not flagged) and a stage result disagrees with the twin
  refused          not delivered because the dispatcher declined to authorize (lease/challenge/refuted/no admissible cut),
                   or delivered FLAGGED (verified=False): the answer was refused, not accepted
  deadline-missed  delivered late (latency > deadline) with a correct answer, or lost to a timeout
  migrated         delivered on time and correct after at least one stage was moved off a board
  correct          delivered on time and correct, first placement
  lost-other       not delivered for another reason (reported, never folded into a category)
Two denominators (HAPI-DENOM, Oct 6; two reviewers asked why N differs per policy):
  overlapping  PRIMARY: every window whose active interval overlapped the fault interval [t_f, t_e) -- the same N for every
               policy in a cell. A policy that keeps work off the faulted board shows up as 'correct'/'migrated' with a low
               'touched' count, not as a smaller N. P(accepted-wrong) and its Wilson interval are over this N.
  touched      the 26 Sep definition (stale-authority events): overlapping AND used the faulted board in any attempt.
               Kept as the second table; it is what the phase bins are over.
Phase bin per touched window from the board stage's lease time t_l:
  before-lease (t_f <= t_l < t_e), after-lease (t_l < t_f), cleared (t_e <= t_l)."""
import json, os, sys, collections, math
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hapid"))
import cxof_twin, shake_twin
STATE = os.environ.get("HAPI_STATE", "/var/lib/hapi")
CATS = ("accepted-wrong", "refused", "deadline-missed", "migrated", "correct", "lost-other")

def tree_root(leaves, iters=1):
    lv = list(leaves)
    while len(lv) > 1:
        nx = [shake_twin.golden({"mode": 1, "iters": int(iters or 1), "a_hex": lv[i], "b_hex": lv[i + 1]}) for i in range(0, len(lv) - 1, 2)]
        lv = nx + ([lv[-1]] if len(lv) % 2 else [])
    return lv[0]
def twin(inp, result):
    """True/False vs the software twin, None when this stage has no twin (signatures)."""
    if inp is None or result is None: return None
    if isinstance(inp, dict) and "leaves" in inp and "root_hex" in result: return tree_root(inp["leaves"], inp.get("iters", 1)) == result["root_hex"]
    if isinstance(inp, list) and inp and isinstance(inp[0], (list, tuple)) and isinstance(result.get("res"), list): return not cxof_twin.check(inp, result["res"])
    return None
def wilson(k, n, z=1.96):
    if not n: return (None, None)
    p = k / n; d = 1 + z * z / n; c = p + z * z / (2 * n); h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return ((c - h) / d, (c + h) / d)

def stage_truth(row):
    """[(stage, True/False/None)] for one window: results file for stream policies, inline for naive."""
    out = []
    if row.get("nodes") and any("result" in v for v in row["nodes"].values()):        # naive rows carry input+result inline
        for k, v in row["nodes"].items():
            if v.get("status") == "DONE": out.append((k, twin(v.get("input"), v.get("result"))))
        return out
    rp = os.path.join(STATE, "results", "%s.json" % row.get("job"))
    if not os.path.exists(rp): return None
    R = json.load(open(rp)); prov = (R.get("provenance") or {}).get("nodes") or {}; res = R.get("result") or {}
    for k in res:
        try: out.append((k, twin((prov.get(k) or {}).get("input"), res.get(k))))
        except Exception: out.append((k, None))
    return out

def classify(row, truth):
    st = row.get("status"); why = (row.get("why") or "").lower()
    if st == "DONE":
        wrong = any(v is False for _, v in (truth or []))
        if row.get("verified") is False: return "refused"                     # flagged by the dispatcher itself
        if wrong: return "accepted-wrong"
        if not row.get("met"): return "deadline-missed"
        return "migrated" if row.get("replaced") else "correct"
    if any(w in why for w in ("timed out", "timeout", "deadline", "expired")): return "deadline-missed"
    if any(w in why for w in ("golden", "lease", "refuted", "admissible", "no verifier", "held", "withdrawn", "refused", "fresh")): return "refused"
    return "lost-other"

def board_attempts(row):
    """boards used by any attempt of any stage (final placement + replaced attempts)."""
    b = set()
    for v in (row.get("nodes") or {}).values():
        if v.get("node"): b.add(v["node"])
        if v.get("verifier") and "(" not in str(v["verifier"]) and v["verifier"] != "master-twin": b.add(v["verifier"])   # a faulted board drafted as verifier is exposure too
    for k, att in (row.get("replaced") or {}).items():
        for a in att:
            if a.get("node"): b.add(a["node"])
    return b

def lease_time(row, board):
    rp = os.path.join(STATE, "results", "%s.json" % row.get("job"))
    try: prov = json.load(open(rp))["provenance"]["nodes"]
    except Exception: return None
    ts = [p["placed_at"] + ((p.get("stages") or {}).get("lease") or 0) / 1000.0 for p in prov.values() if p.get("node") == board and p.get("placed_at")]
    return min(ts) if ts else None

def main(argv):
    if not argv: print(__doc__); return 2
    folder = argv[0]; want_json = argv[argv.index("--json") + 1] if "--json" in argv else None
    P = os.path.join(folder, "progress.jsonl"); t_lo = t_hi = None; nruns = 0
    for l in open(P):
        try: j = json.loads(l)
        except ValueError: continue
        if "case" in j:
            t0 = float(j["t"]); t1 = t0 + float(j.get("dur") or 0); nruns += 1
            t_lo = t0 if t_lo is None else min(t_lo, t0); t_hi = t1 if t_hi is None else max(t_hi, t1)
    if t_lo is None: print("no runs in %s" % P); return 1
    runs = []
    for l in open(os.path.join(STATE, "campaigns", "log.jsonl")):
        try: c = json.loads(l)
        except ValueError: continue
        if c.get("stream") and t_lo - 5 <= float(c.get("t", 0)) <= t_hi + 5: runs.append(c)
    print("campaign: %s   runs in progress.jsonl: %d   matched in log.jsonl: %d" % (folder, nruns, len(runs)))
    T = collections.defaultdict(lambda: collections.Counter()); EXP = collections.defaultdict(lambda: collections.Counter()); OVL = collections.defaultdict(lambda: collections.Counter())
    BIN = collections.defaultdict(lambda: collections.Counter()); missing = 0; detail = []
    for c in runs:
        pol = c["mode"]; case = c["case"]; board = c.get("board"); ph = c.get("phase") or {}
        t_f = ph.get("t_f") or c.get("t_fault"); t_e = ph.get("t_e") or ((t_f + 40) if t_f else None)
        sp = os.path.join(STATE, "streams", c["stream"] + ".jsonl")
        if not os.path.exists(sp): continue
        for l in open(sp):
            try: w = json.loads(l)
            except ValueError: continue
            if "status" not in w: continue
            truth = stage_truth(w) if w.get("status") == "DONE" else []
            if truth is None: missing += 1; truth = []
            cat = classify(w, truth); T[(case, pol)][cat] += 1; T[(case, pol)]["n"] += 1
            t0w = float(w.get("t_in") or w.get("t") or 0); t1w = t0w + float(w.get("latency_s") or 0)
            overlap = bool(t_f) and case != "clean" and t0w <= t_e and t1w >= t_f
            exposed = overlap and board in board_attempts(w)        # "touched": the 26 Sep N
            if overlap:
                OVL[(case, pol)][cat] += 1; OVL[(case, pol)]["N"] += 1; OVL[(case, pol)]["touched"] += 1 if exposed else 0
            if exposed:
                EXP[(case, pol)][cat] += 1; EXP[(case, pol)]["N"] += 1
                tl = lease_time(w, board)
                if tl is None: tl = t0w          # refused / migrated-off / naive: no provenance on the faulted board -> the window's start (first lease follows within ~1 s)
                b = "before-lease" if t_f <= tl < t_e else "after-lease" if tl < t_f else "cleared"
                BIN[(case, pol, b)][cat] += 1; BIN[(case, pol, b)]["N"] += 1
            detail.append({"case": case, "policy": pol, "run": c["stream"], "board": board, "phase": ph.get("t1"), "job": w.get("job"), "seq": w.get("seq"), "cat": cat, "exposed": exposed, "overlap": overlap,
                           "bin": (b if exposed else None), "t_in": t0w, "latency_s": w.get("latency_s"), "t_f": t_f, "t_e": t_e, "t_r": ph.get("t_r"), "replaced": bool(w.get("replaced")), "status": w.get("status")})
    print("\nT2 -- every window overlapping [t_f,t_e): the same N for every policy; 'touched' = used the faulted board in any attempt")
    print("%-9s %-15s %5s %7s %6s %6s %6s %6s %6s %6s   %s" % ("case", "policy", "N", "touched", "acc-wr", "refusd", "dl-mis", "migrtd", "corrct", "other", "P(accepted-wrong) Wilson 95%"))
    for (case, pol), t in sorted(OVL.items()):
        lo, hi = wilson(t["accepted-wrong"], t["N"])
        print("%-9s %-15s %5d %7d %6d %6d %6d %6d %6d %6d   %.3f [%.3f, %.3f]" % (case, pol, t["N"], t["touched"], t["accepted-wrong"], t["refused"], t["deadline-missed"], t["migrated"], t["correct"], t["lost-other"],
              t["accepted-wrong"] / t["N"], lo, hi))
    print("\nT2 (26 Sep definition) -- touched windows only (N = stale-authority events: overlapped [t_f,t_e) and used %s)" % "the faulted board")
    print("%-9s %-15s %5s %6s %6s %6s %6s %6s %6s   %s" % ("case", "policy", "N", "acc-wr", "refusd", "dl-mis", "migrtd", "corrct", "other", "P(accepted-wrong) Wilson 95%"))
    for (case, pol), t in sorted(EXP.items()):
        lo, hi = wilson(t["accepted-wrong"], t["N"])
        print("%-9s %-15s %5d %6d %6d %6d %6d %6d %6d   %.3f [%.3f, %.3f]" % (case, pol, t["N"], t["accepted-wrong"], t["refused"], t["deadline-missed"], t["migrated"], t["correct"], t["lost-other"],
              t["accepted-wrong"] / t["N"], lo, hi))
    print("\nby phase bin (lease time of the board stage vs the fault interval)")
    print("%-9s %-15s %-13s %5s %6s %6s %6s %6s %6s %6s" % ("case", "policy", "bin", "N", "acc-wr", "refusd", "dl-mis", "migrtd", "corrct", "other"))
    for (case, pol, b), t in sorted(BIN.items()):
        print("%-9s %-15s %-13s %5d %6d %6d %6d %6d %6d %6d" % (case, pol, b, t["N"], t["accepted-wrong"], t["refused"], t["deadline-missed"], t["migrated"], t["correct"], t["lost-other"]))
    print("\nall windows (exposed or not)")
    print("%-9s %-15s %5s %6s %6s %6s %6s %6s %6s" % ("case", "policy", "n", "acc-wr", "refusd", "dl-mis", "migrtd", "corrct", "other"))
    for (case, pol), t in sorted(T.items()):
        print("%-9s %-15s %5d %6d %6d %6d %6d %6d %6d" % (case, pol, t["n"], t["accepted-wrong"], t["refused"], t["deadline-missed"], t["migrated"], t["correct"], t["lost-other"]))
    if missing: print("\n%d delivered window(s) had no result file (not graded as wrong; counted by status only)" % missing)
    print("\nnaive is graded from its inline results; stream policies from /results; the oracle is the software twin (no board)")
    if want_json: json.dump({"T2_overlap": {"%s/%s" % k: dict(v) for k, v in OVL.items()}, "T2": {"%s/%s" % k: dict(v) for k, v in EXP.items()}, "bins": {"%s/%s/%s" % k: dict(v) for k, v in BIN.items()}, "all": {"%s/%s" % k: dict(v) for k, v in T.items()}, "windows": detail}, open(want_json, "w"), indent=1)
    return 0

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
