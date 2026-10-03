#!/usr/bin/env python3
"""Replay: a recorded flight (ArduPilot DataFlash .bin) as 8 device streams through HAPI's door.
  hapi replay data/flight.bin [--window 5] [--rate 0.2] [--n 0] [--loop] [--wait] [--leaf raw|digest] [--chunks 20] [--dry]
                              [--template jobs/examples/window8.json] [--alt jobs/examples/window8_tree.json]
Every window covers WINDOW seconds of flight time. Leaves d1..d8 carry that slice of GPS, IMU, ATT, BARO, MAG, CURR,
RCIN, RCOU -- the raw record bytes (--leaf raw) or their SHA-256 (--leaf digest); the leaf label binds device and
slice number. Windows are pushed at --rate/s (default real time = 1/WINDOW) via POST /jobs. A manifest per run keeps
slice bounds, record counts and input hashes: /var/lib/hapi/streams/replay-<run>.json. Never modifies the log."""
import sys as _sys, os as _os; _sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".")); import cfg
import hashlib, json, os, struct, sys, time, uuid, urllib.request
PORT = cfg.DOOR_PORT; HOST = cfg.DOOR_HOST
DEVICES = ["GPS", "IMU", "ATT", "BARO", "MAG", "CURR", "RCIN", "RCOU"]
SZ = {'a': 64, 'b': 1, 'B': 1, 'h': 2, 'H': 2, 'i': 4, 'I': 4, 'f': 4, 'd': 8, 'n': 4, 'N': 16, 'Z': 64,
      'c': 2, 'C': 2, 'e': 4, 'E': 4, 'L': 4, 'M': 1, 'q': 8, 'Q': 8}

def parse(path):
    """DataFlash -> {device: [(t_ms, raw_record_bytes), ...]}, driven by the log's own FMT messages."""
    d = open(path, "rb").read(); fmt = {}; out = {k: [] for k in DEVICES}; i = 0
    while i + 3 <= len(d):
        if d[i] != 0xA3 or d[i + 1] != 0x95: i += 1; continue
        t = d[i + 2]
        if t == 0x80:
            if i + 89 > len(d): break
            ty, ln = d[i + 3], d[i + 4]
            name = d[i + 5:i + 9].split(b"\0")[0].decode(errors="replace")
            f = d[i + 9:i + 25].split(b"\0")[0].decode(errors="replace")
            cols = d[i + 25:i + 89].split(b"\0")[0].decode(errors="replace").split(",")
            toff = tfmt = tdiv = None; off = 0; cand = {}
            for c, lab in zip(f, cols):
                if lab in ("TimeUS", "TimeMS", "T") and c in "IQ": cand[lab] = (off, c)
                off += SZ.get(c, 0)
            for lab in ("TimeUS", "T", "TimeMS"):        # old GPS records: TimeMS = GPS week ms, T = boot ms
                if lab in cand: toff, tfmt = cand[lab]; tdiv = 1000 if lab == "TimeUS" else 1; break
            fmt[ty] = (name, ln, toff, tfmt, tdiv); i += 89; continue
        if t not in fmt: i += 1; continue
        name, ln, toff, tfmt, tdiv = fmt[t]
        if ln < 3: i += 1; continue
        if ln < 3: i += 1; continue
        if i + ln > len(d): break
        if name in out and toff is not None:
            out[name].append((struct.unpack_from("<" + tfmt, d, i + 3 + toff)[0] // tdiv, d[i:i + ln]))
        i += ln
    return out

def slices(recs, window_s):
    dense = max(recs.values(), key=len)
    if not dense: return []
    ts = sorted(t for t, _ in dense); trim = len(ts) // 200
    t0, t1 = ts[trim], ts[-1 - trim]                      # trim 0.5 % each end: corrupt stamps in old logs
    w = max(1, int(window_s * 1000)); nb = (t1 - t0) // w + 1
    if nb > 100000: raise SystemExit("RESULT: FAIL -- implausible flight span %d ms" % (t1 - t0))
    out = [{"k": k, "t0_ms": t0 + k * w, "t1_ms": t0 + (k + 1) * w, "dev": {}, "n": {}} for k in range(nb)]
    for dv in DEVICES:
        parts = [[] for _ in range(nb)]
        for t, r in recs[dv]:
            if t0 <= t < t0 + nb * w: parts[(t - t0) // w].append(r)
        for k in range(nb): out[k]["dev"][dv] = b"".join(parts[k]); out[k]["n"][dv] = len(parts[k])
    return out

def leaf(dev, k, raw, mode, chunks=1):
    """One device slice -> the leaf's job list. chunks>1: the slice is cut into that many pieces, sent as ONE
    request, so the board's lanes hash them in parallel (khnum: 20). Always exactly `chunks` jobs: a short or
    absent slice is padded with fixed 32-byte pad messages, so the root always sees 8 x chunks digests."""
    label = "%s-%04d" % (dev, k % 10000)
    if mode == "digest" or chunks <= 1:
        hexv = hashlib.sha256(("absent:" + dev).encode()).hexdigest() if not raw else (hashlib.sha256(raw).hexdigest() if mode == "digest" else raw.hex())
        return [[hexv, label]]
    sz = max(1, -(-len(raw) // chunks)); out = []
    for j in range(chunks):
        c = raw[j * sz:(j + 1) * sz] or hashlib.sha256(("pad:%s:%d" % (dev, j)).encode()).digest()
        out.append([c.hex(), label])
    return out

BLK = 32
def blocks(raw, dev):
    """A device slice as 32-byte CXOF messages; 0x80 then zeros pads the last block so the mapping is injective.
    An absent device still contributes one block, so every window commits all 8 devices."""
    b = bytes(raw) + b"\x80"
    if len(b) % BLK: b += b"\x00" * (BLK - len(b) % BLK)
    return [b[i:i + BLK] for i in range(0, len(b), BLK)]

def block_spec(s, deadline_s=60):
    """One window: 8 khnum absorb stages (32-B blocks, domain-separated by device+window), 8 aten per-device
    trees, one aten window tree over the device roots, one signature. Every byte is committed by the fabric."""
    nodes, edges, inp = {}, [], {}
    for j, dv in enumerate(DEVICES, 1):
        bl = blocks(s["dev"][dv], dv); k = "d%d" % j
        cs = "%s%d" % (dv[0], s["k"] % 1000)          # short domain tag: device initial + window number
        inp[k] = [[b.hex(), cs] for b in bl]
        nodes[k] = {"fn": "hash", "in": "$input.%s" % k}
        nodes["t%d" % j] = {"fn": "tree", "in": {"leaves": ["$%s.out[%d]" % (k, i) for i in range(len(bl))]}}
        edges += [[k, "t%d" % j], ["t%d" % j, "t"]]
    nodes["t"] = {"fn": "tree", "in": {"leaves": ["$t%d.out" % j for j in range(1, 9)]}}
    nodes["s"] = {"fn": "sign", "in": {"seed_hex": "00" * 32, "bits": 4, "h": 2, "leaf": 0, "msg_hex": "$t.out"}}
    edges.append(["t", "s"])
    return {"graph": {"nodes": nodes, "edges": edges}, "input": inp, "correctness": "cross-verify",
            "deadline_s": deadline_s, "reconfigure": "never", "curiosity": True}

def main(argv):
    if not argv: print(__doc__); return 2
    log = argv[0]; a = argv[1:]
    def opt(k, d=None): return a[a.index(k) + 1] if k in a else d
    window = float(opt("--window", 5)); rate = float(opt("--rate", 0) or 0) or 1.0 / window
    n = int(opt("--n", 0)); loop = "--loop" in a; mode = opt("--leaf", "raw"); chunks = int(opt("--chunks", 1))
    blockmode = "--blocks" in a; dl = float(opt("--deadline", 60))
    tpl = [opt("--template", "jobs/examples/window8.json")] + [x for x in (opt("--alt", "") or "").split(",") if x]
    alts = [json.load(open(p)) for p in tpl]
    recs = parse(log); sl = slices(recs, window)
    print("REPLAY %s: %d s of flight -> %d windows of %g s; records: %s" % (
        os.path.basename(log), (sl[-1]["t1_ms"] - sl[0]["t0_ms"]) // 1000 if sl else 0, len(sl), window,
        " ".join("%s=%d" % (d, len(recs[d])) for d in DEVICES)), flush=True)
    if not sl: print("RESULT: FAIL -- no timed records for the 8 devices"); return 1
    if "--dry" in a:
        for s in sl[:3] + sl[-1:]: print("  win %3d [%d..%d ms) bytes: %s" % (s["k"], s["t0_ms"], s["t1_ms"], " ".join("%s=%d" % (d, len(s["dev"][d])) for d in DEVICES)))
        return 0
    run = str(uuid.uuid4())[:8]; base = "http://%s:%d" % (HOST, PORT); ids = []; t_push = {}; man = []
    print("  leaf=%s chunks=%d rate=%.3g/s templates=%s -> %s" % (mode, chunks, rate, [os.path.basename(p) for p in tpl], base), flush=True)
    i = 0; p = 0; refused = []
    os.makedirs(cfg.STATE + "/streams", exist_ok=True)
    def save():                                              # manifest: written as we go, so a looping service leaves a record
        tmp = cfg.STATE + "/streams/.replay-%s.json" % run
        json.dump({"run": run, "log": os.path.abspath(log), "window_s": window, "leaf": mode, "passes": p, "refused": refused, "jobs": ids, "t_push": t_push, "windows": man}, open(tmp, "w"))
        os.replace(tmp, cfg.STATE + "/streams/replay-%s.json" % run)
    while True:
        for s in sl:
            if n and i >= n: break
            if blockmode: spec = block_spec(s, deadline_s=dl)
            else:
                spec = json.loads(json.dumps(alts[i % len(alts)]))
                for j, dv in enumerate(DEVICES):
                    key = "d%d" % (j + 1)
                    if key in spec.get("input", {}): spec["input"][key] = leaf(dv, s["k"], s["dev"][dv], mode, chunks)
            req = urllib.request.Request(base + "/jobs", data=json.dumps(spec).encode(), headers={"Content-Type": "application/json"})
            t0 = time.time()
            try:
                r = json.load(urllib.request.urlopen(req, timeout=10)); ids.append(r["job"]); t_push[r["job"]] = t0
                man.append({"job": r["job"], "pass": p, "slice": s["k"], "t0_ms": s["t0_ms"], "t1_ms": s["t1_ms"], "template": os.path.basename(tpl[i % len(tpl)]),
                            "records": s["n"], "bytes": {d: len(s["dev"][d]) for d in DEVICES},
                            "sha256": {d: hashlib.sha256(s["dev"][d]).hexdigest() for d in DEVICES}})
            except Exception as e: print("  push %d REFUSED: %s" % (i, e), flush=True); refused.append({"i": i, "slice": s["k"], "t": round(time.time(), 3), "why": str(e)[:120]})
            i += 1
            if i % 10 == 0: print("  pushed %d windows (pass %d, slice %d)" % (i, p, s["k"]), flush=True); save()
            time.sleep(max(0.0, (t0 + 1.0 / rate) - time.time()))
        if (n and i >= n) or not loop: break
        p += 1; save(); print("  flight replayed end to end; pass %d starts" % p, flush=True)
    print("  pushed %d/%d" % (len(ids), i), flush=True); save()
    if "--wait" not in a: return 0
    done = {}; t_end = time.time() + 600
    while len(done) < len(ids) and time.time() < t_end:
        for j in ids:
            if j in done: continue
            try: st = json.load(urllib.request.urlopen(base + "/jobs/" + j, timeout=10))
            except Exception: continue
            if st.get("status") not in ("queued", "running"): done[j] = st; done[j]["latency_s"] = round(time.time() - t_push[j], 2)
        time.sleep(0.3)
    ok = [j for j in ids if done.get(j, {}).get("status") == "DONE" and done[j].get("verified") is not False]
    wrong = [j for j in ids if done.get(j, {}).get("verified") is False]
    lost = [j for j in ids if j not in done or done[j].get("status") != "DONE"]
    met = [j for j in ids if done.get(j, {}).get("met") is True]
    lat = sorted(d["latency_s"] for d in done.values())
    print("REPLAY %s SUMMARY: pushed=%d ok=%d wrong=%d lost=%d on-time=%d  latency s: median=%.1f max=%.1f" % (
        run, len(ids), len(ok), len(wrong), len(lost), len(met), lat[len(lat) // 2] if lat else 0, lat[-1] if lat else 0), flush=True)
    for j in wrong + lost: print("   ", j, done.get(j, {}).get("status", "unanswered"), done.get(j, {}).get("why", ""))
    return 0 if len(ok) == len(ids) and ids else 1

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
