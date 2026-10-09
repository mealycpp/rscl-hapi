#!/usr/bin/env python3
"""Campaign runner: one case, one dispatcher, N windows, the fault at window N/3; services paused meanwhile and restored after.
  hapi campaign <case> <hapi|naive|readiness-only|lease-only|check-only> <N> [--rate R] [--inflight K] [--board B] [--template T] [--phase T1:DUR]
                                                                          [--log FLIGHT.bin --records K --speed S]   (workload = replayed flight log)
      case: clean | sigstop | bootpy | reboot | wrong | wrongsub | wrongint | blackhole | cluster-reboot
      --phase T1:DUR (HAPI-PHASE, controlled interval): wait for the next evidence refresh of the target board (t0), start the
      windows at t0, inject at t0+T1 for DUR seconds (sigstop / wrong / wrongsub only). The fault interval is recorded absolutely
      so the offline grader can bin every window by its overlap with [t_f, t_e).
  hapi compare <streamA> <streamB>"""
import sys as _sys, os as _os; _sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".")); import cfg
import json, os, signal, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import execute
from stream import SDIR
VARY = ",".join("d%d[0][0]" % i for i in range(1, 9)); ROOT = execute.ROOT

def sh(c): print("  $ " + c, flush=True); return subprocess.run(c, shell=True).returncode
def summary(sid):
    p = os.path.join(SDIR, sid + ".graded.jsonl"); p = p if os.path.exists(p) else os.path.join(SDIR, sid + ".jsonl")
    L = [json.loads(l) for l in open(p)]; oc = {}
    for r in L: oc[r.get("outcome", "?")] = oc.get(r.get("outcome", "?"), 0) + 1
    lat = sorted(r["latency_s"] for r in L if r.get("latency_s") is not None)
    return {"n": len(L), **{k: oc.get(k, 0) for k in ("on time", "late", "wrong", "lost")}, "replaced": sum(1 for r in L if r.get("replaced")),
            "p50": lat[len(lat) // 2] if lat else None, "p95": lat[min(len(lat) - 1, int(round(0.95 * (len(lat) - 1))))] if lat else None, "max": lat[-1] if lat else None}

def _commonmode(targets, d_s):
    """HAPI-COMMONMODE (Oct 3): the same responsive-but-wrong fault on every listed node at once (wrongsub: each node's
    pinned golden passes, every other response has its digests corrupted alike), started in parallel; returns (rc, {node: rc})."""
    # a target written "+name" starts 2 s after the others: it shares a host with another target (soc-b on khnum-b7),
    # and both injections write the same /tmp/hapi_wrongproxy.py there
    first = [n for n in targets if not n.startswith("+")]; late = [n[1:] for n in targets if n.startswith("+")]
    print("COMMONMODE wrongsub on %d nodes for %s s: %s (late: %s)" % (len(first) + len(late), d_s, ",".join(first), ",".join(late) or "-"), flush=True)
    go = lambda n: (n, subprocess.Popen([os.path.join(ROOT, "bin", "hapi"), "inject", "wrong", n, d_s, "subtle", "--any"],
                                        stdout=open("/tmp/campaign_inj_%s.log" % n, "w"), stderr=subprocess.STDOUT))
    pp = [go(n) for n in first]
    if late: time.sleep(2.0); pp += [go(n) for n in late]
    trc = {n: p.wait() for n, p in pp}; bad = sorted(n for n, r in trc.items() if r not in (0, 124))
    print("COMMONMODE inject rc per node: %s" % json.dumps(trc, sort_keys=True), flush=True)
    if bad: print("CAMPAIGN WARN: inject failed on %s; run will be marked, not counted" % bad, flush=True)
    return (trc[bad[0]] if bad else 0), trc

def main(argv):
    if argv[:1] == ["compare"]:
        A, B = summary(argv[1]), summary(argv[2]); print("%-12s %8s %8s" % ("", argv[1][:12], argv[2][:12]))
        for k in ("n", "on time", "late", "wrong", "lost", "replaced", "p50", "p95", "max"): print("%-12s %8s %8s" % (k, A[k], B[k]))
        return 0
    if len(argv) < 3: print(__doc__); return 2
    case, mode, N = argv[0], argv[1], int(argv[2]); opt = lambda k, d: argv[argv.index(k) + 1] if k in argv else d
    rate = float(opt("--rate", 0.3)); K = int(opt("--inflight", 3)); board = opt("--board", "khnum-b6")
    targets = [x for x in opt("--targets", "").split(",") if x]   # HAPI-COMMONMODE: wrongall faults every listed node at once
    if case == "wrongall" and not targets: print("wrongall needs --targets n1,n2,..."); return 2
    # HAPI-AUTOBOARD (Sep 23): "auto" = inject where the work is -- at injection time, the khnum board carrying the most
    # stages in this stream so far (the placer ranks a board with fault history last, so a fixed target can sit idle: N=0).
    # Only for self-clearing faults; bootpy/reboot stay on b6/b7.
    if board.startswith("auto") and case not in ("sigstop", "wrong", "wrongsub", "wrongint", "blackhole", "clean"): print("--board auto is only for sigstop/wrong/wrongsub/wrongint/blackhole"); return 2
    auto_stage = board.split(":", 1)[1] if board.startswith("auto:") else None   # auto:t -> the node carrying stage t (the AUP running the tree)
    tpl = opt("--template", os.path.join(ROOT, "jobs", "examples", "window8_tree.json"))
    phase = opt("--phase", None); ph = None; refresh = float(opt("--refresh", 60))   # HAPI-SWEEP: evidence refresh period for F4 (30/60/120)
    flog = opt("--log", None); KREC = int(opt("--records", 20)); speed = float(opt("--speed", 1.0)); ftypes = opt("--types", None); flag = opt("--lag", None)   # HAPI-FLIGHTLOG
    tyarg = (["--types", ftypes] if ftypes else []) + (["--lag", flag] if flag else [])
    if flog:
        if not os.path.isfile(flog): print("no such log: %s" % flog); return 2
        pr = subprocess.run([sys.executable, os.path.join(ROOT, "hapid", "produce_flightlog.py"), flog, "--template", tpl, "--records", str(KREC), "--speed", str(speed), "--n", str(N), "--dry"] + tyarg, capture_output=True, text=True)
        print(pr.stdout.strip().splitlines()[0] if pr.stdout.strip() else pr.stderr[-300:], flush=True)
        if pr.returncode != 0: print("flight log validation failed"); return 2
        try: rate = N / max(1.0, float(pr.stdout.split("window period ")[1].split(" s")[0]) * N)    # windows per second from the log, for the fault timing
        except Exception: pass
    if phase:
        if case not in ("sigstop", "wrong", "wrongsub", "wrongint", "blackhole", "wrongall"): print("--phase needs a fault with a duration (sigstop/wrong/wrongsub/wrongint/blackhole), not %s" % case); return 2
        t1, dur = (float(x) for x in phase.split(":")); ph = {"t1": t1, "dur": dur}
        if N / rate < t1 + dur + 5: print("CAMPAIGN WARN: %d windows at %.2f/s last %.0f s < t1+dur+5 = %.0f s; the fault outlives the windows" % (N, rate, N / rate, t1 + dur + 5), flush=True)
    if not os.path.isfile(tpl): print("no such template: %s" % tpl); return 2
    print("CAMPAIGN %s / %s / %d windows at %.2f/s, %d in flight, template %s" % (case, mode, N, rate, K, os.path.basename(tpl)), flush=True)
    sh("sudo systemctl stop hapi-producer hapi-stream"); time.sleep(3)
    sp = cfg.STATE + "/spool"; stale = os.path.join(sp, "stale", str(int(time.time()))); moved = 0
    for d in ("new", "active"):
        for f in os.listdir(os.path.join(sp, d)):
            if f.endswith(".json"):
                os.makedirs(stale, exist_ok=True); os.replace(os.path.join(sp, d, f), os.path.join(stale, f)); moved += 1
    print("  spool cleared: %d leftover job(s)%s" % (moved, (" -> " + stale) if moved else ""), flush=True)
    if mode not in ("naive", "hapi", "readiness-only", "lease-only", "check-only", "check-memory"): print("no such stack/policy: %s" % mode); return 2
    S = {"spool": True, "count": N, "max_inflight": K, "refresh_s": refresh, "policy": mode if mode != "naive" else "hapi"}; json.dump(S, open("/tmp/campaign_S.json", "w"))
    disp = subprocess.Popen([os.path.join(ROOT, "bin", "hapi"), "naive" if mode == "naive" else "stream", "/tmp/campaign_S.json"], stdout=open("/tmp/campaign_%s_%s.log" % (case, mode), "w"), stderr=subprocess.STDOUT)
    time.sleep(8)
    if disp.poll() is not None:                 # HAPI-RC: dispatcher died before the first window -> abort, never "DONE"
        print("CAMPAIGN ABORT: dispatcher exited rc=%s before produce" % disp.returncode, flush=True)
        sh("sudo systemctl start hapi-stream hapi-producer"); return 3
    if ph:   # HAPI-PHASE: t0 = the next evidence refresh of the target board (master receive stamp), observed, never assumed
        import verdict
        import glob as _g
        evps = [os.path.join(verdict.EV, "%s.json" % board)] if not board.startswith(("auto", "all")) else sorted(_g.glob(os.path.join(verdict.EV, "*.json")))   # auto: the probe collects every node together
        def _recv():
            v = 0.0
            for evp in evps:
                try: v = max(v, float(json.load(open(evp)).get("received") or 0))
                except Exception: pass
            return v
        r0 = _recv(); t_wait = time.time()
        while _recv() == r0 and time.time() - t_wait < 150: time.sleep(0.5)
        ph["t0"] = _recv() if _recv() != r0 else None; ph["t_r"] = ph["t0"]
        if ph["t0"] is None: print("CAMPAIGN WARN: no evidence refresh of %s seen in 150 s; phase unanchored" % board, flush=True); ph["t0"] = time.time()
        print("PHASE t0=%.3f (evidence of %s received) -> windows start now, inject at t0+%.0f for %.0f s" % (ph["t0"], board if not board.startswith("auto") else "the cluster (auto target)", ph["t1"], ph["dur"]), flush=True)
    pcmd = ([os.path.join(ROOT, "bin", "hapi"), "flightlog", flog, "--template", tpl, "--records", str(KREC), "--speed", str(speed), "--n", str(N)] + tyarg if flog else
            [os.path.join(ROOT, "bin", "hapi"), "produce", tpl, "--n", str(N), "--rate", str(rate), "--vary", VARY])
    prod = subprocess.Popen(pcmd, stdout=open("/tmp/campaign_%s_%s.produce.log" % (case, mode), "w"), stderr=subprocess.STDOUT)
    t_fault, irc, died, drain = None, None, None, "ok"; trc = None
    if case != "clean":
        if ph: time.sleep(max(0.0, ph["t0"] + ph["t1"] - time.time())); d_s = str(int(ph["dur"]))
        else: time.sleep(max(1.0, (N / 3.0) / rate)); d_s = "40"
        if board.startswith("auto"):
            def _busiest():
                try: sid0 = next((l.split()[1].rstrip(":") for l in open("/tmp/campaign_%s_%s.log" % (case, mode)) if l.startswith(("STREAM ", "NAIVE "))), None)
                except Exception: sid0 = None
                cnt = {}
                if sid0 and os.path.exists(os.path.join(SDIR, sid0 + ".jsonl")):
                    for l in open(os.path.join(SDIR, sid0 + ".jsonl")):
                        try: j = json.loads(l)
                        except ValueError: continue
                        for kk, v in (j.get("cut") or {}).items():
                            b = v.split("/")[0]
                            if auto_stage: 
                                if kk == auto_stage: cnt[b] = cnt.get(b, 0) + 1
                            elif b.startswith("khnum-b"): cnt[b] = cnt.get(b, 0) + 1
                return max(sorted(cnt), key=lambda b: cnt[b]) if cnt else None, cnt
            t_pick = time.time(); pick = None
            while pick is None and time.time() - t_pick < 20: pick, cnt = _busiest(); pick or time.sleep(1)
            board = pick or "khnum-b6"
            print("BOARD auto%s -> %s  (stages so far %s)" % ((":" + auto_stage) if auto_stage else "", board, json.dumps(cnt, sort_keys=True)), flush=True)
        t_fault = time.time()
        if ph: ph["t_f"] = t_fault; ph["t_e"] = t_fault + ph["dur"]
        inj = {"sigstop": ["sigstop", board, d_s], "bootpy": ["bootpy", board], "reboot": ["reboot", board], "cluster-reboot": ["cluster-reboot"],
               "wrong": ["wrong", board, d_s, "all"], "wrongsub": ["wrong", board, d_s, "subtle"], "wrongint": ["wrong", board, d_s, "int"],
               "blackhole": ["wrong", board, d_s, "blackhole"], "wrongall": []}[case]
        if case == "wrongall": irc, trc = _commonmode(targets, d_s)
        else: irc = sh(" ".join([os.path.join(ROOT, "bin", "hapi"), "inject"] + inj + (["--any"] if board not in ("khnum-b6", "khnum-b7") else [])))
        if irc not in (0, 124): print("CAMPAIGN WARN: inject rc=%d (no fault applied); run will be marked, not counted" % irc, flush=True)
    prod.wait()
    idle, t_end = 0, time.time() + 1200         # stop on drain, not on count: the door may shed
    while disp.poll() is None and time.time() < t_end:
        busy = any(f.endswith(".json") for d in ("new", "active") for f in os.listdir(os.path.join(sp, d)))
        idle = 0 if busy else idle + 1
        if idle >= 4: break                     # queue empty and nothing in flight for ~20 s
        time.sleep(5)
    disp_rc = None
    if disp.poll() is not None:                 # HAPI-RC: dispatchers exit on their own at count -> normal. Exit 1 = "some windows lost or wrong"
        left = any(f.endswith(".json") for d in ("new", "active") for f in os.listdir(os.path.join(sp, d)))   # (their summary code, recorded); death = any
        disp_rc = disp.returncode                                                                             # other code, or work left in the spool
        if disp.returncode not in (0, 1) or left: died = disp.returncode
    elif idle < 4: drain = "timeout"           # HAPI-RC: 1200 s and still busy
    if disp.poll() is None:
        disp.send_signal(signal.SIGINT)
        try: disp.wait(timeout=180)
        except subprocess.TimeoutExpired: disp.kill(); disp.wait()
    if disp_rc is None: disp_rc = disp.returncode
    log = open("/tmp/campaign_%s_%s.log" % (case, mode)).read(); sid = next((l.split()[1].rstrip(":") for l in log.splitlines() if l.startswith(("STREAM ", "NAIVE "))), None)
    grc = None
    if mode == "naive" and sid: grc = sh("%s grade %s %s" % (os.path.join(ROOT, "bin", "hapi"), sid, tpl))   # grade against the template that ran
    sh("sudo systemctl start hapi-stream hapi-producer")
    rec = {"t": time.time(), "case": case, "mode": mode, "n": N, "rate": rate, "inflight": K, "board": board, "template": tpl, "stream": sid, "t_fault": t_fault,
           "inject_rc": irc, "targets": (targets or None), "inject_rc_nodes": trc, "dispatcher_died": died, "dispatcher_rc": disp_rc, "drain": drain, "graded": (grc == 0) if grc is not None else None, "phase": ph, "refresh_s": refresh, "log": (os.path.basename(flog) if flog else None), "records": (KREC if flog else None), "speed": (speed if flog else None), "types": ftypes, "lag": flag, "summary": summary(sid) if sid else None}
    if rec["summary"]: rec["summary"]["shed"] = N - rec["summary"]["n"]   # refused at the door, never reached the stream
    os.makedirs(cfg.STATE + "/campaigns", exist_ok=True); open(cfg.STATE + "/campaigns/log.jsonl", "a").write(json.dumps(rec, sort_keys=True) + "\n")
    # HAPI-RC: the summary is always written; the return code says whether the run may be counted.
    rc = 4 if (irc not in (None, 0, 124)) else 5 if (died is not None or drain != "ok") else 6 if (grc not in (None, 0)) else 7 if sid is None else 0
    print("CAMPAIGN %s: %s" % ("DONE" if rc == 0 else "FAILED rc=%d" % rc, json.dumps(rec["summary"])), flush=True); return rc

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
