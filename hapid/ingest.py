#!/usr/bin/env python3
"""L11 Ingest: HAPI's front door. Producers push jobs; the stream drains them; results are answered with their proof.
  GET / is the console (read-only): readiness matrix, spool, streams, recent jobs, proof chain per job.
  hapi ingest serve [port]          POST /jobs {jobspec} -> {"job": id, "status": "queued"}
                                    GET  /jobs/<id>      -> queued | running | final record (status, verified, cut, result path)
                                    GET  /jobs           -> counts;   GET /ready -> readiness rows
  hapi ingest push J.json [--wait]  push one job (optionally wait for it to settle)
  hapi ingest status <id>
Spool: /var/lib/hapi/spool/{new,active,done}/<id>.json -- claimed by atomic rename, never lost, never run twice."""
import sys as _sys, os as _os; _sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".")); import cfg
import json, os, socket, sys, threading, time, uuid, urllib.request
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import execute, job as jobmod, ledger, blackbox
ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
SPOOL = cfg.STATE + "/spool"; PORT = 7811
for d in ("new", "active", "done", "bad"): os.makedirs(os.path.join(SPOOL, d), exist_ok=True)

_putn = [0]
def _trim_done(keep=2000):
    try:
        d = os.path.join(SPOOL, "done"); fs = sorted((os.path.join(d, f) for f in os.listdir(d) if f.endswith(".json")), key=os.path.getmtime)
        for f in fs[:-keep]:
            try: os.remove(f)
            except Exception: pass
    except Exception: pass
def spool_put(jobspec):
    _putn[0] += 1
    if _putn[0] % 200 == 0: _trim_done()          # the door lists this directory: it must not grow without bound
    jid = str(uuid.uuid4())[:8]; p = os.path.join(SPOOL, "new", jid + ".json")
    with open(p + ".tmp", "w") as fh:
        json.dump({"job": jid, "spec": jobspec, "t_in": time.time()}, fh)
        fh.flush(); os.fsync(fh.fileno())   # ext4 may persist the rename before the data; without this
    os.replace(p + ".tmp", p)               # a crash leaves a zero-length job that wedges the dispatcher
    return jid
def spool_claim():
    """Oldest queued job, moved to active atomically; None if the queue is empty."""
    try: names = sorted((f for f in os.listdir(os.path.join(SPOOL, "new")) if f.endswith(".json")), key=lambda f: os.stat(os.path.join(SPOOL, "new", f)).st_mtime)
    except Exception: names = []
    for f in names:
        src, dst = os.path.join(SPOOL, "new", f), os.path.join(SPOOL, "active", f)
        try: os.rename(src, dst)
        except FileNotFoundError: continue
        try: return json.load(open(dst))
        except Exception as e:              # truncated by an unclean shutdown: quarantine, never fatal
            try: os.replace(dst, os.path.join(SPOOL, "bad", f))
            except Exception: pass
            sys.stderr.write("spool: quarantined unreadable job %s (%s)\n" % (f, e)); sys.stderr.flush()
            continue
    return None
def spool_requeue():
    """Windows a dead dispatcher left in active/ go back to the queue (one dispatcher per host, so nothing is stolen)."""
    n = 0
    for f in os.listdir(os.path.join(SPOOL, "active")):
        if f.endswith(".json"): os.rename(os.path.join(SPOOL, "active", f), os.path.join(SPOOL, "new", f)); n += 1
    return n
def spool_finish(jid, rec):
    p = os.path.join(SPOOL, "done", jid + ".json")
    json.dump(rec, open(p + ".tmp", "w"), sort_keys=True); os.replace(p + ".tmp", p)
    try: os.remove(os.path.join(SPOOL, "active", jid + ".json"))
    except FileNotFoundError: pass
def lookup(jid):
    for st in ("done", "active", "new"):
        p = os.path.join(SPOOL, st, jid + ".json")
        if os.path.exists(p):
            d = json.load(open(p))
            if st == "done": return d
            return {"job": jid, "status": "running" if st == "active" else "queued", "t_in": d.get("t_in")}
    return None
_SC = {}; _SCA = {}; _sclk = threading.Lock(); _TAIL = 4 << 20; _KEEP = 3000
def _stream_recs(path):
    """Records of one stream file, read incrementally: only bytes appended since last time, cut at the last
    complete line. First touch reads the last _TAIL bytes only. At most _KEEP records are kept per stream, so a
    request's cost never grows with how long HAPI has been running."""
    try: sz = os.path.getsize(path)
    except Exception: return []
    e = _SC.get(path)
    if e and e["size"] == sz: return e["recs"]
    recs = []; base = 0
    with open(path, "rb") as f:
        if e and sz > e["size"]: recs = e["recs"]; base = e["size"]; f.seek(base)
        else:
            base = max(0, sz - _TAIL); f.seek(base)
            if base: 
                first = f.readline(); base += len(first)        # drop the partial first line
        buf = f.read()
    cut = buf.rfind(b"\n") + 1                                  # never consume a half-written record
    if cut <= 0: return recs
    for line in buf[:cut].splitlines():
        if not line.strip(): continue
        try: recs.append(json.loads(line))
        except Exception: pass
    recs = recs[-_KEEP:]
    _SC[path] = {"size": base + cut, "recs": recs}
    return recs
def streams(limit=6, ttl=3.0):
    now = time.time()
    with _sclk:
        c = _SCA.get(limit)
        if c and now - c["t"] < ttl: return c["val"]
    D = cfg.STATE + "/streams"; out = []
    # HAPI-SKEW: empty files and files dated in the future (written while the master clock was wrong, Sep 20: 2037/2101)
    # are dropped BEFORE the newest-N cut, so they can never occupy the console's slots.
    def _ok(f):
        st = os.stat(os.path.join(D, f)); return st.st_size > 0 and st.st_mtime <= now + 60
    try: files = sorted((f for f in os.listdir(D) if f.endswith(".jsonl") and _ok(f)), key=lambda f: os.stat(os.path.join(D, f)).st_mtime, reverse=True)[:limit]
    except Exception: files = []
    for f in files:
        L = _stream_recs(os.path.join(D, f))
        if not L: continue
        done = sum(1 for r in L if r.get("status") == "DONE"); wrong = sum(1 for r in L if r.get("verified") is False)
        ts = [r.get("t") for r in L if r.get("t")]; span = (max(ts) - min(ts) + max(r.get("wall_ms") or 0 for r in L) / 1000.0) if ts else 0
        lat = sorted(r["latency_s"] for r in L if r.get("latency_s") is not None); p95 = lat[min(len(lat) - 1, int(round(0.95 * (len(lat) - 1))))] if lat else None
        out.append({"sid": f[:-6], "n": len(L), "done": done, "wrong": wrong, "lost": len(L) - done, "rate": round(len(L) / span, 2) if span else None,
                    "met": sum(1 for r in L if r.get("met") is True), "missed": sum(1 for r in L if (r.get("outcome") == "late") or (r.get("outcome") is None and r.get("met") is False and r.get("verified") is not False and r.get("status") == "DONE")), "p95": p95,
                    "window": "last %d records" % _KEEP, "t_last": max(ts) if ts else None, "jobs": L})
    with _sclk: _SCA[limit] = {"t": time.time(), "val": out}
    return out
def recent_jobs(limit=25):
    J = []
    for s in streams(3):
        for r in s["jobs"]:
            j = {k: r.get(k) for k in ("job", "status", "verified", "cut", "wall_ms", "t", "seq", "latency_s", "deadline_s", "met", "replaced", "outcome")}
            j["bad"] = sorted(set(v.get("node") for v in (r.get("nodes") or {}).values() if v.get("verified") is False or v.get("status") in ("WITHDRAWN", "FAILED")))
            j["moved"] = sorted(set(a[0].get("node") for a in (r.get("replaced") or {}).values() if a and a[0].get("node")))
            J.append(j)
    J.sort(key=lambda r: r.get("t") or 0, reverse=True); return J[:limit]
def _ts(r): return r.get("ts") or r.get("t") or r.get("time") or 0
def debug(jid):
    """Everything HAPI knows about one job: the answer record, the provenance, and the ledger records it produced."""
    rec = lookup(jid); prov = None
    p = cfg.STATE + "/results/%s.json" % jid
    if os.path.exists(p): prov = json.load(open(p))
    if rec is None:
        for s in streams(6):
            for r in s["jobs"]:
                if r.get("job") == jid: rec = r
    L = [r for r in ledger.records() if r.get("job") == jid or (r.get("job") or "").startswith(jid + ".")]
    return {"job": jid, "record": rec, "provenance": prov, "ledger": sorted(L, key=_ts)}
_PROF = {"t": 0.0, "val": None, "busy": False}; _plock = threading.Lock()
def profile_all(ttl=20.0):
    """Cached, single-flight, bounded. The page never waits on a recompute: while one runs, the last result is served."""
    t0 = time.time()
    with _plock:
        fresh = _PROF["val"] is not None and t0 - _PROF["t"] < ttl
        if fresh or (_PROF["busy"] and _PROF["val"] is not None): return _PROF["val"]
        _PROF["busy"] = True
    try:
        v = _profile_compute()
        with _plock: _PROF["t"] = time.time(); _PROF["val"] = v
        return v
    finally:
        with _plock: _PROF["busy"] = False

def _profile_compute(days=2):
    now = time.time(); man, rows = H.evidence(30); out = {}
    for n in rows:
        R = ledger.by_node(n, days)                      # this board's records only
        jr = [r for r in R if r.get("kind") == "job" and r.get("ms") is not None]
        gr = [r for r in R if r.get("kind") == "golden"]
        ok = sorted(r["ms"] for r in jr if r.get("verified"))
        fails = [r for r in gr if r.get("ok") is False and r.get("ms") is not None]
        out[n] = {"role": (man.get("assignments") or {}).get(n, {}).get("role"), "ready": rows[n].get("ready"),
                  "jobs": len(jr), "verified": len(ok), "wrong": sum(1 for r in jr if r.get("verified") is False),
                  "run_p50": ok[len(ok) // 2] if ok else None, "run_p95": ok[min(len(ok) - 1, int(round(0.95 * (len(ok) - 1))))] if ok else None,
                  "golden_ok": sum(1 for r in gr if r.get("ok")), "golden_fail": len(fails),
                  "last_fail_ago": round(now - _ts(max(fails, key=_ts))) if fails and _ts(max(fails, key=_ts)) else None}
    W = []
    for s_ in streams(3): W += s_["jobs"]
    W = sorted(W, key=lambda r: r.get("t") or 0)[-200:]
    def pct(v, q): v = sorted(x for x in v if x is not None); return (v[min(len(v) - 1, int(round(q * (len(v) - 1))))] if v else None)
    st = {"place": [(r.get("stages") or {}).get("place") for r in W]}
    for k in ("lease", "golden", "run", "verify", "release"): st[k] = [v.get("stages", {}).get(k) for r in W for v in (r.get("nodes") or {}).values()]
    stages = {k: {"p50": pct(v, 0.5), "p95": pct(v, 0.95), "n": len([x for x in v if x is not None])} for k, v in st.items()}
    last = streams(1); lat = [r.get("latency_s") for r in (last[0]["jobs"] if last else []) if r.get("latency_s") is not None]
    series, gfail = {}, {}
    for n in rows:
        R = ledger.by_node(n, days)
        series[n] = [[round(_ts(r)), r["ms"]] for r in sorted((r for r in R if r.get("kind") == "job" and r.get("ms") is not None and r.get("verified")), key=_ts)[-60:]]
        gfail[n] = [round(_ts(r)) for r in R if r.get("kind") == "golden" and r.get("ok") is False and r.get("ms") is not None and now - _ts(r) < 86400]
    heat = {}
    for r in W:
        for k, v in (r.get("nodes") or {}).items():
            for st_, ms in (v.get("stages") or {}).items(): heat.setdefault(v.get("node"), {}).setdefault(st_, []).append(ms)
    heat = {n: {k: pct(v, 0.5) for k, v in d.items()} for n, d in heat.items()}
    return {"nodes": out, "stages": stages, "windows": len(W), "last_stream": last[0]["sid"] if last else None, "latencies": lat, "series": series,
            "golden_fails": gfail, "heat": heat, "now": now, "age_s": 0,
            "deadline": next((r.get("deadline_s") for r in (last[0]["jobs"] if last else []) if r.get("deadline_s")), None)}
def audits(n=12):
    try: L = [json.loads(l) for l in open(cfg.STATE + "/audits.jsonl")]
    except Exception: L = []
    return {"n": len(L), "clean": sum(1 for r in L if r["verdict"] == "CLEAN" and not r.get("partial")), "partial": sum(1 for r in L if r["verdict"] == "CLEAN" and r.get("partial")),
            "discrepancy": sum(1 for r in L if r["verdict"] != "CLEAN"), "recent": L[-n:][::-1]}
def spool_purge():
    n = 0
    for f in os.listdir(os.path.join(SPOOL, "new")):
        if f.endswith(".json"): os.remove(os.path.join(SPOOL, "new", f)); n += 1
    return n
def counts(): return {st: len([f for f in os.listdir(os.path.join(SPOOL, st)) if f.endswith(".json")]) for st in ("new", "active", "done")}

QMAX = int(os.environ.get("HAPI_DOOR_QMAX", 4))   # queue limit with the whole cluster READY
class H(BaseHTTPRequestHandler):
    man = None; rows = None; t_ev = 0.0; lock = threading.Lock()
    def _json(self, code, obj):
        b = json.dumps(obj, sort_keys=True).encode(); self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def log_message(self, *a): pass
    @classmethod
    def evidence(cls, max_age=60):
        with cls.lock:
            if time.time() - cls.t_ev > max_age:
                cls.man, cls.rows = execute.evidence(); cls.t_ev = time.time(); prev = getattr(cls, "_last", {}); cur = {}
                for n, r in cls.rows.items():
                    key = (r.get("ready"),) + tuple(r.get(k) for k in "PSEDHMC"); cur[n] = key
                    if prev.get(n) != key: blackbox.log("RDY", n, *([{True: 1, False: 0}.get(x, 2) for x in key] + ["; ".join(r.get("notes") or [])]))
                    if r.get("received"): blackbox.log("EVID", n, time.time() - float(r["received"]), (r.get("uptime_s") or 0))
                cls._last = cur
            return cls.man, cls.rows
    def do_GET(self):
        if self.path in ("/", "/index.html"):
            b = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "console.html"), "rb").read()
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.send_header("Content-Length", str(len(b))); self.end_headers(); return self.wfile.write(b)
        if self.path == "/api/state":
            man, rows = self.evidence(30)
            ready = {n: dict({k: r.get(k) for k in ("ready", "P", "S", "E", "D", "H", "M", "C", "notes")}, role=((man.get("assignments") or {}).get(n) or {}).get("role"),
                         fabric=(((r.get("fpga") or {}).get("loaded") or {}).get("name") if isinstance(r.get("fpga"), dict) else None)) for n, r in rows.items()}
            def _unit(role):        # fabric or soc, from the role's own catalog
                try:
                    nm, ver = (role or "@").split("@"); c = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "roles", nm, ver, "catalog.json")))
                    u = {e.get("unit") for fs in c.get("functions", {}).values() for e in fs}
                    return "soc" if u == {"soc"} else "fabric"
                except Exception: return None
            def _lc(role):                                       # lane capacity from the role's catalog (20 khnum / 4 aten)
                try:
                    nm, ver = (role or "@").split("@"); c = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "roles", nm, ver, "catalog.json")))
                    return max((e.get("lanes") or 0) for fs in c.get("functions", {}).values() for e in fs) or c.get("lanes")   # declared by the role package only
                except Exception: return None
            for n, r in rows.items():
                try: h = json.load(open(cfg.EVID + "/%s.json" % n)).get("host") or {}   # probe-collected host facts
                except Exception: h = {}
                ready[n].update(lanes_cap=_lc(ready[n].get("role")), cores=h.get("cores"), isa=h.get("machine"), load1=h.get("load1"), cls=((man.get("nodes") or {}).get(n) or {}).get("class"), unit=_unit(ready[n].get("role")))
            rec = [r.get("received") for r in rows.values() if r.get("received")]
            try: inf = json.load(open(cfg.STATE + "/inflight.json")); busy = inf.get("lanes", {}) if time.time() - inf.get("t", 0) < 120 else {}
            except Exception: busy = {}
            return self._json(200, {"host": socket.gethostname(), "t_ev": self.t_ev, "ev_age": round(time.time() - min(rec), 1) if rec else None, "ev_window": 120, "audits": audits(), "busy": busy, "capacity": {"lanes_cap": sum(x.get("lanes_cap") or 0 for x in ready.values()), "lanes_used": sum(busy.values()), "cores": sum(x.get("cores") or 0 for x in ready.values())}, "nodes": len(rows), "ready_n": sum(1 for r in rows.values() if r.get("ready") is True),
                                    "ready": ready, "spool": counts(), "streams": [{k: v for k, v in s.items() if k != "jobs"} for s in streams()], "jobs": recent_jobs()})
        if self.path.startswith("/assets/"):
            f = os.path.join(ASSETS, os.path.basename(self.path[8:]))
            if not os.path.exists(f): return self._json(404, {"error": "no asset"})
            b = open(f, "rb").read(); self.send_response(200); self.send_header("Content-Type", "image/jpeg" if f.endswith((".jpg", ".jpeg")) else "image/png"); self.send_header("Content-Length", str(len(b))); self.send_header("Cache-Control", "max-age=3600"); self.end_headers(); return self.wfile.write(b)
        if self.path.startswith("/api/debug/"): return self._json(200, debug(self.path[11:].strip("/").replace("/", "").replace("..", "")))
        if self.path == "/api/profile": return self._json(200, profile_all())
        if self.path.startswith("/api/result/"):
            p = cfg.STATE + "/results/%s.json" % self.path[12:].strip("/").replace("/", "").replace("..", "")
            return self._json(200, json.load(open(p))) if os.path.exists(p) else self._json(404, {"error": "no result"})
        if self.path == "/jobs": return self._json(200, counts())
        if self.path.startswith("/jobs/"):
            r = lookup(self.path[6:].strip("/")); return self._json(200, r) if r else self._json(404, {"error": "no such job"})
        if self.path == "/ready":
            man, rows = self.evidence(); return self._json(200, {n: {k: r.get(k) for k in ("ready", "P", "S", "E", "D", "H", "M", "C", "notes")} for n, r in rows.items()})
        self._json(404, {"error": "GET / | /api/state | /api/result/<id> | /jobs | /jobs/<id> | /ready"})
    def do_POST(self):
        if self.path != "/jobs": return self._json(404, {"error": "POST /jobs"})
        try: spec = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        except Exception as e: return self._json(400, {"error": "bad json: %s" % e})
        man, rows_ = self.evidence(); errs, _ = jobmod.validate(spec, man)
        if errs: return self._json(422, {"error": "invalid job", "detail": errs})
        # HAPI-BACKPRESSURE: the queue is bounded by what the cluster can serve now. A window refused at the door is
        # shed (and recorded by its producer), never queued to go stale. Limit = QMAX x READY/total, at least 1.
        rn = sum(1 for r in rows_.values() if r.get("ready") is True); nn = max(1, len(rows_)); lim = max(1, int(QMAX * rn / nn)); q = counts()["new"]
        if q >= lim:
            print("DOOR 503 backpressure: queue %d >= limit %d (READY %d/%d)" % (q, lim, rn, nn), flush=True)
            b = json.dumps({"error": "backpressure", "why": "queue %d >= limit %d (READY %d/%d)" % (q, lim, rn, nn), "retry_after_s": 5}).encode()
            self.send_response(503); self.send_header("Content-Type", "application/json"); self.send_header("Retry-After", "5")
            self.send_header("Content-Length", str(len(b))); self.end_headers(); return self.wfile.write(b)
        jid = spool_put(spec); self._json(202, {"job": jid, "status": "queued"})

def main(argv):
    if not argv: print(__doc__); return 2
    if argv[0] == "serve":
        port = int(argv[1]) if len(argv) > 1 else PORT; H.evidence()
        srv = ThreadingHTTPServer(("0.0.0.0", port), H); print("INGEST listening on :%d  spool=%s  %s" % (port, SPOOL, counts()), flush=True)
        try: srv.serve_forever()
        except KeyboardInterrupt: pass
        return 0
    if argv[0] == "push":
        spec = json.load(open(argv[1])); port = int(os.environ.get("HAPI_INGEST_PORT", PORT)); host = cfg.DOOR_HOST
        req = urllib.request.Request("http://%s:%d/jobs" % (host, port), data=json.dumps(spec).encode(), headers={"Content-Type": "application/json"})
        try: r = json.load(urllib.request.urlopen(req, timeout=10))
        except urllib.error.HTTPError as e: print("REJECTED:", e.read().decode()); return 1
        print("QUEUED %s" % r["job"])
        if "--wait" in argv:
            while True:
                time.sleep(0.5); s = json.load(urllib.request.urlopen("http://%s:%d/jobs/%s" % (host, port, r["job"]), timeout=10))
                if s.get("status") not in ("queued", "running"):
                    print("%s %s verified=%s cut=%s" % (s["status"], r["job"], s.get("verified"), s.get("cut"))); return 0 if s["status"] == "DONE" and s.get("verified") is not False else 1
        return 0
    if argv[0] == "purge": print("purged %d queued window(s)" % spool_purge()); return 0
    if argv[0] == "status":
        r = lookup(argv[1]); print(json.dumps(r, indent=1, sort_keys=True) if r else "no such job"); return 0 if r else 1
    print(__doc__); return 2

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
