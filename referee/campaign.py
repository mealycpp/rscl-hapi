#!/usr/bin/env python3
"""Trial orchestrator: inject -> settle -> ONE atomic scoring round -> restore
-> verify -> record, repeated unattended.

Discipline this enforces, all of it load-bearing:
  * injection and restoration go through injector/, NEVER through HAPI. A broken
    HAPI must not be able to strand a trial, and in A/B trials nothing repairs.
  * one evidence snapshot per scoring round; all four stacks read that snapshot.
  * the quiescent window is the injected role's declared settle.startup_s.
    Inject, settle, score once. Flapping faults are out of scope by construction.
  * every record is written and then READ BACK. A campaign that silently fails
    to record is indistinguishable from one that ran clean.
  * if a restore does not verify against the pre-trial baseline, the campaign
    STOPS. Compounding damage across trials is worse than a short campaign.
  * resumable: a trial whose record already exists is skipped.
  * timestamps come from the MASTER's clock. Worker clocks have been observed
    wrong (a file dated 2106-02-07 -- the 32-bit unsigned time_t ceiling).

  usage: campaign.py [--dry] [--reps N]
"""
import json, os, subprocess, sys, time, datetime
R = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(R, "hapid"))
from yamlmini import yload, roles_of

def now(): return datetime.datetime.now(datetime.timezone.utc).isoformat()
def probe(): subprocess.run([os.path.join(R, "hapid", "probes", "probe_all.sh")],
                            capture_output=True, text=True)
def score():
    p = subprocess.run([sys.executable, os.path.join(R, "referee", "compare.py"), "--json"],
                       capture_output=True, text=True)
    try: return json.loads(p.stdout)
    except Exception:
        sys.stderr.write("!! scorer produced no JSON:\n%s\n" % (p.stderr or p.stdout)[:400])
        raise SystemExit(3)
def fire(args):
    p = subprocess.run([os.path.join(R, "injector", "inject.sh")] + args,
                       capture_output=True, text=True)
    return p.returncode == 0, (p.stdout + p.stderr).strip()
def shape(s):
    """The comparable fingerprint of a scoring round: every stack's verdict and
    every golden. Two rounds match iff the cluster is in the same judged state."""
    return {n: {"g": v["golden"], "s": v["stacks"]} for n, v in s["nodes"].items()}

def main():
    dry = "--dry" in sys.argv
    mat = json.load(open(os.path.join(R, "referee", "matrix.json")))
    reps = int(sys.argv[sys.argv.index("--reps") + 1]) if "--reps" in sys.argv else mat["reps"]
    man = yload(os.path.join(R, "manifest", "nile.yaml")); get = roles_of(man, R, os.path)
    if man.get("mode") != "observe":
        sys.stderr.write("!! manifest mode is %r -- campaigns run in observe; "
                         "HAPI must not repair the fault it is being scored on\n" % man.get("mode"))
        raise SystemExit(2)
    out = os.path.join(R, "referee", "results", mat["campaign"])
    os.makedirs(out, exist_ok=True)
    def settle_s(node):
        a = man["assignments"].get(node, {})
        spec = a.get("role", "none") if isinstance(a, dict) else a
        if spec == "none": return 10
        try: return int(get(spec).get("settle", {}).get("startup_s", 30))
        except Exception: return 30
    plan = [(t, i) for t in mat["trials"] for i in range(1, reps + 1)]
    print("campaign %s -- %d trials (%d conditions x %d reps) -> %s\n"
          % (mat["campaign"], len(plan), len(mat["trials"]), reps, out))
    if dry:
        for t, i in plan:
            print("  %-12s rep %d  class %s  settle %ds  inject %s"
                  % (t["id"], i, t["class"], settle_s(t["node"]), " ".join(t["inject"])))
        print("\n--dry: nothing was touched"); return
    probe(); base = shape(score()); print("baseline captured  %s" % now())
    for t, i in plan:
        path = os.path.join(out, "%s-%03d.json" % (t["id"], i))
        if os.path.exists(path): print("  %-12s rep %d  already recorded, skipped" % (t["id"], i)); continue
        w = settle_s(t["node"])
        rec = {"trial": "%s-%03d" % (t["id"], i), "condition": t["id"], "class": t["class"],
               "node": t["node"], "desc": t["desc"], "settle_s": w, "started": now()}
        ok, msg = fire(t["inject"])
        rec["inject"] = {"ok": ok, "msg": msg}
        if not ok:
            print("  %-12s rep %d  INJECT FAILED: %s" % (t["id"], i, msg)); raise SystemExit(4)
        time.sleep(w)
        probe(); rec["injected"] = score()
        ok, msg = fire(t["restore"]); rec["restore"] = {"ok": ok, "msg": msg}
        time.sleep(w)
        probe(); rec["restored"] = score()
        rec["restore_verified"] = (shape(rec["restored"]) == base)
        rec["finished"] = now()
        tmp = path + ".tmp"
        with open(tmp, "w") as f: json.dump(rec, f, indent=1)
        os.replace(tmp, path)
        back = json.load(open(path))                      # read-back check
        if back.get("trial") != rec["trial"]:
            sys.stderr.write("!! record did not read back: %s\n" % path); raise SystemExit(5)
        fr = rec["injected"]["counts"]["F_R"]
        print("  %-12s rep %d  F_R %s  restored=%s"
              % (t["id"], i, " ".join("%s:%d" % (k, v) for k, v in fr.items()),
                 "yes" if rec["restore_verified"] else "NO"))
        if not rec["restore_verified"]:
            sys.stderr.write("\n!! RESTORE DID NOT VERIFY against baseline after %s rep %d.\n"
                             "   Stopping: compounding damage across trials is worse than a\n"
                             "   short campaign. Record is at %s\n" % (t["id"], i, path))
            raise SystemExit(6)
    print("\ncampaign complete -- %d records in %s" % (len(plan), out))

if __name__ == "__main__": main()
