#!/usr/bin/env python3
"""T2 for the paper: five policies x five outcomes (+ P(accepted-wrong) with Wilson 95 %), one block per fault case,
from grade_policy.py --json output. Bootstrap CI over RUNS (not windows) for P(accepted-wrong) when run ids are present.
  python3 tools/grade_policy.py <campaign> --json t2.json && python3 tools/t2.py t2.json [--tex out.tex]"""
import json, sys, math, random, collections
CATS = ("accepted-wrong", "refused", "deadline-missed", "migrated", "correct", "lost-other")
ORDER = ("naive", "readiness-only", "lease-only", "check-only", "hapi")
def wilson(k, n, z=1.96):
    if not n: return (0.0, 0.0)
    p = k / n; d = 1 + z * z / n; c = p + z * z / (2 * n); h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return ((c - h) / d, (c + h) / d)
def main(argv):
    J = json.load(open(argv[0])); tex = argv[argv.index("--tex") + 1] if "--tex" in argv else None
    W = [w for w in J.get("windows", []) if w.get("exposed")]
    by = collections.defaultdict(list)
    for w in W: by[(w["case"], w["policy"])].append(w)
    cases = sorted({c for c, _ in by})
    lines = []
    for case in cases:
        lines.append("\n%s" % case); lines.append("%-15s %5s %7s %7s %7s %7s %7s %7s   %-22s %s" % ("policy", "N", "acc-wr", "refused", "dl-miss", "migrtd", "correct", "other", "P(acc-wr) Wilson95", "bootstrap over runs"))
        for pol in ORDER:
            ws = by.get((case, pol), [])
            if not ws: continue
            n = len(ws); k = sum(1 for w in ws if w["cat"] == "accepted-wrong"); c = collections.Counter(w["cat"] for w in ws); lo, hi = wilson(k, n)
            runs = collections.defaultdict(list)
            for w in ws: runs[w.get("run") or w.get("seq_run") or 0].append(w)
            bs = ""
            if len(runs) >= 2:
                keys = list(runs); ps = []
                for _ in range(2000):
                    smp = [x for kk in random.choices(keys, k=len(keys)) for x in runs[kk]]
                    ps.append(sum(1 for w in smp if w["cat"] == "accepted-wrong") / len(smp))
                ps.sort(); bs = "[%.3f, %.3f] (%d runs)" % (ps[int(0.025 * len(ps))], ps[int(0.975 * len(ps)) - 1], len(runs))
            lines.append("%-15s %5d %7d %7d %7d %7d %7d %7d   %.3f [%.3f, %.3f]   %s" % (pol, n, c["accepted-wrong"], c["refused"], c["deadline-missed"], c["migrated"], c["correct"], c["lost-other"], k / n, lo, hi, bs))
    print("\n".join(lines))
    if tex:
        T = ["\\begin{tabular}{llrrrrrrl}", "\\toprule", "Fault & Policy & $N$ & Acc.\\ wrong & Refused & Deadline & Migrated & Correct & $P(\\text{acc.\\ wrong})$ [95\\%] \\\\", "\\midrule"]
        for case in cases:
            first = True
            for pol in ORDER:
                ws = by.get((case, pol), [])
                if not ws: continue
                n = len(ws); k = sum(1 for w in ws if w["cat"] == "accepted-wrong"); c = collections.Counter(w["cat"] for w in ws); lo, hi = wilson(k, n)
                T.append("%s & %s & %d & %d & %d & %d & %d & %d & %.2f [%.2f, %.2f] \\\\" % (case if first else "", pol, n, c["accepted-wrong"], c["refused"], c["deadline-missed"], c["migrated"], c["correct"], k / n, lo, hi)); first = False
            T.append("\\midrule")
        T[-1] = "\\bottomrule"; T.append("\\end{tabular}")
        open(tex, "w").write("\n".join(T) + "\n"); print("\nwrote", tex)
    return 0
if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
