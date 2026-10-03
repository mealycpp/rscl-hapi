#!/usr/bin/env python3
"""HAPI Layer 4 -- the reconcile loop. The ONLY place judgment lives.

  observe -> judge -> plan -> act -> settle -> repeat, until converged
  or budget spent.

Rules it enforces:
  * repairs are applied in TOPOLOGICAL order of the dependency graph
    (a role is never repaired before what it depends on)
  * the master is repaired first by construction: every worker depends on it
  * ACTION is fenced by the role's declared settle budget; OBSERVATION never
    is. A role whose realization chain is still being established is
    "inflight", not a gap -- judging it before startup_s has elapsed
    confuses "not ready yet" with "not ready ever".
  * waiting does not consume a repair round, so retry_budget counts real
    attempts rather than glances at a booting service
  * retry budget per role; exceeding it -> QUARANTINE (stop touching it,
    mark needs-human) so the loop cannot thrash on dead hardware
  * mode: observe (default) prints the plan and changes nothing
"""
import sys as _sys, os as _os; _sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".")); import cfg
import json, os, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, "actions"))
import verdict, actions
from yamlmini import yload
ROOT = os.path.abspath(os.path.join(HERE, ".."))
STATE = cfg.STATE + "/reconcile_state.json"

def toposort(rows, pending):
    """Kahn over the gap subgraph. Returns (order, cycle_nodes)."""
    inc = {n: [d for d in rows[n]["depends"] if d in pending] for n in pending}
    order, ready = [], [n for n in pending if not inc[n]]
    while ready:
        n = ready.pop(0); order.append(n)
        for m in pending:
            if n in inc[m]:
                inc[m].remove(n)
                if not inc[m] and m not in order and m not in ready: ready.append(m)
    return order, [n for n in pending if n not in order]

def load_state():
    if not os.path.exists(STATE):
        return {"attempts": {}, "quarantined": []}
    try:
        s = json.load(open(STATE))
    except Exception as e:
        sys.stderr.write("!! STATE UNREADABLE (%s: %s)\n"
                         "   Refusing to run with an empty quarantine list: a quarantined\n"
                         "   role means needs-human, and acting on one because its record\n"
                         "   was lost is the dangerous direction. Fix or remove %s\n"
                         % (type(e).__name__, e, STATE))
        raise SystemExit(2)
    s.setdefault("attempts", {}); s.setdefault("quarantined", [])
    return s

def save_state(s):
    """Atomic, and LOUD on failure. A silently unpersisted quarantine is a
    layer-local mechanism reporting success while delivering no service --
    the exact failure this system exists to detect."""
    try:
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        tmp = STATE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(s, f)
        os.replace(tmp, STATE)
    except Exception as e:
        sys.stderr.write("!! STATE NOT PERSISTED (%s: %s)\n"
                         "   Quarantine and retry counts will not survive this process.\n"
                         % (type(e).__name__, e))

def settle_s(spec, default=30):
    """Declared realization budget for a role, from its role.yaml."""
    try: return int(spec.get("settle", {}).get("startup_s", default))
    except Exception: return default

def run(max_rounds=3, retry_budget=2, poll=3.0, wall_deadline_s=900):
    man = yload(os.path.join(ROOT, "manifest", "nile.yaml"))
    mode = man.get("mode", "observe")
    get = verdict._roles(ROOT); st = load_state()
    print("HAPI Layer 4 -- reconcile   mode=%s  rounds<=%d  retry_budget=%d\n"
          % (mode, max_rounds, retry_budget))
    no_act_before, gap_since = {}, {}
    gap_info, scope_said = {}, False  # HAPI-TOR / HAPI-SCOPE
    rnd, t0 = 0, time.time()
    while True:
        subprocess.run([os.path.join(ROOT, "hapid", "probes", "probe_all.sh")],
                       capture_output=True, text=True)
        _, rows = verdict.compute()
        now = time.time()
        bad = [n for n, r in rows.items()
               if not r.get("unassigned") and not r.get("ready")]
        # HAPI-BOOT: cold-boot convergence. A node still inside its boot grace
        # (its own uptime, or the master's uptime when the node is unreachable)
        # is INFLIGHT -- no action, no attempt counted, no quarantine. A whole-
        # cluster power cycle must not look like eight simultaneous faults.
        grace = float((man.get("control") or {}).get("boot_grace_s", 240))
        try: mup = float(open("/proc/uptime").read().split()[0])
        except Exception: mup = grace
        for n in bad:
            up = None
            try: up = float(json.load(open(os.path.join(verdict.EV, n + ".json")))["identity"]["uptime_s"])
            except Exception: pass
            if rows[n].get("collect_failed") and mup < grace: wait = grace - mup; why = "master up %.0fs" % mup
            elif up is not None and up < grace: wait = grace - up; why = "node up %.0fs" % up
            else: continue
            if no_act_before.get(n, 0) < now + wait:
                no_act_before[n] = now + wait
                print("  %-12s booting (%s) -- inflight for %.0fs more" % (n, why, wait))
        for n in bad: gap_since.setdefault(n, now)
        for n in [x for x in list(st.get("unreachable_since", {})) if not rows.get(x, {}).get("collect_failed")]:
            st["unreachable_since"].pop(n, None)  # HAPI-DARK: back in reach, clock resets
        # HAPI-TOR: every recovery states what the gap was and how many
        # observations saw it, so a collector glitch can never pass as a
        # node recovery in the T_OR data.
        for n in bad:
            gi = gap_info.setdefault(n, {"why": set(), "obs": 0}); gi["obs"] += 1
            gi["why"] |= set(rows[n].get("failed") or ()) | set(rows[n].get("undet") or ())
        for n in [x for x in gap_since if x not in bad]:
            gi = gap_info.pop(n, {"why": set(), "obs": 0})
            print("  %-12s RECOVERED   T_OR=%.1fs (from first observation)  cause=%s  seen=%dx"
                  % (n, now - gap_since.pop(n), "+".join(sorted(gi["why"])) or "?", gi["obs"]))
            no_act_before.pop(n, None)
        if not bad:
            print("\nCONVERGED: all assigned roles READY"); save_state(st); return True
        inflight = [n for n in bad if no_act_before.get(n, 0) > now]
        pending  = [n for n in bad if n not in st["quarantined"]
                    and no_act_before.get(n, 0) <= now]
        # HAPI-SCOPE: enforce acts ONLY inside the window. The fabric guard covers
        # fabric verbs only (reboot has none), so scope is enforced here, before
        # any plan exists. Nodes outside the window are reported, never planned.
        if mode == "enforce":
            out = [n for n in pending if actions.fabric_owner(n) != "exclusive"]
            if out and not scope_said:
                print("  outside the window, observed only: %s" % out); scope_said = True
            pending = [n for n in pending if n not in out]
        quar = [n for n in bad if n in st["quarantined"]]
        if not pending:
            if inflight and (time.time() - t0) < wall_deadline_s:
                print("  settling: %s  (%.0fs remaining)"
                      % (inflight, max(no_act_before[n] for n in inflight) - now))
                time.sleep(poll); continue
            break
        rnd += 1
        if rnd > max_rounds: rnd -= 1; break
        print("round %d: %d gap(s) %s%s" % (rnd, len(pending), pending,
              ("  quarantined=%s" % quar) if quar else ""))
        order, cyc = toposort(rows, pending)
        if cyc: print("  !! dependency cycle, cannot order: %s" % cyc)
        for n in order:
            r = rows[n]
            if r.get("collect_failed"):
                # HAPI-DARK: isolation is not an action on the node, so it does not
                # spend the retry budget. A dark node is quarantined only after it
                # has been continuously unreachable for unreachable_quarantine_s.
                dark = st.setdefault("unreachable_since", {}); dark.setdefault(n, now)
                dq = float((man.get("control") or {}).get("unreachable_quarantine_s", 900))
                print("  %-12s unreachable for %.0fs -- isolated (readiness claim withdrawn)" % (n, now - dark[n]))
                if now - dark[n] > dq and n not in st["quarantined"]:
                    st["quarantined"].append(n)
                    print("  %-12s QUARANTINED: dark > %.0fs -- needs human" % (n, dq))
                continue
            else:
                spec = get(r["spec"])
                plan = actions.plan_for(n, {"name": r["spec"].split("@")[0],
                                            "version": r["spec"].split("@")[1]},
                                        spec, r["failed"])
                print("  %-12s failed=%s" % (n, "".join(sorted(r["failed"])) or "-"))
                actions.execute(plan, mode)
                st["attempts"][n] = st["attempts"].get(n, 0) + 1
                if mode == "enforce":
                    s = settle_s(spec); no_act_before[n] = time.time() + s
                    print("  %-12s settling %ds before re-judging" % (n, s))
            if st["attempts"][n] > retry_budget and n not in st["quarantined"]:
                st["quarantined"].append(n)
                print("  %-12s QUARANTINED after %d attempts -- needs human"
                      % (n, st["attempts"][n]))
        save_state(st)
        if mode != "enforce":
            print("\nobserve mode: no actions were executed, loop stops after one round")
            return False
    print("\nNOT CONVERGED after %d repair round(s), %.0fs elapsed"
          % (rnd, time.time() - t0))
    save_state(st); return False

if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "clear":
        s = load_state(); n = sys.argv[2]
        s["quarantined"] = [x for x in s["quarantined"] if x != n]
        s["attempts"].pop(n, None); save_state(s)
        print("cleared quarantine + attempts for %s" % n)
    else:
        run()
