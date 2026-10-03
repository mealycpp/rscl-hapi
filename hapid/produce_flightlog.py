#!/usr/bin/env python3
"""HAPI-FLIGHTLOG: replay an ArduPilot DataFlash log (.bin / .BIN) as flight-log attestation windows through HAPI's door.
  hapi flightlog LOG.bin [--template jobs/examples/window8_tree.json] [--records K] [--speed S] [--n N] [--dry]
                         [--deadline D | --lag W] [--types ATT,GPS,POS,...]   (attest only these message types; default: every timestamped record)
  --lag W: the attestation lag budget in windows -- deadline = W x window fill time (default 1 = the next window). An operator
  accepting W windows of lag states W; the paper reports the (speed, W) pair at which the cluster keeps up.
Each log record (the raw DataFlash bytes, header included) is split into 32-byte chunks; each chunk is one lane job
[chunk_hex, "fl:<MSG>"]; a window = K consecutive records, its chunks spread round-robin over the template's leaf
inputs (d1..d8, <= 20 jobs each on khnum); the tree root over the leaves is signed by the master (template stages t, s).
The window's deadline is the time the NEXT window takes to fill (K x mean record period / speed): if a window is not
attested by then there is a gap in the chained record. --dry only validates: records, chunks, windows, window period,
leaf jobs per window, deadline. Pushes at the log's own cadence (wall time = log time / speed). HTTP only."""
import sys as _sys, os as _os; _sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".")); import cfg
import json, os, struct, sys, time, uuid, urllib.request
HEAD = b"\xA3\x95"
SZ = {"a": 64, "b": 1, "B": 1, "h": 2, "H": 2, "i": 4, "I": 4, "f": 4, "d": 8, "n": 4, "N": 16, "Z": 64, "c": 2, "C": 2, "e": 4, "E": 4, "L": 4, "M": 1, "q": 8, "Q": 8}

def records(path):
    """yield (t_us or None, msg_name, raw_bytes) for every complete record; unknown types are skipped byte-wise."""
    data = open(path, "rb").read(); i = 0; fmts = {128: ("FMT", "BBnNZ", 89, None)}
    while i + 3 <= len(data):
        if data[i:i + 2] != HEAD: i += 1; continue
        t = data[i + 2]
        if t == 128:
            if i + 89 > len(data): break
            tid, ln = struct.unpack_from("<BB", data, i + 3); name = data[i + 5:i + 9].rstrip(b"\0").decode("ascii", "replace"); fm = data[i + 9:i + 25].rstrip(b"\0").decode("ascii", "replace")
            cols = data[i + 25:i + 89].rstrip(b"\0").decode("ascii", "replace").split(",")
            # time stamp: TimeUS (Q, us) on current firmware; TimeMS (I, ms) on older logs; otherwise none
            tk = ("Q", 1) if (fm[:1] == "Q" and cols[:1] == ["TimeUS"]) else ("I", 1000) if (fm[:1] == "I" and cols[:1] == ["TimeMS"]) else None
            fmts[tid] = (name, fm, ln, tk); yield None, "FMT", data[i:i + 89]; i += 89; continue
        if t not in fmts: i += 1; continue
        name, fm, ln, tk = fmts[t]
        if i + ln > len(data): break
        raw = data[i:i + ln]; tus = None
        if tk and ln >= 3 + SZ[tk[0]]: tus = struct.unpack_from("<" + tk[0], raw, 3)[0] * tk[1]
        yield tus, name, raw; i += ln

def chunks(raw):
    pad = (-len(raw)) % 32; b = raw + b"\0" * pad
    return [b[k:k + 32].hex() for k in range(0, len(b), 32)]

def main(argv):
    if not argv: print(__doc__); return 2
    log = argv[0]; a = argv[1:]
    def opt(k, d=None): return a[a.index(k) + 1] if k in a else d
    tpl_p = opt("--template", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "jobs", "examples", "window8_tree.json"))
    K = int(opt("--records", 20)); speed = float(opt("--speed", 1.0)); nmax = int(opt("--n", 0) or 0); dry = "--dry" in a; dl_override = opt("--deadline")
    types = set(x.strip().upper() for x in (opt("--types", "") or "").split(",") if x.strip())   # HAPI-FLTYPES: the attested record = these message types
    tpl = json.load(open(tpl_p)); leaves = sorted(k for k in tpl["input"] if k.startswith("d")); LANES = 20
    allrec = [(t, n, r) for t, n, r in records(log) if t is not None]
    recs = [x for x in allrec if not types or x[1].upper() in types]
    if types and not recs:
        import collections; seen = collections.Counter(n for _, n, _ in allrec)
        print("no records of types %s; the log holds: %s" % (sorted(types), ", ".join("%s(%d)" % kv for kv in seen.most_common(25)))); return 1
    if len(recs) < K: print("only %d timestamped records in %s" % (len(recs), log)); return 1
    span = (recs[-1][0] - recs[0][0]) / 1e6; period = span / max(1, len(recs) - 1)
    lag = float(opt("--lag", 1.0)); win_period = K * period / speed
    deadline = float(dl_override) if dl_override else max(2.0, round(lag * win_period, 2))
    wins = []
    for w in range(0, len(recs) - K + 1, K):
        grp = recs[w:w + K]; jobs = []
        for t, n, r in grp: jobs += [[c, "fl:%s" % n] for c in chunks(r)]
        if len(jobs) > LANES * len(leaves): print("window %d: %d chunks > %d lanes x %d leaves; lower --records" % (len(wins), len(jobs), LANES, len(leaves))); return 1
        per = {k: [] for k in leaves}
        for i, j in enumerate(jobs): per[leaves[i % len(leaves)]].append(j)
        wins.append({"t_us": grp[0][0], "t_last_us": grp[-1][0], "jobs": per, "n_rec": len(grp), "n_chunks": len(jobs)})
        if nmax and len(wins) >= nmax: break
    fills = [(wins[i + 1]["t_us"] - wins[i]["t_us"]) / 1e6 / speed for i in range(len(wins) - 1)]
    print("FLIGHTLOG %s: %d records%s over %.1f s (%.1f rec/s), K=%d -> %d windows, chunks/window mean %.1f, leaf jobs/window mean %.1f (cap %d), window period %.2f s (speed x%.1f), lag %.0f window(s), deadline %.2f s"
          % (os.path.basename(log), len(recs), (" of %d, types %s" % (len(allrec), ",".join(sorted(types)))) if types else "", span, 1 / period if period else 0, K, len(wins), sum(w["n_chunks"] for w in wins) / len(wins), sum(w["n_chunks"] for w in wins) / len(wins) / len(leaves), LANES,
             (sum(fills) / len(fills)) if fills else win_period, speed, lag, deadline), flush=True)
    if dry:
        for w in wins[:3]: print("  window t=%.3f s  records=%d chunks=%d  leaves=%s" % ((w["t_us"] - recs[0][0]) / 1e6, w["n_rec"], w["n_chunks"], {k: len(v) for k, v in w["jobs"].items()}))
        return 0
    base = "http://%s:%d/jobs" % (cfg.DOOR_HOST, cfg.DOOR_PORT); run = str(uuid.uuid4())[:8]; ids = []; t_push = {}; t0_wall = time.time(); t0_log = wins[0]["t_us"]; wmap = []
    for i, w in enumerate(wins):
        spec = json.loads(json.dumps(tpl)); spec["deadline_s"] = deadline
        for k in leaves: spec["input"][k] = w["jobs"][k] or [[("00" * 31) + "%02x" % (i & 255), "fl:pad"]]   # a leaf never empty
        spec.setdefault("meta", {}).update(flightlog=os.path.basename(log), window=i, t_us=w["t_us"], records=w["n_rec"], chunks=w["n_chunks"], run=run, types=sorted(types))
        due = t0_wall + (w["t_us"] - t0_log) / 1e6 / speed; time.sleep(max(0.0, due - time.time()))
        req = urllib.request.Request(base, data=json.dumps(spec).encode(), headers={"Content-Type": "application/json"}); t0 = time.time()
        try: r = json.load(urllib.request.urlopen(req, timeout=10)); ids.append(r["job"]); t_push[r["job"]] = t0; wmap.append({"i": i, "job": r["job"], "t_us": w["t_us"], "records": w["n_rec"], "chunks": w["n_chunks"]})
        except Exception as e: print("  window %d REFUSED: %s" % (i, e), flush=True); wmap.append({"i": i, "job": None, "t_us": w["t_us"], "records": w["n_rec"], "chunks": w["n_chunks"], "refused": str(e)[:80]})
    print("  pushed %d/%d windows in %.1f s" % (len(ids), len(wins), time.time() - t0_wall), flush=True)
    os.makedirs(cfg.STATE + "/streams", exist_ok=True); json.dump({"run": run, "jobs": ids, "t_push": t_push, "flightlog": os.path.abspath(log), "K": K, "speed": speed, "lag": lag, "deadline": deadline, "types": sorted(types), "template": os.path.abspath(tpl_p), "windows": wmap}, open(cfg.STATE + "/streams/produce-%s.json" % run, "w"))
    return 0

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
