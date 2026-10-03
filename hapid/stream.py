#!/usr/bin/env python3
"""L10 Stream: feed jobs through the executor, several in flight, and account for every one.
  hapi stream S.json   S = {"template": "jobs/examples/hash_two.json", "count": 10, "max_inflight": 4,
                            "gap_s": 0.0, "refresh_s": 5, "vary": ["batch[0][0]", "batch[1][0]"], "spool": false}
Sources: "template" (count copies, inputs varied per seq) and/or "spool": true (jobs pushed through `hapi ingest`,
oldest first, claimed atomically; without "count" it runs until Ctrl-C). Each job is (stream, seq); outcomes go to
/var/lib/hapi/streams/<sid>.jsonl + the ledger, and spooled jobs are answered in spool/done. Evidence is refreshed
by a background probe -- no job ever waits for one."""
import sys as _sys, os as _os; _sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".")); import cfg
import hashlib, json, os, re, signal, subprocess, sys, time, uuid
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import execute, ledger, ingest, blackbox
SDIR = cfg.STATE + "/streams"

def set_path(root, path, val):
    toks = [(a if a else int(b)) for a, b in re.findall(r"([A-Za-z0-9_]+)|\[(\d+)\]", path)]
    v = root
    for t in toks[:-1]: v = v[t]
    v[toks[-1]] = val

def make_job(tpl, sid, seq, vary):
    job = json.loads(json.dumps(tpl))
    for p in vary: set_path(job["input"], p, hashlib.sha256(("%s/%d/%s" % (sid, seq, p)).encode()).hexdigest())
    return job

def main(argv):
    if len(argv) != 1: print("usage: hapi stream S.json"); return 2
    S = json.load(open(argv[0])); tpl = json.load(open(os.path.join(execute.ROOT, S["template"]))) if S.get("template") else None
    spool = bool(S.get("spool")); count = int(S["count"]) if S.get("count") is not None else (None if spool else 10)
    if not tpl and not spool: print("stream: need a template or spool: true"); return 2
    gap = float(S.get("gap_s", 0)); refresh = float(S.get("refresh_s", 5)); inflight = int(S.get("max_inflight", 4)); vary = S.get("vary") or []
    os.environ["HAPI_POLICY"] = S.get("policy", "hapi"); pol = execute.policy()     # HAPI-POLICY: stages switched off per S["policy"]
    sid = str(uuid.uuid4())[:8]; os.makedirs(SDIR, exist_ok=True); path = "%s/%s.jsonl" % (SDIR, sid); log = open(path, "a")
    print("STREAM %s: %s%s  (policy %s, max in flight %d, gap %.1f s, evidence refresh %.0f s%s)" % (sid, ("%s x %s" % (count, S["template"])) if tpl else "",
          " + spool" if spool else "", pol, inflight, gap, refresh, (", vary %s" % vary) if vary else ""), flush=True)
    stop = []; signal.signal(signal.SIGINT, lambda *a: stop.append(1))
    if spool:
        rq = ingest.spool_requeue()
        if rq: print("  re-queued %d window(s) left in flight by a previous dispatcher" % rq, flush=True)
    man, rows = execute.fresh(); t_ev = time.time(); print("  evidence: probed all nodes in %.1f s" % (execute.fresh.last_ms / 1000), flush=True)
    t_w = time.time()   # HAPI-WARM: load the ledger state now, before any window can wait on it
    for n_ in rows: ledger.history(n_); ledger.profile(n_, "golden")
    print("  ledger: warmed for %d nodes in %.1f s" % (len(rows), time.time() - t_w), flush=True)
    probe = None; t_pr = 0.0; tally = {}; oc = {}; lats = []; t_start = time.time(); seq = 0; tpl_left = count if tpl else 0; futs = {}
    ex = ThreadPoolExecutor(max_workers=inflight)
    def launch(q, jid, job, pushed, t_in):
        t0 = time.time()
        res = execute.run_graph(job, jid, man, rows, out=lambda s, q=q: print("  [%03d] %s" % (q, s), flush=True))
        t1 = time.time(); lat = round(t1 - (t_in or t0), 2); dl = job.get("deadline_s")
        res.update(stream=sid, seq=q, job=jid, t=t0, t_in=t_in, policy=pol, wall_ms=round((t1 - t0) * 1000, 1), pushed=pushed, latency_s=lat, deadline_s=dl,
                   met=(res["status"] == "DONE" and res.get("verified") is not False and (dl is None or lat <= float(dl))))
        res["outcome"] = "lost" if res["status"] != "DONE" else "wrong" if res.get("verified") is False else "on time" if res["met"] else "late"; return res
    def record(res):
        log.write(json.dumps(res, sort_keys=True) + "\n"); log.flush()
        try:
            OUT = {"on time": "ONTM", "late": "LATE", "wrong": "WRNG", "lost": "LOST", "expired": "EXPD"}
            blackbox.log("PLC", res["job"], len(res.get("nodes") or {}), res.get("score") or 0, (res.get("stages") or {}).get("place") or 0, " ".join("%s=%s" % (k, v.split("/")[0]) for k, v in (res.get("cut") or {}).items()))
            for k, v in (res.get("nodes") or {}).items():
                st = v.get("stages") or {}
                blackbox.log("STG", res["job"], k, v.get("node"), st.get("golden") or 0, v.get("ms") or 0, v.get("verify_ms") or 0, 1 if v.get("verified") is True else (0 if v.get("verified") is False else 2), v.get("verifier") or "", st.get("lease") or 0)
            for k, a in (res.get("replaced") or {}).items(): blackbox.log("RPL", res["job"], k, a[0].get("node"), a[-1].get("node"), "%s %s" % (a[0].get("status"), a[0].get("why") or ""))
            blackbox.log("WIN", res["job"], (res.get("status") or "")[:4], res.get("latency_s") or 0, res.get("deadline_s") or 0, OUT.get(res.get("outcome"), "????"), 1 if res.get("replaced") else 0, res.get("wall_ms") or 0)
        except Exception: pass
        ledger.append("stream", stream=sid, seq=res["seq"], job=res["job"], status=res["status"], verified=res.get("verified"))
        if res.get("pushed"): ingest.spool_finish(res["job"], {k: v for k, v in res.items() if k != "nodes"} | {"nodes": res.get("nodes"), "result": cfg.STATE + "/results/%s.json" % res["job"] if res["status"] == "DONE" else None})
        tally[res["status"]] = tally.get(res["status"], 0) + 1
        if res.get("verified") is False: tally["WRONG"] = tally.get("WRONG", 0) + 1
        tally["MET" if res.get("met") else "MISSED"] = tally.get("MET" if res.get("met") else "MISSED", 0) + 1
        oc.setdefault(res.get("outcome", "?"), 0); oc[res.get("outcome", "?")] += 1
        if res.get("latency_s") is not None: lats.append(res["latency_s"])
        st = res.get("stages") or {}; nd = res.get("nodes") or {}
        per = " ".join("%s(%s)" % (k, ",".join("%s=%s" % (s, v["stages"][s]) for s in ("lease", "golden", "run", "verify", "release") if s in (v.get("stages") or {}))) for k, v in nd.items())
        print("  [%03d] %s latency=%ss deadline=%ss  stages ms: place=%s(plan=%s,admit=%s) %s  wall=%s" % (res["seq"], res.get("outcome", "?").upper(), res.get("latency_s"), res.get("deadline_s"), st.get("place"), st.get("plan"), st.get("admit"), per, res["wall_ms"]), flush=True)
    def next_job():
        """Template copies first (they are ours), then the spool (theirs); None when nothing is available now."""
        nonlocal tpl_left, seq
        if tpl and tpl_left > 0:
            tpl_left -= 1; q = seq; seq += 1; return q, "%s-%03d" % (sid, q), make_job(tpl, sid, q, vary), False, None
        if spool and (count is None or seq < count):
            while True:
                j = ingest.spool_claim()
                if not j: break
                dl = (j.get("spec") or {}).get("deadline_s"); waited = time.time() - (j.get("t_in") or time.time())
                if dl is not None and waited > float(dl):   # real-time rule: a window already past its deadline is expired at the door, not computed late
                    q = seq; seq += 1
                    rec = {"status": "EXPIRED", "why": "waited %.1fs in the queue, deadline %ss" % (waited, dl), "verified": None, "stream": sid, "seq": q, "job": j["job"], "t": time.time(), "t_in": j.get("t_in"),
                           "wall_ms": 0, "pushed": True, "latency_s": round(waited, 2), "deadline_s": dl, "met": False, "outcome": "expired", "nodes": {}}
                    record(rec); continue
                q = seq; seq += 1; return q, j["job"], j["spec"], True, j.get("t_in")
        return None
    idle_since = None
    while True:
        if probe is not None and probe.poll() is not None:
            probe = None; man, rows = execute.evidence(); t_ev = time.time(); print("  evidence refreshed in the background (probe took %.1f s)" % (t_ev - t_pr), flush=True)
        if probe is None and time.time() - t_ev > refresh:
            probe = subprocess.Popen([execute.PROBE], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); t_pr = time.time()
        while not stop and len(futs) < inflight:
            nj = next_job()
            if not nj: break
            futs[ex.submit(launch, *nj)] = nj[0]
            if gap: time.sleep(gap)
        finished = (count is not None and seq >= count and not (tpl and tpl_left > 0)) or (stop and True)
        if finished and not futs: break
        if not futs:
            if not spool: break
            time.sleep(0.2); continue
        done, _ = wait(list(futs), timeout=0.2, return_when=FIRST_COMPLETED)
        for f in done:
            q = futs.pop(f)
            try: res = f.result()
            except Exception as e: res = {"status": "FAILED", "why": "executor exception: %r" % e, "stream": sid, "seq": q, "job": "?", "wall_ms": None}
            record(res)
    if stop: print("STOPPED after seq %d" % (seq - 1), flush=True)
    ex.shutdown(wait=True)
    if probe is not None: probe.wait()
    n = sum(v for k, v in tally.items() if k not in ("WRONG", "MET", "MISSED")); wall = time.time() - t_start; lost = n - tally.get("DONE", 0) - tally.get("EXPIRED", 0)
    P = lambda p: (sorted(lats)[min(len(lats) - 1, int(round(p / 100.0 * (len(lats) - 1))))] if lats else None)
    print("STREAM %s SUMMARY: accounted=%d/%d done=%d wrong=%d lost=%d (held=%d withdrawn=%d failed=%d)  on-time=%d late=%d wrong=%d lost=%d expired=%d  latency s p50=%s p95=%s max=%s  wall=%.1f s  %.2f jobs/s  -> %s"
          % (sid, n, seq, tally.get("DONE", 0), tally.get("WRONG", 0), lost, tally.get("HELD", 0), tally.get("WITHDRAWN", 0),
             tally.get("FAILED", 0), oc.get("on time", 0), oc.get("late", 0), oc.get("wrong", 0), oc.get("lost", 0), oc.get("expired", 0), P(50), P(95), max(lats) if lats else None, wall, n / wall if wall else 0, path), flush=True)
    return 0 if n == seq and lost == 0 and not tally.get("WRONG") else 1

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
