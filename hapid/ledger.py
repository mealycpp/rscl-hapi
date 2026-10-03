#!/usr/bin/env python3
"""L10 Ledger: append-only JSON lines, atomic, master-clock timestamps.
Kinds: golden {node, role, ok, ms}, job {node, impl, ms, verified, result_sha}, repair {node}.
Profiles come ONLY from verified records (goldens that passed, jobs that verified)."""
import sys as _sys, os as _os; _sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".")); import cfg
import json, os, statistics, time
DIR = cfg.STATE + "/ledger"

def _path(ts=None):
    return os.path.join(DIR, time.strftime("%Y-%m-%d", time.gmtime(ts or time.time())) + ".jsonl")

def append(kind, **rec):
    os.makedirs(DIR, exist_ok=True)
    rec = dict(rec, kind=kind, ts=time.time()); p = _path(rec["ts"])
    with open(p, "a") as f: f.write(json.dumps(rec, sort_keys=True) + "\n"); f.flush(); os.fsync(f.fileno())
    return rec

import re as _re
_DAYFILE = _re.compile(r"^\d{4}-\d{2}-\d{2}\.jsonl$")
def _dayfiles(days):
    """the last `days` ledger day-files, oldest first. Only YYYY-MM-DD.jsonl counts: anything else in the directory
    (a temp file, an editor swap file, a state file rewritten in place) must never look like the ledger changing."""
    try: return sorted(fn for fn in os.listdir(DIR) if _DAYFILE.match(fn))[-days:]
    except OSError: return []

def _read_from(path, off):
    """complete lines from byte offset `off`; returns (records, new_offset). A half-written last line is left for the
    next read instead of being dropped (the old reader lost it: stat size included the partial line)."""
    out = []
    with open(path, "rb") as f:
        f.seek(off); data = f.read()
    cut = data.rfind(b"\n") + 1
    for line in data[:cut].splitlines():
        try: out.append(json.loads(line))
        except Exception: pass
    return out, off + cut

def _records_read(days=7, tail=None):
    """records of the last `days` day-files; with `tail`, only the last `tail` bytes of them (newest last)."""
    out, offs = [], {}
    if not os.path.isdir(DIR): return out
    files = _dayfiles(days); budget = tail
    starts = {}
    for fn in reversed(files):
        sz = os.path.getsize(os.path.join(DIR, fn))
        if budget is None: starts[fn] = 0
        elif budget <= 0: starts[fn] = sz
        else: starts[fn] = max(0, sz - budget); budget -= sz
    for fn in files:
        p = os.path.join(DIR, fn); st = starts[fn]
        if st > 0:   # started mid-file: skip to the next line boundary
            with open(p, "rb") as f:
                f.seek(st - 1)
                if f.read(1) != b"\n": st += len(f.readline())
        recs, offs[fn] = _read_from(p, st); out.extend(recs)
    _records_read.offs = offs
    return out
_records_read.offs = {}

import threading as _th
_rc = {}; _rl = _th.Lock()
TAIL = int(os.environ.get("HAPI_LEDGER_TAIL_BYTES", 8 << 20))   # history/profile read at most the newest 8 MB cold
def _snapshot(days=7, tail=None):
    """One parsed copy of the ledger per (days, tail), advanced by reading only the bytes appended since the last
    call (HAPI-LEDGERINC). A full re-parse happens only cold or if a day-file really shrank. Thread-safe."""
    key = (days, tail)
    with _rl:
        e = _rc.get(key)
        def _fresh(why):
            t0 = time.time(); v = _records_read(days, tail); bn = {}
            for r in v: bn.setdefault(r.get("node"), []).append(r)
            dt = time.time() - t0
            if dt > 1.0:   # a full parse on the placement path is the thing to see, not guess
                import sys as _s; _s.stderr.write("ledger: full parse of %d records in %.1f s (%s)\n" % (len(v), dt, why)); _s.stderr.flush()
            return {"val": v, "by_node": bn, "hist": {}, "prof": {}, "off": dict(_records_read.offs)}
        if e is None:
            e = _rc[key] = _fresh("cold"); return e
        for fn in _dayfiles(days):
            p = os.path.join(DIR, fn)
            try: sz = os.path.getsize(p)
            except OSError: continue
            off = e["off"].get(fn, 0)
            if sz < off:
                e = _rc[key] = _fresh("day-file %s shrank %d -> %d" % (fn, off, sz)); return e
            if sz == off: continue
            recs, e["off"][fn] = _read_from(p, off)
            for r in recs:
                e["val"].append(r); n = r.get("node"); e["by_node"].setdefault(n, []).append(r)
                # fold the new record into the cached state instead of dropping it (dropping re-sorted each node's
                # whole history on every placement: ~20 s/window on Sep 21, growing with the ledger)
                if n in e["hist"]: e["hist"][n] = _step(e["hist"][n], r)
                for k, dq in e["prof"].items():
                    if k[0] == n and _counts(r, k[1]): dq.append(r["ms"])
        return e
def records(days=7): return _snapshot(days)["val"]
def by_node(node, days=7):
    """The node's own records, from the snapshot index -- no full-history scan per caller."""
    return _snapshot(days).get("by_node", {}).get(node, [])

def _history(node, recs=None):
    """{"streak": k, "last_repair_ts": t|None} for assure()."""
    recs = sorted(recs if recs is not None else records(), key=lambda r: r.get("ts", 0))
    k = 0; last_repair = None
    for r in recs:
        if r.get("node") != node: continue
        if r["kind"] == "repair": last_repair = r["ts"]; k = 0
        elif r["kind"] == "golden": k = k + 1 if r.get("ok") else 0
        elif r["kind"] == "job": k = k + 1 if r.get("verified") else 0
    return {"streak": k, "last_repair_ts": last_repair}

def _profile(node, impl, recs=None):
    """(median_ms, n) from verified records of (node, impl); impl 'golden' = the role's golden."""
    recs = recs if recs is not None else records()
    xs = [r["ms"] for r in recs if r.get("node") == node and r.get("ms") is not None and
          ((r["kind"] == "golden" and impl == "golden" and r.get("ok")) or
           (r["kind"] == "job" and r.get("impl") == impl and r.get("verified")))]
    return (statistics.median(xs), len(xs)) if xs else (None, 0)

def _step(h, r):
    """one record folded into {"streak", "last_repair_ts"} -- the loop body of _history, applied incrementally."""
    k, lr = h.get("streak", 0), h.get("last_repair_ts")
    if r.get("kind") == "repair": lr = r.get("ts"); k = 0
    elif r.get("kind") == "golden": k = k + 1 if r.get("ok") else 0
    elif r.get("kind") == "job": k = k + 1 if r.get("verified") else 0
    return {"streak": k, "last_repair_ts": lr}

def _counts(r, impl):
    return r.get("ms") is not None and ((r.get("kind") == "golden" and impl == "golden" and r.get("ok")) or
                                        (r.get("kind") == "job" and r.get("impl") == impl and r.get("verified")))

# Assurance history horizon and profile window. The streak saturates at 8 and a repair matters for 600 s, so two days
# of records carry all the information history() uses; a profile is the median of the most recent PROF_N verified runs.
HDAYS = int(os.environ.get("HAPI_LEDGER_HIST_DAYS", 2)); PROF_N = int(os.environ.get("HAPI_PROFILE_N", 200))

def history(node, recs=None):
    if recs is not None: return _history(node, recs)
    e = _snapshot(HDAYS, TAIL)
    with _rl:
        if node not in e["hist"]: e["hist"][node] = _history(node, e.get("by_node", {}).get(node, []))
        return e["hist"][node]

def profile(node, impl, recs=None):
    if recs is not None: return _profile(node, impl, recs)
    import collections
    e = _snapshot(HDAYS, TAIL); key = (node, impl)
    with _rl:
        dq = e["prof"].get(key)
        if dq is None:
            dq = e["prof"][key] = collections.deque((r["ms"] for r in sorted(e.get("by_node", {}).get(node, []), key=lambda r: r.get("ts", 0))
                                                     if _counts(r, impl)), maxlen=PROF_N)
        return (statistics.median(dq), len(dq)) if dq else (None, 0)

def seed_from_journal(journal_text, me):
    """One-time: turn the observe journal's verdict rows into golden records."""
    import re
    n = 0
    for line in journal_text.splitlines():
        m = re.match(r"(\S+\s+\d+\s+[\d:]+)\s+\S+\s+python3\[\d+\]:\s+(\S+)\s+(\S+@\S+)\s+((?:\s*(?:OK|!!|\?|-)){7})\s+(READY|NO|UNDET)", line)
        if not m: continue
        node, role, verdict = m.group(2), m.group(3), m.group(5)
        ok = verdict == "READY"
        ts = time.mktime(time.strptime("2026 " + m.group(1), "%Y %b %d %H:%M:%S"))
        rec = {"kind": "golden", "node": node, "role": role, "ok": ok, "ms": None, "ts": ts, "seeded_by": me}
        with open(_path(ts), "a") as f: f.write(json.dumps(rec, sort_keys=True) + "\n"); n += 1
    return n
