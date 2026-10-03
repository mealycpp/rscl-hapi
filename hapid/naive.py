#!/usr/bin/env python3
"""Naive baseline dispatcher: what a plain scheduler does. Same door, same windows, no readiness, no self-test, no lease,
no cross-check -- round-robin over any node whose role has the function; the answer is taken as-is.
  hapi naive S.json    (same S as hapi stream: spool/template, count, max_inflight, vary)
Records inputs and results so `hapi grade` can tell afterwards which answers were wrong."""
import hashlib, json, os, signal, sys, time, uuid, itertools
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import assure, execute, ingest, ledger, verdict
from stream import make_job, SDIR

def nodes_with(man, fn):
    out = []
    for n, a in (man.get("assignments") or {}).items():
        spec = (a or {}).get("role")
        if not spec: continue
        try: ims = assure.catalog(spec)["functions"].get(fn) or []
        except Exception: ims = []
        if ims: out.append((n, spec, ims[0]))
    return out

RR = {}
def run_naive(job, jid, man, out=print):
    G = job["graph"]; names = list(G["nodes"]); preds = {k: set(execute.deps(G["nodes"][k].get("in"))) for k in names}
    for a, b in (G.get("edges") or []): preds[b].add(a)
    outs = {}; nodes = {}; status = "DONE"; why = None; t0 = time.time()
    order = []; left = set(names)
    while left:
        ready = [k for k in sorted(left) if preds[k] <= set(order)]
        if not ready: status, why = "HELD", "cycle"; break
        order += ready; left -= set(ready)
    for k in order:
        if status != "DONE": break
        fn = G["nodes"][k]["fn"]; cands = nodes_with(man, fn)
        if not cands: status, why = "HELD", "no node has %s" % fn; break
        i = RR.get(fn, 0); RR[fn] = i + 1; n, spec, im = cands[i % len(cands)]
        try: fn_input = execute.resolve(G["nodes"][k].get("in"), job.get("input", {}), outs)
        except Exception as e: status, why = "FAILED", "input of %s: %s" % (k, e); break
        try: resp, ms = execute.run_fn(man, n, im, fn_input, timeout=job["deadline_s"])
        except Exception as e: resp, ms = {"ok": False, "error": str(e)[:120]}, None
        if not isinstance(resp, dict) or resp.get("ok") is False:
            nodes[k] = {"node": n, "impl": im["impl"], "status": "FAILED", "why": str(resp)[:160]}; status, why = "FAILED", "%s on %s: %s" % (k, n, str(resp)[:100]); break
        result = {kk: v for kk, v in resp.items() if kk not in ("ok", "t_worker_ms")}
        outs[k] = result.get(im["result_key"]) if im.get("result_key") else result
        nodes[k] = {"node": n, "impl": im["impl"], "status": "DONE", "ms": ms, "verified": None, "result": result, "input": fn_input}
        out("naive %s.%s -> %s/%s %s ms" % (jid, k, n, im["impl"], round(ms or 0, 1)))
    return {"status": status, "why": why, "verified": None, "nodes": nodes, "cut": {k: "%s/%s" % (v["node"], v["impl"]) for k, v in nodes.items()},
            "graph": {"nodes": {k: G["nodes"][k].get("fn") for k in names}, "edges": [list(e) for e in (G.get("edges") or [])]}, "stages": {"wall": round((time.time() - t0) * 1000, 1)}}

def main(argv):
    if len(argv) != 1 or not os.path.isfile(argv[0]):
        print("usage: hapi naive S.json   (S.json must be an existing stream spec)")
        return 2
    S = json.load(open(argv[0])); tpl = json.load(open(os.path.join(execute.ROOT, S["template"]))) if S.get("template") else None
    spool = bool(S.get("spool")); count = int(S["count"]) if S.get("count") is not None else (None if spool else 10)
    inflight = int(S.get("max_inflight", 4)); vary = S.get("vary") or []
    sid = "naive-" + str(uuid.uuid4())[:8]; os.makedirs(SDIR, exist_ok=True); path = "%s/%s.jsonl" % (SDIR, sid); log = open(path, "a")
    print("NAIVE %s: %s%s (max in flight %d)" % (sid, ("%s x %s" % (count, S["template"])) if tpl else "", " + spool" if spool else "", inflight), flush=True)
    stop = []; signal.signal(signal.SIGINT, lambda *a: stop.append(1))
    man, _ = execute.evidence(); seq = 0; tpl_left = count if tpl else 0; futs = {}; tally = {}; t_start = time.time(); ex = ThreadPoolExecutor(max_workers=inflight)
    def launch(q, jid, job, pushed, t_in):
        t0 = time.time(); res = run_naive(job, jid, man, out=lambda s, q=q: print("  [%03d] %s" % (q, s), flush=True)); t1 = time.time()
        lat = round(t1 - (t_in or t0), 2); dl = job.get("deadline_s")
        res.update(stream=sid, seq=q, job=jid, t=t0, t_in=t_in, wall_ms=round((t1 - t0) * 1000, 1), pushed=pushed, latency_s=lat, deadline_s=dl, mode="naive",
                   met=(res["status"] == "DONE" and (dl is None or lat <= float(dl))))
        res["outcome"] = "lost" if res["status"] != "DONE" else "on time" if res["met"] else "late"   # 'wrong' is decided by hapi grade
        return res
    def next_job():
        nonlocal tpl_left, seq
        if tpl and tpl_left > 0: tpl_left -= 1; q = seq; seq += 1; return q, "%s-%03d" % (sid, q), make_job(tpl, sid, q, vary), False, None
        if spool and (count is None or seq < count):
            j = ingest.spool_claim()
            if j: q = seq; seq += 1; return q, j["job"], j["spec"], True, j.get("t_in")
        return None
    while True:
        while not stop and len(futs) < inflight:
            nj = next_job()
            if not nj: break
            futs[ex.submit(launch, *nj)] = nj[0]
        finished = (count is not None and seq >= count and not (tpl and tpl_left > 0)) or bool(stop)
        if finished and not futs: break
        if not futs:
            if not spool: break
            time.sleep(0.2); continue
        done, _ = wait(list(futs), timeout=0.2, return_when=FIRST_COMPLETED)
        for f in done:
            q = futs.pop(f)
            try: res = f.result()
            except Exception as e: res = {"status": "FAILED", "why": repr(e), "stream": sid, "seq": q, "job": "?", "outcome": "lost", "mode": "naive"}
            log.write(json.dumps(res, sort_keys=True) + "\n"); log.flush(); tally[res["outcome"]] = tally.get(res["outcome"], 0) + 1
            if res.get("pushed"): ingest.spool_finish(res["job"], {k: v for k, v in res.items() if k != "nodes"})
            print("  [%03d] %s %s latency=%ss" % (q, res["status"], res["outcome"].upper(), res.get("latency_s")), flush=True)
    ex.shutdown(wait=True)
    print("NAIVE %s SUMMARY: %d windows  %s  wall=%.1f s  -> %s   (run `hapi grade %s` to find the wrong answers)" % (sid, seq, tally, time.time() - t_start, path, sid), flush=True)
    return 0

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
