#!/usr/bin/env python3
"""Fault injector for the campaign. Every action prints what it will do; --dry prints only.
  hapi inject sigstop <board> <secs> [--dry]   freeze the khnum worker (SIGSTOP) for <secs>, then continue it
  hapi inject bootpy <board> [--dry]           restart the stock bootpy.service (reloads base.bit over khnum: the boot race)
  hapi inject reboot <board> [--dry]           unplanned reboot of one board
  hapi inject cluster-reboot [--dry]           unplanned reboot of all 8 khnum boards
  hapi inject wrong <board> <secs> <all|subtle|int|blackhole> [--dry]   responsive-but-wrong for <secs>: the service answers
                                               promptly, digests corrupted (all: goldens too; subtle: all but the pinned golden;
                                               int: like subtle with probability 1/2 per request -- HAPI-WRONGINT;
                                               blackhole: accepts, reads, never answers -- HAPI-BLACKHOLE) -- Type III
  hapi inject wrong <board> --check            prove the board can NAT-redirect (and name its flow-flush tool), touching no live traffic
Single-board actions are limited to khnum-b6 / khnum-b7 unless --any is given."""
import sys as _sys, os as _os; _sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".")); import cfg
import os, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import execute, verdict, blackbox
def _allowed():
    try:
        import yamlmini, os
        m = yamlmini.yload(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "manifest", "nile.yaml"))
        return set((m.get("fault_injection") or {}).get("allowed") or [])
    except Exception: return set()
ALLOWED = _allowed()

def ssh(man, n, cmd, dry):
    line = "ssh xilinx@%s %r" % (verdict.host_of(man, n), cmd); print("  " + ("DRY " if dry else "") + line, flush=True)
    if dry: return 0
    try: return subprocess.run(["ssh"] + execute.SSH_MUX + ["xilinx@" + verdict.host_of(man, n), cmd], timeout=60).returncode
    except subprocess.TimeoutExpired: print("  (ssh still running after 60 s: injection issued, not waited for)", flush=True); return 124

def main(argv):
    if not argv: print(__doc__); return 2
    dry = "--dry" in argv; anyb = "--any" in argv; a = [x for x in argv if not x.startswith("--")]
    if not a: print(__doc__); return 2
    man, rows = execute.evidence(); act = a[0]
    if act in ("sigstop", "bootpy", "reboot", "wrong"):
        n = a[1]
        if n not in ALLOWED and not anyb: print("refused: %s is not in %s (use --any to override)" % (n, sorted(ALLOWED))); return 1
        if n not in rows: print("unknown board", n); return 1
    t = time.time(); print("INJECT %s %s at %.3f" % (act, " ".join(a[1:]), t), flush=True); blackbox.log("INJ", act, " ".join(a[1:]), 1 if dry else 0)
    if act == "sigstop":
        secs = float(a[2]); ssh(man, n, "sudo kill -STOP $(systemctl show -p MainPID --value khnum-node.service)", dry)
        print("  frozen %.0f s ..." % secs, flush=True); time.sleep(0 if dry else secs)
        ssh(man, n, "sudo kill -CONT $(systemctl show -p MainPID --value khnum-node.service)", dry)
    elif act == "bootpy": ssh(man, n, "sudo systemctl restart --no-block bootpy.service", dry)
    elif act == "reboot": ssh(man, n, "sudo systemctl reboot", dry)
    elif act == "wrong":
        port = execute._port(man, n)[0]; src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wrongproxy.py")
        if "--check" in argv: remote = "cat > /tmp/hapi_wrongproxy.py && sudo python3 /tmp/hapi_wrongproxy.py --check %d" % port; secs = 0
        else:
            secs = float(a[2]); mode = a[3] if len(a) > 3 else "all"; gsha = ""
            if mode in ("subtle", "int"):   # the proxy lets exactly the role's known-answer golden through; everything else is corrupted (int: with probability 1/2)
                import hashlib, json as _j
                g = (verdict._roles(execute.ROOT)(man["assignments"][n]["role"])["golden"] or {}).get("h2") or {}
                if g.get("file"): g = dict(g, **_j.load(open(os.path.join(execute.ROOT, g["file"]))))
                req = g.get("request") or {"jobs": [[g["input"], g["cs"]]]}
                gsha = hashlib.sha256(_j.dumps(req, sort_keys=True).encode()).hexdigest()
            remote = "cat > /tmp/hapi_wrongproxy.py && sudo python3 /tmp/hapi_wrongproxy.py %d %s %s %s" % (port, secs, mode, gsha)
        print("  " + ("DRY " if dry else "") + "ssh xilinx@%s %r  < wrongproxy.py" % (verdict.host_of(man, n), remote), flush=True)
        if not dry:
            try:
                import socket as _s
                local = (man.get("nodes") or {}).get(n, {}).get("hostname", n) == _s.gethostname() or n == _s.gethostname()
                if local:   # HAPI-LOCALINJ: the master faulting its own worker -- run the proxy here, no ssh to self
                    import shutil; shutil.copy(src, "/tmp/hapi_wrongproxy.py")
                    p = subprocess.run(["sudo", "python3"] + remote.split("sudo python3 ")[1].split(), capture_output=True, text=True, timeout=secs + 60)
                else:
                    p = subprocess.run(["ssh"] + execute.SSH_MUX + ["xilinx@" + verdict.host_of(man, n), remote], stdin=open(src), capture_output=True, text=True, timeout=secs + 60)
                print("  " + (p.stdout.strip() or p.stderr.strip()[-300:]).replace("\n", "\n  "), flush=True)
                if p.returncode != 0: print("  INJECTION FAILED (rc %d): no fault was applied" % p.returncode, flush=True); return 1
            except subprocess.TimeoutExpired: print("  (proxy still running after %d s: its own timer and backup cleanup remove it)" % (secs + 60), flush=True)
    elif act == "cluster-reboot":
        for n in [x for x in rows if man["assignments"].get(x, {}).get("role", "").startswith("khnum")]: ssh(man, n, "sudo systemctl reboot", dry)
    else: print(__doc__); return 2
    open(cfg.STATE + "/injections.jsonl", "a").write('{"t": %.3f, "action": "%s", "args": %r, "dry": %s}\n' % (t, act, a[1:], "true" if dry else "false")); return 0

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
