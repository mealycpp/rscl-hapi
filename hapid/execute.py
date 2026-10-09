#!/usr/bin/env python3
"""L9 Executor: run ONE job where the placer decided, verify, record provenance.
  hapi submit spec.json      place -> lease node -> pre-dispatch golden -> run -> verify -> ledger"""
import sys as _sys, os as _os; _sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".")); import cfg
import hashlib, json, os, re, socket, subprocess, sys, threading, time, uuid
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import assure, ledger, place as placer, verdict
ROOT = verdict.ROOT
PROBE = os.path.join(ROOT, "hapid", "probes", "probe_all.sh")
SSH_MUX = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "ControlMaster=auto", "-o", "ControlPath=~/.ssh/hapi-cm-%C", "-o", "ControlPersist=120", "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2"]  # one handshake per node per 2 min

def _host(man, n): return verdict.host_of(man, n)
def _port(man, n):
    spec = man["assignments"][n]["role"]; r = verdict._roles(ROOT)(spec)
    return int(r["endpoint"]["port"]), spec, r

def lease(man, n, job, acquire=True, w=1, cap=1):
    """Per-board counting lease: this job takes w of cap slots (lanes). One slot file per job under flock, expiry 600 s.
    Plain sh on the board -- no interpreter start -- so a lease costs a round trip, not a Python boot."""
    cmd = ("JOB=%s; W=%d; CAP=%d; ACQ=%d\n" % (job, int(w), int(cap), 1 if acquire else 0) +
           "D=/var/lib/hapi/job.slots; mkdir -p $D; exec 9>$D/.lock; flock -x 9\n"
           "now=$(date +%s); used=0\n"
           "for f in $D/*; do [ -f \"$f\" ] || continue; read w exp < \"$f\" 2>/dev/null || continue\n"
           "  if [ \"${exp:-0}\" -le \"$now\" ]; then rm -f \"$f\"; continue; fi\n"
           "  [ \"$(basename \"$f\")\" = \"$JOB\" ] || used=$((used+w)); done\n"
           "if [ \"$ACQ\" = 1 ]; then\n"
           "  if [ $((used+W)) -gt $CAP ]; then echo \"{\\\"ok\\\": false, \\\"used\\\": $used, \\\"cap\\\": $CAP}\"; exit 0; fi\n"
           "  echo \"$W $((now+600))\" > \"$D/$JOB\"; used=$((used+W))\n"
           "else rm -f \"$D/$JOB\"; fi\n"
           "echo \"{\\\"ok\\\": true, \\\"used\\\": $used, \\\"cap\\\": $CAP}\"\n")
    if n == socket.gethostname(): p = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=20)   # this host: a local file, no ssh
    else: p = subprocess.run(["ssh"] + SSH_MUX + ["xilinx@" + _host(man, n), cmd], capture_output=True, text=True, timeout=20)
    try: return json.loads(p.stdout.strip().splitlines()[-1])
    except Exception: return {"ok": False, "error": (p.stderr or p.stdout)[-200:]}

INFLIGHT = {}; _ilock = threading.Lock(); _capc = {}   # master-side occupancy in lanes: what this dispatcher has placed or running per board
def _cap(man, board, fn, impl):
    key = (board, fn, impl)
    if key not in _capc:
        try: _capc[key] = int(next(i for i in assure.catalog(man["assignments"][board]["role"])["functions"][fn] if i["impl"] == impl).get("lanes", 1))
        except Exception: _capc[key] = 1
    return _capc[key]
_admlock = threading.Lock()
def _declared(man, board, fn, impl):   # the role's catalog states a lane count for this implementation
    try: return "lanes" in next(i for i in assure.catalog(man["assignments"][board]["role"])["functions"][fn] if i["impl"] == impl)
    except Exception: return False
def _load(man, jobspec, k, board, impl):
    with _ilock: used = INFLIGHT.get(board, 0) + VERIFYING.get(board, 0)   # a board busy checking is busy
    return used / float(_cap(man, board, jobspec["graph"]["nodes"][k]["fn"], impl))
VERIFYING = {}
def _vbusy(board, delta):
    with _ilock: VERIFYING[board] = max(0, VERIFYING.get(board, 0) + delta)
def _occupy(board, delta):
    with _ilock:
        INFLIGHT[board] = max(0, INFLIGHT.get(board, 0) + delta)
        try:   # shared with the console: what this dispatcher has in flight, per board
            json.dump({"t": time.time(), "pid": os.getpid(), "lanes": {k: v for k, v in INFLIGHT.items() if v}}, open(cfg.STATE + "/inflight.json.tmp", "w")); os.replace(cfg.STATE + "/inflight.json.tmp", cfg.STATE + "/inflight.json")
        except Exception: pass

GOLDEN_TMIN = float(os.environ.get("HAPI_GOLDEN_TIMEOUT_MIN_S", 3.0))
STAGE_TMIN = float(os.environ.get("HAPI_STAGE_TIMEOUT_MIN_S", 5.0))   # HAPI-STFLOOR (Oct 6): 5 s, was 10 s (Sep 21, for a 30 s deadline); at 15 s the floor must leave room for one re-placement. Still 20x an R2 run median
def stage_timeout(n, impl, deadline_s):
    """HAPI-STIME: how long one request may take on this board before it counts as refused. A board that reboots
    mid-request never answers; waiting the whole window deadline for it (Sep 21 smoke: 'deadline 30s exceeded with
    d3,d5,d8 running') leaves no time to re-place. 10x the board's own verified time for this implementation, never
    under STAGE_TMIN, never over the deadline."""
    med, _k = ledger.profile(n, impl)
    t = max(STAGE_TMIN, 10.0 * med / 1000.0) if med else float(deadline_s)
    return min(float(deadline_s), t)
def golden_now(man, n, r):
    h2 = r["golden"].get("h2"); g = h2 if isinstance(h2, dict) else None
    if not g: return True, "no h2", 0
    # HAPI-GTIME: a frozen worker accepts the TCP connection and never answers; waiting the role's generic 10 s for it
    # is 10 s of deadline spent learning nothing. Wait 10x this board's own verified golden time, never under GOLDEN_TMIN.
    med, _k = ledger.profile(n, "golden")
    if med: g = dict(g, timeout_s=min(float(g.get("timeout_s", 10)), max(GOLDEN_TMIN, 10.0 * med / 1000.0)))
    _pace(_host(man, n))
    return verdict.run_kat(_host(man, n), _port(man, n)[0], g)

# ---- HAPI-FRESH: lane-addressed fresh challenge at lease time (NG-RES). The pre-dispatch check is no longer the role's
# pinned known answer (which a fault can pass by special-casing that one request -- wrongsub does exactly that) but W fresh
# random inputs of the kind the job will use, checked against the master's software twin. W = the job's width, so the
# challenge occupies the lanes the job will occupy (both workers assign a request's jobs to lanes by position).
# Roles without a twin (aten sign/root/verify) get a fresh SHAKE wave of the same width on the same lanes, then the pinned
# KAT is skipped. HAPI_CHALLENGE=fixed restores the pinned KAT for comparison.
# HAPI-POOL (Oct 5): the khnum twin (pure-Python Ascon, ~9.4 ms per lane on this A53) no longer runs here, in the
# challenge thread, under the dispatcher's interpreter lock with every other leaf stage of the window: pool.py computes
# (input, answer) pairs ahead of time in its own process and this function draws w of them, each used once. The input is
# as random and as unseen by the node as before; what is sent and how it is checked are unchanged. A short stock is made
# up inline, as before, and `stats` (when given) records the split: twin_ms, wall_ms, pool=[hit, miss]. The ledger's
# `ms` stays the request alone, as it always was (26 Sep: ~90 ms on an R2 board).
CHALLENGE_MODE = os.environ.get("HAPI_CHALLENGE", "fresh")
def fresh_challenge(man, n, im, w, r, stats=None):
    if CHALLENGE_MODE != "fresh": return golden_now(man, n, r)
    host = _host(man, n); port = _port(man, n)[0]; w = max(1, int(w or 1)); fixed = False
    S = stats if stats is not None else {}; t0 = time.time()
    if im.get("op") == "jobs" and im.get("msg_bytes") and "cxof" in str(im.get("software_twin", "")).lower():
        import cxof_twin, pool
        mb = int(im["msg_bytes"]); cs = "hapi-fresh"
        got = pool.draw(mb, cs, w); _t = time.time()
        jobs = [[h, cs] for h, _e in got]; exp = [e for _h, e in got]
        for _ in range(w - len(got)):          # stock short (first window, pool off, child dead): inline, as before, and say so
            m = os.urandom(mb); jobs.append([m.hex(), cs]); exp.append(cxof_twin.cxof(m, cs.encode()).hex())
        S["twin_ms"] = round((time.time() - _t) * 1000, 1); S["pool"] = [len(got), w - len(got)]
        req = {"jobs": jobs}; key = "res"
    elif im.get("op") in ("wave", "sign", "root", "verify", "sphincs"):
        import shake_twin
        _t = time.time()
        jobs = [{"mode": 1, "iters": 1, "a_hex": os.urandom(32).hex(), "b_hex": os.urandom(32).hex()} for _ in range(w)]
        req = {"op": "wave", "jobs": jobs}; key = "results_hex"; exp = [shake_twin.golden(j) for j in jobs]
        S["twin_ms"] = round((time.time() - _t) * 1000, 1)   # hashlib SHAKE: microseconds; recorded so the two twins compare
    else:
        return golden_now(man, n, r)
    g = (r.get("golden") or {}).get("h2") or {}; tmo = float(g.get("timeout_s", 10)) if isinstance(g, dict) else 10.0
    med, _k = ledger.profile(n, "golden")
    if med: tmo = min(tmo, max(GOLDEN_TMIN, 10.0 * med / 1000.0))
    _pace(host, gap=max(0.004, float(im.get("min_gap_ms") or 0) / 1000.0))
    resp, ms = verdict.txn(host, port, req, timeout=tmo)
    S["wall_ms"] = round((time.time() - t0) * 1000, 1)       # the whole challenge as this thread saw it: twin + pace + request
    got = resp.get(key) if isinstance(resp, dict) else None
    if got is None: return False, "FRESH no result: %s" % str(resp)[:80], ms
    if list(got) != exp:
        bad = [i for i, (a, b) in enumerate(zip(list(got), exp)) if a != b] or ["len"]
        return False, "FRESH MISMATCH lanes %s of %d" % (bad[:6], w), ms
    return True, "", ms

_pace_lock = threading.Lock(); _pace_last = {}
def _pace(host, gap=0.004):
    """All HAPI processes on this master leave >= gap between consecutive requests to one aten worker
    (its ring protocol is sensitive to back-to-back commands). A per-host timestamp file under flock."""
    import fcntl
    p = cfg.STATE + "/pace-%s" % host.replace("/", "_")
    with _pace_lock:
        try:
            with open(p, "a+") as f:
                fcntl.flock(f, fcntl.LOCK_EX); f.seek(0)
                try: last = float(f.read().strip() or 0)
                except ValueError: last = 0.0
                w = last + gap - time.time()
                if w > 0: time.sleep(w)
                f.seek(0); f.truncate(); f.write("%.6f" % time.time()); f.flush()
        except Exception:
            w = _pace_last.get(host, 0) + gap - time.time()
            if w > 0: time.sleep(w)
            _pace_last[host] = time.time()
def run_fn(man, n, im, fn_input, timeout):
    port, spec, r = _port(man, n)
    if im.get("composite") == "merkle":   # one stage = all tree levels, one wave per level, same board
        host = _host(man, n); level = list(fn_input["leaves"]); levels = []; t0 = time.time(); it = int(fn_input.get("iters", 1) or 1)   # HAPI-LONGTREE: H^iters per merge
        while len(level) > 1:
            jobs = [{"mode": 1, "iters": it, "a_hex": level[i], "b_hex": level[i + 1]} for i in range(0, len(level) - 1, 2)] + ([] if len(level) % 2 == 0 else [])
            _pace(host); resp, _ = verdict.txn(host, port, {"op": "wave", "jobs": jobs}, timeout=timeout)
            if not resp.get("ok") or resp.get("n") != len(jobs): return {"ok": False, "error": "wave failed at level %d: %s" % (len(levels), str(resp)[:120])}, (time.time() - t0) * 1000
            nxt = list(resp["results_hex"]) + ([level[-1]] if len(level) % 2 else []); levels.append(jobs); level = nxt
        return {"ok": True, "root_hex": level[0], "levels": len(levels)}, (time.time() - t0) * 1000
    _gap = float(im.get("min_gap_ms") or 0) / 1000.0          # declared by the role: minimum spacing between requests
    if _gap: _pace(_host(man, n), gap=_gap)
    if im.get("request_key"): req = {im["request_key"]: fn_input} if im["op"] == "jobs" else {im["request_key"]: fn_input, "op": im["op"]}
    else: req = dict(fn_input); req["op"] = im["op"]
    t0 = time.time(); resp, ms = verdict.txn(_host(man, n), port, req, timeout=timeout)
    return resp, ms

def twin_verify(im, fn_input, result):
    """True/False from the master's software twin of this implementation, or None if there is none for it.
    merkle composite (aten wave_tree): the same level-by-level pairing as run_fn, SHAKE-256/32 per pair;
    lane jobs (khnum): Ascon-CXOF128 per NIST SP 800-232."""
    try:
        if im.get("composite") == "merkle":
            import shake_twin
            level = list(fn_input["leaves"]); it = int(fn_input.get("iters", 1) or 1)
            while len(level) > 1:
                nxt = [shake_twin.golden({"mode": 1, "iters": it, "a_hex": level[i], "b_hex": level[i + 1]}) for i in range(0, len(level) - 1, 2)]
                level = nxt + ([level[-1]] if len(level) % 2 else [])
            return level[0] == result.get("root_hex")
        if isinstance(fn_input, list) and fn_input and isinstance(fn_input[0], (list, tuple)) and isinstance(result.get("res"), list) \
                and "cxof" in str(im.get("software_twin", "")).lower():
            import cxof_twin
            return not cxof_twin.check(fn_input, result["res"])
    except Exception:
        return None
    return None

SIG_FIELDS = ("leaf", "md_hex", "sig_hex", "auth_hex")
def verify_cross(man, jobspec, chosen_node, sign_input, sig, verifier):
    """verify(sig) on a second node with the root from a fresh root_leaf there.
    HAPI-SIGSHAPE: a signature missing a field is an unverifiable answer (False), never an exception -- Sep 22 final
    matrix: 47 KeyError('leaf') on aup1 raised out of here, each one benched a healthy AUP, 110 windows lost."""
    if not isinstance(sig, dict) or any(k not in sig for k in SIG_FIELDS):
        return False, None
    port, spec, r = _port(man, verifier)
    p = {k: sign_input[k] for k in ("seed_hex", "bits", "h")}
    rl, _ = verdict.txn(_host(man, verifier), port, dict(p, op="root_leaf", leaf=sig["leaf"]), timeout=15)
    if not isinstance(rl, dict) or "root_hex" not in rl: return False, None
    v, ms = verdict.txn(_host(man, verifier), port, dict(p, op="verify", leaf=sig["leaf"], md_hex=sig["md_hex"],
                                                       sig_hex=sig["sig_hex"], auth_hex=sig["auth_hex"], root_hex=rl["root_hex"]), timeout=15)
    return bool(isinstance(v, dict) and v.get("valid")), ms

def evidence():
    """(manifest, rows) from the evidence on disk, with the master's receive-time stamps. Probes nothing."""
    man, rows = verdict.compute()
    for n, r in rows.items():
        try: r["received"] = json.load(open("%s/%s.json" % (verdict.EV, n))).get("received")
        except Exception: pass
    return man, rows

def fresh():
    """Probe every node now, then evidence()."""
    t0 = time.time(); subprocess.run([PROBE], capture_output=True); fresh.last_ms = round((time.time() - t0) * 1000, 1)
    return evidence()
fresh.last_ms = None

# ---- HAPI-POLICY: the same dispatcher with stages switched off, for the controlled-interval ablation (NG-RES T2).
#   hapi            evidence at placement, lease challenge (pre-dispatch golden), run, result check   (unchanged path)
#   readiness-only  evidence at placement; no challenge, no result check
#   lease-only      evidence at placement + challenge; no result check
#   check-only      NO readiness evidence (every assigned node is a candidate); no challenge; result check only
# Selected by HAPI_POLICY (stream sets it from S["policy"]). Nothing else -- timeouts, retries, leases, ledger -- changes.
POLICIES = ("hapi", "readiness-only", "lease-only", "check-only", "check-memory")   # check-memory: evidence + refutation memory, no challenge, result check
def policy():
    p = os.environ.get("HAPI_POLICY", "hapi")
    if p not in POLICIES: raise SystemExit("HAPI_POLICY must be one of %s, not %r" % (", ".join(POLICIES), p))
    return p
def _blind(man, rows):
    """check-only: rows with every coordinate asserted, so placement sees no readiness evidence at all."""
    out = {}
    for n, a in man["assignments"].items():
        r = dict(rows.get(n) or {}); r.update({k: True for k in assure.COORDS})
        r.update(ready=True, failed=[], undet=[], collect_failed=False, unassigned=not a.get("role"), notes=list(r.get("notes") or []) + ["policy: check-only, evidence ignored"])
        out[n] = r
    return out

# ---- HAPI-REFUTE: use-time refutation is evidence
# A board that failed a lease (unreachable), a pre-dispatch golden, a run, or a cross-check has been refuted at the
# moment of use. Before this, the refutation stayed inside one window (its `banned` set) and every other window kept
# placing on the board until the next evidence refresh (up to refresh_s + probe time). Now the dispatcher treats the
# refutation as evidence: the board is not placed again until evidence RECEIVED AFTER the refutation says READY.
# Dispatcher-local; the verdict (and the referee's view of it) is unchanged.
SUSPECT = {}; _slock = threading.Lock()
_AMBIG = ("timed out", "timeout", "TimeoutError", "timeout(")
# HAPI-SILENT (Sep 25, flnight2 runs 5/8): a SIGSTOPped worker still accepts connections (the kernel does) and never
# answers. Every window that drafted it paid the full challenge timeout, was told "ambiguous", and the next window
# drafted it again (4x per run; 26 % of windows lost or late vs 8 % naive; a 95 s queue tail after a 40 s fault).
# The board's OS knows the difference between busy and stopped: ask it, over the ssh mux the lease already uses,
# only on the timeout path. Stopped / zombie / no main PID is definitive; running or sleeping stays ambiguous.
SILENT = ("T", "t", "Z", "X", "nopid")   # stopped, tracing-stopped, zombie, dead, no main pid: nothing will answer
def worker_state(node, man=None):
    """(state, unit): the declared worker unit's main process State as /proc reports it ('R','S','T','Z',..., 'nopid'),
    None when the board could not be asked (ssh) or the role declares no unit. One ssh round trip, ~0.3 s on the mux."""
    try:
        import yamlmini
        man = man or yamlmini.yload(os.path.join(ROOT, "manifest", "nile.yaml"))
        n, v = man["assignments"][node]["role"].split("@")
        unit = (yamlmini.yload(os.path.join(ROOT, "roles", n, v, "role.yaml")).get("worker") or {}).get("unit")
        if not unit: return None, None
        cmd = "p=$(systemctl show -p MainPID --value %s 2>/dev/null); if [ \"${p:-0}\" -gt 0 ] 2>/dev/null; then awk '/^State:/{print $2}' /proc/$p/status 2>/dev/null || echo nopid; else echo nopid; fi" % unit
        pr = subprocess.run(["ssh"] + SSH_MUX + ["xilinx@" + _host(man, node), cmd], capture_output=True, text=True, timeout=8)
        s = pr.stdout.strip().splitlines()[-1].strip() if pr.returncode == 0 and pr.stdout.strip() else None
        return (s or None), unit
    except Exception:
        return None, None
def suspect(node, why):
    """Refute a board for the whole dispatcher. Definitive refusals refute: a wrong known answer, a cross-check mismatch,
    a failed run, a refused or unreachable connection -- and, since HAPI-TIMEOUT (Oct 6), a timeout at use.
    History: a timeout was ambiguous (Sep 21 smoke3: healthy pynq-khnum refuted at 5 s, aup1 lost as a verifier), then
    HAPI-SILENT (Sep 25) refuted only when the board's OS reported the worker stopped/zombie/gone. That rule cannot name a
    worker that is alive and hung (HAPI-BLACKHOLE: process running, port accepting, nothing ever answered): every window
    paid the timeout and the next drafted the board again. Since Sep 21 the timeouts are 10x the board's own verified
    median (never under 3 s for a challenge, 10 s for a stage): a board that cannot answer within ten times its own
    record is not capable for this deadline, busy or hung, and the capability predicate C(t, x, d) says so. So a timeout
    refutes, until evidence received after the refutation says READY (at most one refresh period). The OS state is
    still asked for and RECORDED in the reason (busy S/R vs stopped T/Z) so the price of refuting a merely busy board,
    F_N, is countable from the record."""
    if not node: return
    w = str(why)
    with _slock:
        if node in SUSPECT: return                                       # already refuted: no second ssh, no second line
    unreachable = any(x in w.lower() for x in ("refused", "no route", "connect to host", "ssh:", "unreachable"))   # sshd itself not answering: the host is gone, not busy
    if any(a in w for a in _AMBIG) and not unreachable:
        st, unit = worker_state(node)
        w = ("silent: %s state %s after %s" % (unit, st, w[:80])) if st in SILENT else ("timeout at use (worker state %s): %s" % (st, w[:80]))
    with _slock: SUSPECT[node] = (time.time(), w[:160])
    sys.stderr.write("refuted at use: %s %s\n" % (node, w[:120])); sys.stderr.flush()
def screened(rows):
    """rows with every refuted board marked not READY (H false) until fresher evidence clears it."""
    with _slock: S = dict(SUSPECT)
    if not S: return rows
    out = dict(rows)
    for n, (t, why) in S.items():
        r = rows.get(n)
        if r is None: continue
        try: rec = float(r.get("received") or 0)
        except (TypeError, ValueError): rec = 0.0
        if rec > t:   # evidence taken after the refutation decides from here on, whatever it says
            with _slock:
                if SUSPECT.get(n, (None,))[0] == t: SUSPECT.pop(n, None)
            continue
        rr = dict(r); rr["H"] = False; rr["ready"] = False; rr["notes"] = list(r.get("notes") or []) + ["refuted at use: %s" % why]
        out[n] = rr
    return out

# ---- references between graph nodes: "$input.batch", "$h1.out[0]", "$input.msg.seed_hex", or a JSON template holding them
REF = re.compile(r"\$([A-Za-z0-9_]+)((?:\.[A-Za-z0-9_]+|\[\d+\]|\[\*\])*)")   # HAPI-SPLAT: a trailing [*] inside a list splices every element in
def _walk(v, path):
    for m in re.finditer(r"\.([A-Za-z0-9_]+)|\[(\d+)\]", path):
        v = v[m.group(1)] if m.group(1) is not None else v[int(m.group(2))]
    return v
def _ref(name, path, inp, outs):
    if name == "input": return _walk(inp, path)
    if name not in outs: raise KeyError("$%s referenced before it produced output" % name)
    if not path.startswith(".out"): raise KeyError("$%s%s: a node reference must be $%s.out..." % (name, path, name))
    return _walk(outs[name], path[4:])
def resolve(t, inp, outs):
    if isinstance(t, dict): return {k: resolve(v, inp, outs) for k, v in t.items()}
    if isinstance(t, list):
        out = []
        for v in t:
            m = REF.fullmatch(v) if isinstance(v, str) else None
            if m and m.group(2).endswith("[*]"):      # "$d1.out[*]" -> all of d1's outputs, spliced (a tree over every leaf digest, not the first)
                val = _ref(m.group(1), m.group(2)[:-3], inp, outs)
                if not isinstance(val, list): raise KeyError("%s: [*] needs a list, got %s" % (v, type(val).__name__))
                out.extend(val)
            else: out.append(resolve(v, inp, outs))
        return out
    if isinstance(t, str):
        m = REF.fullmatch(t)
        if m: return _ref(m.group(1), m.group(2), inp, outs)
        return REF.sub(lambda m: str(_ref(m.group(1), m.group(2), inp, outs)), t)
    return t
def deps(t):
    return set(n for n, _ in REF.findall(json.dumps(t)) if n != "input")

def run_node(jobspec, jid, k, node, impl, fn_input, man, rows, d, out=print, w_est=1):
    """One graph node on one cluster node: lease -> pre-dispatch golden -> run -> verify -> record.
    Returns {"status": DONE|HELD|WITHDRAWN|FAILED, "out": <value for downstream refs>, ...}; never raises on job failure."""
    T = {}; _t = [time.time()]
    def tick(name): T[name] = round((time.time() - _t[0]) * 1000, 1); _t[0] = time.time()
    lid = "%s.%s" % (jid, k); spec = man["assignments"][node]["role"]; r = verdict._roles(ROOT)(spec)
    im = next(i for i in assure.catalog(spec)["functions"][jobspec["graph"]["nodes"][k]["fn"]] if i["impl"] == impl)
    prov = {"job": jid, "gnode": k, "node": node, "impl": impl, "role": spec, "assurance": d["chosen"]["assurance"][k],
            "kernel_last_write": None, "placed_at": time.time()}
    try: prov["kernel_last_write"] = json.load(open("%s/%s.json" % (verdict.EV, node)))["fpga"]["loaded"]["name"]
    except Exception: pass
    cap = int(im.get("lanes", 1)); w = min(cap, len(fn_input) if isinstance(fn_input, list) else 1); prov["lanes"] = [w, cap]
    t_end = time.time() + min(30, float(jobspec["deadline_s"]))
    # HAPI-LG: the known-answer golden is read-only, so it runs WHILE the lease round trip is in flight; the stage
    # proceeds only if both succeed. Same two checks, one round trip of latency instead of two.
    gbox = {}; pol = policy(); CHALLENGE = pol in ("hapi", "lease-only"); CHECK = pol in ("hapi", "check-only", "check-memory")
    def _g():
        if not CHALLENGE: gbox["v"] = (True, "skipped: policy %s" % pol, None); return
        st = gbox["stats"] = {}              # HAPI-POOL: where the challenge's time went (twin_ms, wall_ms, pool=[hit, miss])
        try: gbox["v"] = fresh_challenge(man, node, im, w, r, stats=st)
        except Exception as e: gbox["v"] = (False, "golden transport: %r" % (e,), None)
    gth = threading.Thread(target=_g, daemon=True); gth.start(); t_g = time.time()
    while True:   # a sibling graph node may hold this board for a moment: wait, don't fail
        L = lease(man, node, lid, w=w, cap=cap)
        if L.get("ok") or L.get("error") or time.time() > t_end: break
        time.sleep(0.3)
    tick("lease")
    if not L.get("ok"):
        _occupy(node, -w_est); out("HELD %s: %s lease refused (%s)" % (lid, node, L))
        if L.get("error"): suspect(node, "lease error: %s" % str(L.get("error"))[:80])
        return {"status": "HELD", "why": ("lease error: " + str(L.get("error"))[:120]) if L.get("error") else "busy", "node": node, "stages": T}
    _occupy(node, w - w_est)   # reservation made at placement, corrected to the real width
    try:
        gth.join()
        if time.time() - t_g > 2.0: _g()   # the lease waited on a busy board: the golden must describe the board at use
        gok, gnote, gms = gbox["v"]; prov["pre_dispatch_golden"] = dict({"ok": gok, "ms": gms}, **(gbox.get("stats") or {})) if CHALLENGE else {"ok": None, "skipped": pol}; tick("golden")
        if not gok:
            out("WITHDRAWN %s: pre-dispatch golden failed on %s (%s)" % (lid, node, gnote))
            ledger.append("golden", node=node, role=spec, ok=False, ms=gms); suspect(node, "golden: %s" % str(gnote)[:80])
            return {"status": "WITHDRAWN", "node": node, "why": str(gnote)[:200], "stages": T}
        if CHALLENGE: ledger.append("golden", node=node, role=spec, ok=True, ms=gms)
        resp, ms = run_fn(man, node, im, fn_input, timeout=stage_timeout(node, impl, jobspec["deadline_s"])); prov["run_ms"] = ms; tick("run")
        if resp.get("ok") is False:
            out("FAILED %s: %s" % (lid, resp)); ledger.append("job", job=jid, gnode=k, node=node, impl=impl, ms=ms, verified=False); suspect(node, "run failed")
            return {"status": "FAILED", "node": node, "impl": impl, "ms": ms, "why": str(resp)[:200], "stages": T}
        result = {kk: v for kk, v in resp.items() if kk not in ("ok", "t_worker_ms", "t_ms")}   # timing is not part of the answer
        rsha = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
        cc = jobspec["correctness"]; verified = None; vnode = None; vms = None; degraded_verify = False
        if not CHECK: prov["verify_skipped"] = pol            # HAPI-POLICY: the answer is accepted as returned; the offline oracle grades it
        elif cc == "cross-verify":
            others = [n for n in man["assignments"] if n != node and man["assignments"][n].get("role") == spec and rows.get(n, {}).get("ready")]
            if pol != "check-only":   # HAPI-CHECKSILENT: a checker refuted since this window was placed is not drafted again (check-only has no memory)
                with _slock: others = [n for n in others if n not in SUSPECT]
            if not others and im.get("verify_by") == "verify":
                # HAPI-SELFVERIFY: a signature with no second AUP READY is verified on the signer itself (root from its own
                # root_leaf). It catches a broken chain or tree; it cannot catch a lying board, so the window is delivered
                # flagged degraded, never silently. (A software signature reference replaces this once atend's construction
                # is ported: golden_h2 'no software reference yet'.)
                verified, vms = verify_cross(man, jobspec, node, fn_input, result, node); vnode = node + "(self)"
                prov["verified_by_self"] = True; degraded_verify = True
            elif not others:
                # HAPI-TWIN: no second READY board of this role (a 2-board role with one board refuted). Check the answer
                # against the master's software twin of the same function instead of giving the window up.
                _tt = time.time(); tv = twin_verify(im, fn_input, result)
                if tv is None:
                    out("HELD %s: no verifier" % lid); return {"status": "HELD", "why": "no verifier", "node": node, "stages": T}
                verified, vnode, vms = tv, "master-twin", round((time.time() - _tt) * 1000, 1)
                prov["verified_by_twin"] = True
            if vnode == "master-twin" or (vnode or "").endswith("(self)"): pass
            elif im.get("verify_by") == "recompute":
                def build(n):
                    try: return (json.load(open("%s/%s.json" % (verdict.EV, n))).get("fpga", {}).get("loaded") or {}).get("hapi", {}).get("sha256")
                    except Exception: return None
                mine = build(node); import random as _r
                vw = len(fn_input) if isinstance(fn_input, list) else 1   # a check is as wide as the job: lanes, not "1"
                def _vk(n):   # HAPI-VSPREAD: least loaded (lanes incl. other checks) first; a KNOWN different build breaks ties; random among equals
                    b = build(n); ratio = (VERIFYING.get(n, 0) + INFLIGHT.get(n, 0)) / float(_cap(man, n, jobspec["graph"]["nodes"][k]["fn"], impl))
                    return (int(ratio * 4), not (b is not None and mine is not None and b != mine), ratio, _r.random())
                others.sort(key=_vk)
                vnode = others[0]; _vbusy(vnode, vw); _ve = None
                try: r2, vms = run_fn(man, vnode, im, fn_input, timeout=stage_timeout(vnode, impl, jobspec["deadline_s"]))
                except (OSError, RuntimeError) as e: _ve = e      # transport: the CHECKER's fault, handled below
                finally: _vbusy(vnode, -vw)
                if _ve is not None:
                    # HAPI-CHECKSILENT (Oct 6; 26 Sep refresh sweep: 7 of HAPI's 15 misses). A checker that never answered
                    # raised out of the stage, the STAGE board was blamed ("stage raised: TimeoutError", ambiguous), the
                    # stage's correct work was thrown away and redone elsewhere, and the stopped checker, never named,
                    # was drafted again by the next stage. Now the checker is named to the same rules as a stage board
                    # (a timeout -> HAPI-SILENT asks its OS; a refused connection -> definitive), the stage's answer is
                    # kept, and the master's software twin decides it, exactly as when no peer is READY (HAPI-TWIN).
                    suspect(vnode, "check raised: %r" % (_ve,)); prov["checker_failed"] = {"node": vnode, "why": repr(_ve)[:120]}
                    tv = twin_verify(im, fn_input, result)
                    if tv is None: raise _ve                        # no twin for this function: as before
                    verified, vnode, vms = tv, "master-twin", None; prov["verified_by_twin"] = True
                else:
                    res2 = {kk: v for kk, v in r2.items() if kk not in ("ok", "t_worker_ms", "t_ms")}
                    rk = im.get("result_key"); verified = (res2.get(rk) == result.get(rk)) if rk else (res2 == result); prov["verifier_build_differs"] = build(vnode) != mine
                    if verified is False:
                        # HAPI-ARBITER: two boards disagree and either may be the liar (Sep 21 smoke4: a corrupted verifier
                        # made honest boards look wrong, got them refuted, and was never suspected itself). The master's
                        # software twin decides: whoever disagrees with it is refuted; a correct stage result is kept.
                        tv = twin_verify(im, fn_input, result)
                        if tv is True:
                            suspect(vnode, "cross-check answer disagreed with the software twin"); verified = True
                            prov["arbiter"] = {"twin": "stage correct", "liar": vnode}
                        elif tv is False:
                            prov["arbiter"] = {"twin": "stage wrong", "liar": node}
            elif im.get("verify_by") == "verify":
                vnode = others[0]
                try: verified, vms = verify_cross(man, jobspec, node, fn_input, result, vnode)
                except (OSError, RuntimeError) as e:
                    # HAPI-CHECKSILENT for signatures: the verifying AUP failed, not the signer -> name it, then verify
                    # on the signer itself, delivered flagged degraded (HAPI-SELFVERIFY), never silently.
                    suspect(vnode, "check raised: %r" % (e,)); prov["checker_failed"] = {"node": vnode, "why": repr(e)[:120]}
                    verified, vms = verify_cross(man, jobspec, node, fn_input, result, node); vnode = node + "(self)"
                    prov["verified_by_self"] = True; degraded_verify = True
            else: verified = None   # software-reference / self: no second party yet
        elif cc == "software-reference": verified = None
        else: verified = True
        tick("verify")
        try:
            fi = json.dumps(fn_input, sort_keys=True)
            if len(fi) <= 65536: prov["input"] = fn_input
        except Exception: pass
        prov.update(result_sha256=rsha, verified=verified, verifier=vnode, verify_ms=vms, finished_at=time.time(), stages=T,
                    unit=im.get("unit"), degraded=(im.get("unit") == "soc") or degraded_verify)   # a stage that ran on a CPU, or was only self-verified, says so
        ledger.append("job", job=jid, gnode=k, node=node, impl=impl, ms=ms, verified=bool(verified), result_sha=rsha, verifier=vnode)
        if verified is False: ledger.append("golden", node=node, role=spec, ok=False, ms=ms); suspect(node, "cross-check mismatch vs %s" % vnode)
        out("DONE %s  %s/%s  run=%.1f ms  verified=%s%s  result=%s..." % (lid, node, impl, ms, verified, (" by %s in %.1f ms" % (vnode, vms or 0.0)) if vnode else "", rsha[:16]))
        value = result.get(im["result_key"]) if im.get("result_key") else result
        return {"status": "DONE", "node": node, "impl": impl, "ms": ms, "verified": verified, "verifier": vnode, "verify_ms": vms,
                "result_sha": rsha, "assurance": prov["assurance"], "stages": T, "out": value, "result": result, "prov": prov}
    finally:
        # HAPI-ASYNCREL: the answer does not wait for the release round trip. The slot file still expires on the
        # board (600 s) if the release is lost; the master frees its own lane count now.
        _occupy(node, -w); T["release"] = 0.0
        threading.Thread(target=lambda: lease(man, node, lid, acquire=False), daemon=True).start()

def run_graph(jobspec, jid, man, rows, out=print, max_workers=8):
    """Place the whole graph, then run it: every node whose inputs exist is dispatched at once (bounded by the
    per-board leases); outputs flow along the edges. Returns the job-level record; per-node records under "nodes"."""
    T = {"probe": fresh.last_ms}; t0 = time.time()
    pol = policy(); _scr = (lambda rr: _blind(man, rr)) if pol == "check-only" else screened   # HAPI-POLICY
    rows = _scr(rows)
    d = placer.place(jobspec, man, rows)
    if not d["chosen"] and any(("(H)" in x or "(D)" in x) for c in d["cuts"] for x in (c["rejected"] or [])):
        # transient golden failure: look once more at the evidence on disk (the stream refreshes it in the background).
        # Never a synchronous full probe here -- that cost 12-24 s of this window's deadline.
        time.sleep(1); rows = _scr(rows); d = placer.place(jobspec, man, rows)   # refutations recorded meanwhile; no live re-probe
    T["plan"] = round((time.time() - t0) * 1000, 1)
    _pre = False
    if d["chosen"]:   # occupancy: a board already carrying lanes yields to the next admissible cut when scores are close
        def eff(c):
            e = c["score"]
            for k, v in c["cut"].items(): b, im_ = v.split("/"); e *= max(0.0, 1.0 - _load(man, jobspec, k, b, im_))
            return e
        def _w(k):
            try: v = resolve(jobspec["graph"]["nodes"][k].get("in"), jobspec.get("input", {}), {}); return len(v) if isinstance(v, list) else 1
            except Exception: return 1
        def _need(c):   # HAPI-ADMIT: lanes this cut takes per board, only where the role declares a lane count
            need = {}
            for k, v in c["cut"].items():
                b, im_ = v.split("/"); fn = jobspec["graph"]["nodes"][k]["fn"]
                if _declared(man, b, fn, im_):
                    _c = _cap(man, b, fn, im_); need[b] = (need.get(b, (0, _c))[0] + min(_w(k), _c), _c)   # a request wider than the board is one full board
            return need
        ok = [c for c in d["cuts"] if not c["rejected"]]; ok.sort(key=lambda c: (-eff(c), -c["score"]))
        t_adm = time.time(); lim = min(30.0, 0.5 * float(jobspec.get("deadline_s", 30))); pick = None
        while pick is None:
            with _admlock:   # check and reserve together: two windows cannot both take the last free lanes
                for c in ok:
                    nd = _need(c)
                    with _ilock: fit = all(INFLIGHT.get(b, 0) + n <= 2 * cap for b, (n, cap) in nd.items())   # the node serializes: one request running, at most one queued
                    if fit:
                        pick = c
                        for k, v in c["cut"].items(): _occupy(v.split("/")[0], _w(k))
                        _pre = True; break
            if pick is None:
                if time.time() - t_adm > lim: break
                time.sleep(0.25); ok.sort(key=lambda c: (-eff(c), -c["score"]))
        T["admit"] = round((time.time() - t_adm) * 1000, 1)
        if pick is None: d["chosen"] = None; d["held"] = "admission: lanes full on every admissible cut for %.0f s (never overbooked)" % lim
        else: d["chosen"] = pick; d["chosen"]["eff"] = round(eff(pick), 4)
    T["place"] = round((time.time() - t0) * 1000, 1)
    if not d["chosen"]:
        out("HELD %s: %s" % (jid, d["held"]))
        for c in d["cuts"][:4]: out("    %s -- %s" % (c["cut"], "; ".join(c["rejected"] or [])))
        ledger.append("job", job=jid, held=d["held"], verified=False)
        return {"status": "HELD", "why": d["held"], "stages": T}
    G = jobspec["graph"]; names = list(G["nodes"]); cut = d["chosen"]["cut"]
    preds = {k: set(deps(G["nodes"][k].get("in"))) for k in names}
    for a, b in (G.get("edges") or []): preds[b].add(a)
    def w_est(k):
        try: v = resolve(G["nodes"][k].get("in"), jobspec.get("input", {}), {}); return len(v) if isinstance(v, list) else 1
        except Exception: return 1
    W = {k: w_est(k) for k in names}
    if not _pre:
        for k in names: _occupy(cut[k].split("/")[0], W[k])   # reserve lanes now, before any lease: concurrent placements see each other
    outs = {}; per = {}; pending = set(names); running = {}; status = "DONE"; why = None; banned = set(); retried = {}; attempts = {}
    RETRIES = int(os.environ.get("HAPI_STAGE_RETRIES", 2))
    def _replace(k, bad):
        """Node k came back WITHDRAWN/HELD on board `bad`: take the best admissible cut avoiding banned boards for k and
        everything still pending, move the reservations, and let the scheduler dispatch k again."""
        banned.add(bad); todo = [k] + sorted(pending)
        with _slock: avoid = banned | set(SUSPECT)
        def _move(c):
            for x in todo:
                if x != k: _occupy(cut[x].split("/")[0], -W[x])      # k's own reservation was already given back by run_node
                cut[x] = c["cut"][x]; _occupy(cut[x].split("/")[0], W[x]); d["chosen"]["assurance"][x] = c["assurance"][x]
            return True
        for c in ok:
            if all(c["cut"][x].split("/")[0] not in avoid for x in todo): return _move(c)
        # HAPI-REPLAN: no precomputed cut avoids the refuted boards (the fan-out keeps at most 8) -> place again on the
        # current evidence with those boards marked not READY. Only the stages still to run are moved.
        try:
            # the rows this window was placed with, re-screened: NOT evidence() -- verdict.compute() runs a live golden on
            # every node and an ssh eligibility check on every master, seconds (up to 30 s with a dead board) per call
            r2 = _scr(rows)
            for b in banned:
                if b in r2: r2[b] = dict(r2[b], H=False, ready=False)
            d2 = placer.place(jobspec, man, r2)
            if d2["chosen"] and all(d2["chosen"]["cut"][x].split("/")[0] not in avoid for x in todo): return _move(d2["chosen"])
            # HAPI-MOVE1: no whole cut fits -> move only stage k, to its best READY candidate outside the refuted set;
            # the other pending stages keep their boards.
            fn = G["nodes"][k]["fn"]
            cands = [c for c in placer.candidates(man, r2, fn, placer.jobmod.functions_available(man)) if not c[5] and c[0] not in avoid and c[3] > 0]
            if cands:
                n_, spec_, im_, s_, f_, _w = max(cands, key=lambda c: c[3])
                cut[k] = "%s/%s" % (n_, im_["impl"]); _occupy(n_, W[k]); d["chosen"]["assurance"][k] = s_
                return True
            why_ = "no READY candidate for %s outside %s (placer: %s)" % (fn, sorted(avoid), d2.get("held"))
        except Exception as e:
            why_ = "re-place raised %r" % (e,)
        out("REPLACE-FAILED %s.%s: %s" % (jid, k, why_))
        return False
    deadline = time.time() + float(jobspec["deadline_s"])
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        while pending or running:
            for k in [k for k in pending if preds[k] <= set(outs)]:
                pending.discard(k); node, impl = cut[k].split("/")
                try: fn_input = resolve(G["nodes"][k].get("in"), jobspec.get("input", {}), outs)
                except Exception as e:
                    status, why = "FAILED", "input of %s: %s" % (k, e); per[k] = {"status": "FAILED", "why": why}; pending.clear(); break
                running[ex.submit(run_node, jobspec, jid, k, node, impl, fn_input, man, rows, d, out, W[k])] = k
            if status != "DONE": break
            if not running:
                status, why = "HELD", "unresolvable graph (cycle or missing producer) at %s" % sorted(pending); pending.clear(); break
            done, _ = wait(list(running), timeout=max(0.0, deadline - time.time()), return_when=FIRST_COMPLETED)
            if not done: status, why = "FAILED", "deadline %.0fs exceeded with %s running" % (jobspec["deadline_s"], sorted(running.values())); pending.clear(); break
            for f in done:
                k = running.pop(f)
                try: res = f.result()
                except Exception as e:   # the stage raised (e.g. its board's connection closed): that board withdrew -> re-place once
                    bd = cut[k].split("/")[0]; _occupy(bd, -W.get(k, 0))
                    if isinstance(e, (OSError, RuntimeError, socket.timeout)): suspect(bd, "stage raised: %r" % (e,))   # transport: the board's fault
                    else: sys.stderr.write("dispatcher bug, board not refuted: %s %r\n" % (bd, e)); sys.stderr.flush()   # KeyError/TypeError: ours
                    res = {"status": "WITHDRAWN", "node": bd, "why": "executor exception: %r" % e}
                per[k] = res; attempts.setdefault(k, []).append({kk: v for kk, v in res.items() if kk in ("status", "node", "impl", "why", "verified")})
                if res["status"] == "DONE" and res.get("verified") is False and retried.get(k, 0) < RETRIES and _replace(k, res.get("node")):
                    retried[k] = retried.get(k, 0) + 1; pending.add(k); out("REPLACED %s.%s: result from %s failed verification by %s -> %s" % (jid, k, res.get("node"), res.get("verifier"), cut[k]))
                elif res["status"] == "DONE": outs[k] = res["out"]
                elif res["status"] in ("WITHDRAWN", "HELD") and retried.get(k, 0) < RETRIES and _replace(k, res.get("node")):
                    retried[k] = retried.get(k, 0) + 1; pending.add(k); out("REPLACED %s.%s: %s on %s -> %s" % (jid, k, res["status"], res.get("node"), cut[k]))
                elif status == "DONE": status, why = res["status"], "%s: %s" % (k, res.get("why", "")); pending.clear()
        for f in running: f.cancel()   # cannot stop a dispatched node; its own lease/finally still release it
    for k in names:
        if k not in per: _occupy(cut[k].split("/")[0], -W[k])   # never dispatched: give the reservation back
    vs = [per[k].get("verified") for k in names if k in per and per[k]["status"] == "DONE"]
    verified = False if any(v is False for v in vs) else (True if vs and all(v is True for v in vs) else None)
    if status != "DONE": verified = False if verified is None and status == "FAILED" else verified
    T["wall"] = round((time.time() - t0) * 1000, 1)
    rec = {"status": status, "why": why, "verified": verified, "stages": T, "score": d["chosen"]["score"], "cut": cut,
           "nodes": {k: {kk: v for kk, v in per[k].items() if kk not in ("out", "result", "prov")} for k in per},
           "replaced": {k: a for k, a in attempts.items() if len(a) > 1},
           "graph": {"nodes": {k: G["nodes"][k].get("fn") for k in names}, "edges": [list(e) for e in (G.get("edges") or [])]}}
    ledger.append("graph", job=jid, status=status, verified=verified, nodes=len(names), done=len(outs))
    if status == "DONE":
        os.makedirs(cfg.STATE + "/results", exist_ok=True)
        json.dump({"provenance": {"job": jid, "cut": cut, "score": d["chosen"]["score"], "verified": verified, "stages": T,
                                  "nodes": {k: per[k]["prov"] for k in names}},
                   "result": {k: per[k]["result"] for k in names}}, open(cfg.STATE + "/results/%s.json" % jid, "w"), indent=1)
        out("DONE %s  graph=%s  verified=%s  wall=%.0f ms  -> /var/lib/hapi/results/%s.json" % (jid, "->".join(names), verified, T["wall"], jid))
    else: out("%s %s: %s" % (status, jid, why))
    return rec
run_one = run_graph

def main(argv):
    if len(argv) != 1: print("usage: hapi submit spec.json"); return 2
    jobspec = json.load(open(argv[0])); jid = str(uuid.uuid4())[:8]
    man, rows = fresh()
    res = run_graph(jobspec, jid, man, rows)
    return 0 if res["status"] == "DONE" and res.get("verified") is not False else 1

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
