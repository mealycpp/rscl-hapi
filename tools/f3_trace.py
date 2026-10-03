#!/usr/bin/env python3
"""F3 (first-page figure): one faulted node, real timestamps from the controlled-interval campaign.
  row 1  evidence: PASS observations at t_r, t_r+refresh (shelf-life bar)
  row 2  ground truth: fault interval [t_f, t_e) (C = 0)
  row 3  readiness-only lane: a window dispatched on the stale observation -> accepted-wrong
  row 4  HAPI lane: a window in the same phase -> challenge refused / migrated -> correct
  python3 tools/f3_trace.py t2.json [--case wrongsub] [--out f3.pdf] [--refresh 60] [--shelf 120]
Picks the first exposed accepted-wrong window of readiness-only and an exposed migrated/refused HAPI window from the same
phase (falls back to any phase). Reads the two windows' stage timings from $HAPI_STATE/results/<job>.json. No board."""
import json, os, sys
STATE = os.environ.get("HAPI_STATE", "/var/lib/hapi")
def stages(job):
    try: prov = json.load(open(os.path.join(STATE, "results", "%s.json" % job)))["provenance"]["nodes"]
    except Exception: return {}
    return {k: {"node": p.get("node"), "placed": p.get("placed_at"), "lease_ms": (p.get("stages") or {}).get("lease"), "golden_ms": (p.get("stages") or {}).get("golden"),
                "run_ms": (p.get("stages") or {}).get("run"), "verify_ms": (p.get("stages") or {}).get("verify"), "done": p.get("finished_at"), "golden": p.get("pre_dispatch_golden")} for k, p in prov.items()}
def main(argv):
    J = json.load(open(argv[0])); case = argv[argv.index("--case") + 1] if "--case" in argv else "wrongsub"; out = argv[argv.index("--out") + 1] if "--out" in argv else "f3.pdf"
    refresh = float(argv[argv.index("--refresh") + 1]) if "--refresh" in argv else 60.0; shelf = float(argv[argv.index("--shelf") + 1]) if "--shelf" in argv else 120.0
    W = [w for w in J["windows"] if w["exposed"] and w["case"] == case]
    ro = next((w for w in W if w["policy"] == "readiness-only" and w["cat"] == "accepted-wrong"), None)
    if not ro: print("no exposed accepted-wrong readiness-only window for %s -- the trace cannot be drawn from this data" % case); return 1
    hp = next((w for w in W if w["policy"] == "hapi" and w["cat"] in ("migrated", "refused") and w["phase"] == ro["phase"]), None) or next((w for w in W if w["policy"] == "hapi" and w["cat"] in ("migrated", "refused")), None)
    if not hp: print("no exposed migrated/refused HAPI window for %s" % case); return 1
    print("readiness-only window %s (run %s, phase %s, bin %s) vs HAPI window %s (run %s, phase %s, bin %s)" % (ro["job"], ro["run"], ro["phase"], ro["bin"], hp["job"], hp["run"], hp["phase"], hp["bin"]))
    S_ro, S_hp = stages(ro["job"]), stages(hp["job"])
    try: import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
    except ImportError: print("matplotlib missing: pip install matplotlib (or run this on a machine that has it; the JSON is all it needs)"); return 1
    fig, ax = plt.subplots(figsize=(7.2, 3.4)); rows = {"evidence": 3, "ground truth": 2, "readiness-only": 1, "HAPI": 0}
    for w in (ro, hp):
        if w.get("t_r") is None: w["t_r"] = w["t_f"] - 10.0   # unanchored phase: place t_r 10 s before the fault (marked in the caption)
    def rel(w, t): return t - w["t_r"]
    for w, y, lab, col in ((ro, 1, "readiness-only", "#b03a2e"), (hp, 0, "HAPI", "#1e8449")):
        tr = w["t_r"]; tf, te = w["t_f"] - tr, w["t_e"] - tr
        if lab == "readiness-only":
            ax.plot([0], [3], marker="o", color="k"); ax.plot([refresh], [3], marker="o", color="k", mfc="w")
            ax.hlines(3, 0, shelf, color="k", lw=6, alpha=0.15); ax.text(shelf / 2, 3.18, "shelf life %.0f s" % shelf, ha="center", fontsize=8)
            ax.text(0, 3.32, "R=1 observed at $t_r$", fontsize=8); ax.axvspan(tf, te, ymin=0.52, ymax=0.62, color="#b03a2e", alpha=0.35)
            ax.text((tf + te) / 2, 2.15, "fault: C=0", ha="center", fontsize=8, color="#b03a2e")
        b = w["board"]; st = [s for s in S_ro.values() if s["node"] == b] if lab == "readiness-only" else list(S_hp.values())
        t_in = rel(w, w["t_in"]); t_end = t_in + float(w["latency_s"] or 0)
        ax.hlines(y, t_in, t_end, color=col, lw=5, alpha=0.5); ax.plot([t_in], [y], marker="|", color=col, ms=12)
        for s in st:
            if not s.get("placed"): continue
            tl = rel(w, s["placed"]) + (s.get("lease_ms") or 0) / 1000.0
            ax.plot([tl], [y], marker="v" if lab == "HAPI" else "^", color=col, ms=7)
        tag = {"accepted-wrong": "consumed -> ACCEPTED WRONG", "migrated": "challenge refused -> migrated -> correct", "refused": "challenge refused"}[w["cat"]]
        ax.text(t_end + 0.5, y, tag, va="center", fontsize=8, color=col)
    tr0 = ro["t_r"]; ax.annotate("", xy=(rel(ro, ro["t_in"]), 1.45), xytext=(0, 1.45), arrowprops=dict(arrowstyle="<->", lw=0.8)); ax.text(rel(ro, ro["t_in"]) / 2, 1.52, "validity horizon $\\Delta$", ha="center", fontsize=8)
    ax.set_yticks(list(rows.values())); ax.set_yticklabels(list(rows.keys())); ax.set_xlabel("seconds after the evidence observation $t_r$ (node %s, %s)" % (ro["board"], case)); ax.set_ylim(-0.6, 3.7)
    ax.set_xlim(-2, max(rel(ro, ro["t_e"]), rel(ro, ro["t_in"]) + float(ro["latency_s"] or 0), rel(hp, hp["t_in"]) + float(hp["latency_s"] or 0)) + 12)
    for sp in ("top", "right"): ax.spines[sp].set_visible(False)
    fig.tight_layout(); fig.savefig(out); print("wrote", out); return 0
if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
