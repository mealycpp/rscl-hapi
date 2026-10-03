#!/usr/bin/env python3
"""HAPI lease -- the juror side of mastership. Runs on EVERY juror, over SSH or
locally when the juror is the master itself. No daemon.
Expiry is judged by the juror's own clock, so masters never need to agree on
time -- but the juror's clock must be trustworthy. A juror whose kernel reports
the clock unsynchronized (a PYNQ board after boot, restored minutes behind by
fake-hwclock, before NTP) ABSTAINS from read and acquire: unknown is not a vote.
'epoch' is a fencing token: a term below the highest this juror has seen is
refused, so a stale master is told it is stale.
  lease.py read | acquire <holder> <ttl_s> [term] | release <holder>"""
import sys as _sys, os as _os; _sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".")); import cfg
import ctypes, ctypes.util, fcntl, json, os, sys, time
D = cfg.STATE + ""; P = os.path.join(D, "lease.json")

def clock_synced():
    """Kernel's view: adjtimex (modes=0, read-only) returns TIME_ERROR=5 when the
    clock is unsynchronized. None when the kernel cannot be asked."""
    try:
        buf = ctypes.create_string_buffer(1024)
        st = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True).adjtimex(buf)
    except Exception:
        return None
    return None if st < 0 else st != 5

def main(a):
    os.makedirs(D, exist_ok=True)
    with open(P + ".lock", "a+") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try: cur = json.load(open(P))
        except Exception: cur = None
        now = time.time()
        live = bool(cur) and cur.get("expires", 0) > now
        def put(o):
            t = P + ".tmp"
            with open(t, "w") as f: json.dump(o, f)
            os.replace(t, P)
        clk = clock_synced() if a and a[0] in ("read", "acquire") else True
        if not a: out = {"error": "no command"}
        elif clk is not True:
            out = {"abstain": "clock not synchronized" if clk is False else "clock state unknown",
                   "granted": False, "now": now}
        elif a[0] == "read": out = {"lease": cur, "live": live, "now": now}
        elif a[0] == "acquire":
            holder, ttl = a[1], float(a[2])
            ce = (cur or {}).get("epoch", 0)
            term = int(a[3]) if len(a) > 3 else ce + 1
            if term < ce:
                out = {"granted": False, "reason": "stale term",
                       "holder": (cur or {}).get("holder"), "epoch": ce, "term": term}
            elif live and cur["holder"] != holder:
                out = {"granted": False, "holder": cur["holder"], "epoch": cur["epoch"],
                       "expires_in": round(cur["expires"] - now, 1)}
            else:
                new = {"holder": holder, "epoch": term, "granted_at": now, "expires": now + ttl}
                put(new); out = {"granted": True, "holder": holder, "epoch": term, "ttl": ttl}
        elif a[0] == "release":
            if cur and cur.get("holder") == a[1]:
                cur["expires"] = now; put(cur); out = {"released": True, "epoch": cur["epoch"]}
            else: out = {"released": False, "lease": cur}
        else: out = {"error": "unknown command"}
        print(json.dumps(out))

if __name__ == "__main__":
    main(sys.argv[1:])
