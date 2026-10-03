#!/usr/bin/env python3
"""Mastership by jury.

A node may act as master only while it holds a lease on a MAJORITY of the jury.
No single node arbitrates, so losing any minority of jurors costs nothing. The
jury excludes both masters: a contender never votes for itself.

Each juror keeps its own lease and its own fencing epoch. A candidate that
cannot reach quorum releases the grants it did get immediately, so a failed
attempt never strands votes and never blocks the other master.

Observation is never gated by the lease -- only action is. A master that cannot
reach quorum still reports what it sees.
  usage: master.py [--once] [--ttl N] [--interval N] [--no-observe]"""
import sys as _sys, os as _os; _sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".")); import cfg
import json, os, socket, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
from yamlmini import yload
from topo import host_of
EPOCH = cfg.STATE + "/epoch"

def opt(flag, default):
    return type(default)(sys.argv[sys.argv.index(flag) + 1]) if flag in sys.argv else default

man = yload(os.path.join(ROOT, "manifest", "nile.yaml"))
ctl = man.get("control", {}) or {}
me = socket.gethostname()
masters = ctl.get("masters", [])
jury = ctl.get("jury") or ([ctl["witness"]] if ctl.get("witness") else [])
quorum = int(ctl.get("quorum") or (len(jury) // 2 + 1))
if me not in masters: sys.exit("%s not in control.masters %s -- not eligible" % (me, masters))
if not jury: sys.exit("no control.jury declared")

def ask(node, *args):
    """A master is now a juror too, and a node cannot reliably SSH to itself --
    aup1 refuses its own key. Run locally when the juror is us."""
    cmd = "python3 /opt/hapi/lease.py " + " ".join(str(a) for a in args)
    try:
        if node == me:
            p = subprocess.run(["/bin/sh", "-c", cmd], capture_output=True, text=True, timeout=25)
        else:
            p = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
                                "xilinx@" + host_of(man, node), cmd],
                               capture_output=True, text=True, timeout=25)
        return json.loads(p.stdout)
    except Exception as x:
        return {"error": type(x).__name__}

def poll(args_for):
    with ThreadPoolExecutor(max_workers=len(jury)) as ex:
        return dict(zip(jury, ex.map(lambda j: ask(j, *args_for(j)), jury)))

def mlog(msg):  # HAPI-MLOG: decisions survive reboot (the journal on aup2 is volatile)
    try:
        os.makedirs(cfg.STATE + "", exist_ok=True)
        with open(cfg.STATE + "/master.log", "a") as f: f.write("%s %s %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), me, msg))
    except Exception: pass

def survey():
    """One read round. Propose our own term if we still hold a majority (a
    renewal must not inflate it), else one higher than anything any juror saw."""
    global last_answered
    res = poll(lambda j: ("read",))
    seen, mine = 0, []
    # HAPI-NOQ: only a real read counts as an answer (an abstaining juror does
    # not). Below quorum a proposed term cannot win; proposing anyway burned
    # epochs on the jurors that did answer (6 -> 9 with no change of holder).
    last_answered = sum(1 for r in res.values() if isinstance(r, dict) and "live" in r)
    if last_answered < quorum: return None
    for r in res.values():
        L = (r or {}).get("lease") or {}
        try: e = int(L.get("epoch", 0) or 0)
        except Exception: e = 0
        seen = max(seen, e)
        if (r or {}).get("live") and L.get("holder") == me: mine.append(e)
    # Renew at the highest term ANY juror has seen, not merely our own: a juror
    # that saw a higher term refuses anything lower, so renewing at our own
    # would strand it permanently. Bounded -- it converges in one round.
    return max(max(mine), seen) if len(mine) >= quorum else seen + 1

def acquire(term, ttl):
    res = poll(lambda j: ("acquire", me, ttl, term))
    got = {j: r.get("epoch", 0) for j, r in res.items() if r.get("granted")}
    blocked = {j: (r.get("holder") or r.get("error") or "?") for j, r in res.items()
               if not r.get("granted")}
    if len(got) >= quorum: return True, got, blocked
    if got:   # never strand votes a failed candidate collected
        with ThreadPoolExecutor(max_workers=len(got)) as ex:
            list(ex.map(lambda j: ask(j, "release", me), got))
    return False, got, blocked

def can_observe(limit=3):
    ns = [n for n, a in man.get("assignments", {}).items()
          if (a.get("role", "none") if isinstance(a, dict) else a) != "none" and n != me]
    for n in ns[:limit]:
        if subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
                           "xilinx@" + host_of(man, n), "true"], capture_output=True).returncode == 0:
            return True
    return False

def last_epoch():
    try: return int(open(EPOCH).read().strip())
    except Exception: return None

def save_epoch(e):
    try:
        os.makedirs(os.path.dirname(EPOCH), exist_ok=True); open(EPOCH, "w").write(str(e))
    except Exception as x: sys.stderr.write("!! epoch not persisted: %s\n" % x)

def observe():
    subprocess.run([os.path.join(ROOT, "hapid", "probes", "probe_all.sh")], capture_output=True)
    subprocess.run([sys.executable, os.path.join(ROOT, "hapid", "verdict.py")])

if "--eligible" in sys.argv:  # HAPI-CTRL: control-plane golden, read-only, touches no lease
    import json
    from collections import Counter
    from concurrent.futures import ThreadPoolExecutor
    def _rd(j):
        cmd = (["python3", "/opt/hapi/lease.py", "read"] if j == me else
               ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
                "xilinx@" + host_of(man, j), "python3 /opt/hapi/lease.py read"])
        try: return json.loads(subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout)
        except Exception: return None
    el = can_observe()
    with ThreadPoolExecutor(max_workers=len(jury)) as ex:
        rs = [r for r in ex.map(_rd, jury) if isinstance(r, dict) and "live" in r]
    hold = Counter((r.get("lease") or {}).get("holder") for r in rs if r.get("live") and (r.get("lease") or {}).get("holder")).most_common(1)
    print(json.dumps({"me": me, "eligible": el, "answered": len(rs), "jury": len(jury),
                      "quorum": quorum, "holder": hold[0][0] if hold else None}))
    raise SystemExit
ttl = opt("--ttl", 120); interval = opt("--interval", 30)
print("mastership: me=%s masters=%s jury=%d quorum=%d ttl=%ds\n"
      % (me, masters, len(jury), quorum, ttl))
while True:
    t = time.strftime("%H:%M:%S")
    if not can_observe():
        mlog("NOT ELIGIBLE"); print("%s  NOT ELIGIBLE -- cannot reach any working node" % t)
    else:
        term = survey()
        if term is None:
            mlog("NO QUORUM %d/%d" % (last_answered, len(jury))); print("%s  NO QUORUM  %d/%d jurors answered (need %d) -- not proposing a term"
                  % (t, last_answered, len(jury), quorum)); ok = None
        else:
            ok, got, blocked = acquire(term, ttl)
        if ok is None: pass
        elif ok:
            ep = max(got.values()); prev = last_epoch()
            if prev is not None and ep != prev:
                print("!! epoch %s -> %s: displaced while away; prior work is stale" % (prev, ep))
            save_epoch(ep)
            mlog("MASTER epoch %s quorum %d/%d" % (ep, len(got), len(jury))); print("%s  MASTER  quorum %d/%d (need %d)  epoch %s" % (t, len(got), len(jury), quorum, ep))
        else:
            from collections import Counter
            who = ", ".join("%s x%d" % (h, c) for h, c in Counter(blocked.values()).most_common(3))
            mlog("STANDBY %s" % who); print("%s  STANDBY  granted %d/%d (need %d); jurors report: %s"
                  % (t, len(got), len(jury), quorum, who))
        # HAPI-SPLIT: renewal and observation are separate timers. Lease
        # liveness must not depend on how long a verdict takes.
        if "--no-observe" not in sys.argv:
            observe()          # never gated by the lease
    if "--once" in sys.argv: break
    time.sleep(interval)
