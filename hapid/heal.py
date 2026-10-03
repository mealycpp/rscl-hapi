#!/usr/bin/env python3
"""HAPI Layer 4 -- heal: declared self-repair outside campaign windows.
Reconcile acts only inside a window. A heal rule (manifest/heal.json) is the explicit, human-approved exception:
one diagnosis -> one action, with its own guards (one node at a time, max per hour, then needs-human).
  heal.py              one pass (hapi-heal.timer: every 60 s, control master only)
  heal.py log [N]      recent heal records          heal.py clear NODE   release a node flagged needs-human"""
import sys as _sys, os as _os; _sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".")); import cfg
import json, os, sys, time, subprocess
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, "probes"))
import verdict, ledger
ROOT = os.path.abspath(os.path.join(HERE, "..")); RULES = os.path.join(ROOT, "manifest", "heal.json")
STATE = cfg.STATE + "/heal_state.json"; LOG = cfg.STATE + "/heal.jsonl"

def _load(p, d):
    try: return json.load(open(p))
    except Exception: return d
def _save(s): tmp = STATE + ".tmp"; json.dump(s, open(tmp, "w")); os.replace(tmp, STATE)
def _rec(r):
    r["t"] = round(time.time(), 3); open(LOG, "a").write(json.dumps(r) + "\n")
    try: ledger.append("heal", **{k: v for k, v in r.items() if k != "t"})
    except Exception as e: print("  (ledger: %r)" % e)
def _diag(r):
    if not r: return None
    return r.get("diag") or ("lane_worker_dead" if any("lane worker dead" in str(x) for x in (r.get("notes") or [])) else None)

def one_pass():
    rules = _load(RULES, {}).get("rules", [])
    if not rules: print("heal: no rules declared"); return 0
    man, rows = verdict.compute(); now = time.time()
    s = _load(STATE, {}); s.setdefault("first_seen", {}); s.setdefault("healed", {}); s.setdefault("needs_human", [])
    for n in list(s["first_seen"]):
        if not _diag(rows.get(n)): s["first_seen"].pop(n)
    acted = 0
    for rule in rules:
        for n, r in sorted(rows.items()):
            d = _diag(r); role = (r.get("spec") or "@").split("@")[0]
            if d != rule["diag"] or role not in rule["roles"]: continue
            s["first_seen"].setdefault(n, now)
            if n in s["needs_human"]: print("  %-11s %s -- flagged needs-human, not touched" % (n, d)); continue
            recent = [t for t in s["healed"].get(n, []) if now - t < 3600]
            if len(recent) >= rule.get("max_per_hour", 1):
                s["needs_human"].append(n); _save(s)
                _rec({"node": n, "event": "needs_human", "diag": d, "rule": rule["name"], "why": "%d heal(s) in the last hour -- repeat failure, stop touching it" % len(recent)})
                print("  %-11s %s again within the hour -> NEEDS HUMAN (not touched)" % (n, d)); continue
            if acted >= rule.get("max_concurrent", 1): print("  %-11s %s -- deferred (one node at a time)" % (n, d)); continue
            host = verdict.host_of(man, n); t_act = time.time()
            p = subprocess.run(["ssh", "-o", "BatchMode=yes", "xilinx@" + host, "sudo systemctl restart %s" % rule["unit"]], capture_output=True, text=True, timeout=90)
            acted += 1; s["healed"].setdefault(n, []).append(t_act); _save(s)
            ok = False; t_ok = None
            for _ in range(30):
                time.sleep(3)
                try:
                    r2, _ = verdict.txn(host, rule["port"], {"jobs": [["00" * 32, "hapi-kat"]]}, timeout=5)
                    if r2.get("res"): ok = True; t_ok = time.time(); break
                except Exception: pass
            ev = {"node": n, "event": "healed" if ok else "heal_failed", "diag": d, "rule": rule["name"], "action": "restart " + rule["unit"],
                  "rc": p.returncode, "detect_to_act_s": round(t_act - s["first_seen"][n], 1), "act_to_working_s": round(t_ok - t_act, 1) if ok else None}
            _rec(ev); print("  %-11s %s -> %s  (detect->act %.1f s, act->working %s s)" % (n, d, ev["event"].upper(), ev["detect_to_act_s"], ev["act_to_working_s"]))
    _save(s)
    if not acted: print("heal: nothing to heal")
    return acted

if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["log"]:
        for l in open(LOG).read().splitlines()[-int(a[1] if len(a) > 1 else 20):] if os.path.exists(LOG) else []: print(l)
    elif a[:1] == ["clear"] and len(a) > 1:
        s = _load(STATE, {}); s["needs_human"] = [x for x in s.get("needs_human", []) if x != a[1]]; s.get("healed", {}).pop(a[1], None); _save(s)
        _rec({"node": a[1], "event": "cleared_by_human"}); print("cleared %s" % a[1])
    else: one_pass()
