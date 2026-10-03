#!/usr/bin/env python3
"""HAPI black box: one append-only, self-describing, timestamped event log per day -- /var/lib/hapi/blackbox/nile-YYYY-MM-DD.hapi
Binary layout = ArduPilot DataFlash (0xA3 0x95 <type> <packed fields>; FMT records describe every type), so Mission Planner /
MAVExplorer / pymavlink open a HAPI run like a flight log. TimeUS = wall-clock microseconds on the master.
  hapi blackbox csv [MSG] [file]     plain view;   hapi blackbox info [file]     counts per message type"""
import sys as _sys, os as _os; _sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".")); import cfg
import fcntl, os, struct, sys, time, glob
DIR = cfg.STATE + "/blackbox"; HEAD = b"\xa3\x95"
# name: (type id, format, columns) -- DataFlash format chars: Q u64, I u32, H u16, B u8, f float, n char[4], N char[16], Z char[64]
MSGS = {
    "RDY": (200, "QNBBBBBBBBZ", "TimeUS,Node,Ready,P,S,E,D,H,M,C,Notes"),
    "PLC": (201, "QNBffZ",      "TimeUS,Job,Stages,Score,PlaceMs,Cut"),
    "STG": (202, "QNnNfffBNf",  "TimeUS,Job,Stage,Node,GoldMs,RunMs,VerMs,Ver,By,LeaseMs"),
    "RPL": (203, "QNnNNZ",      "TimeUS,Job,Stage,From,To,Why"),
    "WIN": (204, "QNnffnBf",    "TimeUS,Job,Status,Latency,Deadline,Out,Repl,WallMs"),
    "AUD": (205, "QNnBBZ",      "TimeUS,Job,Verd,Pass,Total,Failed"),
    "INJ": (206, "QNNB",        "TimeUS,Action,Arg,Dry"),
    "EVID": (207, "QNff",       "TimeUS,Node,AgeS,Uptime"),
}
_SZ = {"Q": 8, "I": 4, "H": 2, "B": 1, "f": 4, "n": 4, "N": 16, "Z": 64}
def _len(fmt): return 3 + sum(_SZ[c] for c in fmt)
def _pack(fmt, vals):
    out = b""
    for c, v in zip(fmt, vals):
        if c in "nNZ": out += (str(v if v is not None else "").encode("utf-8", "replace")[:_SZ[c]]).ljust(_SZ[c], b"\0")
        elif c == "f": out += struct.pack("<f", float(v or 0))
        elif c == "Q": out += struct.pack("<Q", int(v or 0))
        elif c == "I": out += struct.pack("<I", int(v or 0) & 0xFFFFFFFF)
        elif c == "H": out += struct.pack("<H", int(v or 0) & 0xFFFF)
        elif c == "B": out += struct.pack("<B", int(v or 0) & 0xFF)
    return out
def _fmt_record(tid, name, fmt, cols):
    return HEAD + bytes([128]) + struct.pack("<BB", tid, _len(fmt)) + name.encode().ljust(4, b"\0") + fmt.encode().ljust(16, b"\0") + cols.encode().ljust(64, b"\0")
def _path():
    """day file named by the master clock -- unless that clock is implausible against the newest existing file
    (HAPI-SKEW: on Sep 20 a crash loop filed real events under 2037 and 2101). Then events go to nile-clockskew.hapi."""
    os.makedirs(DIR, exist_ok=True); now = time.time()
    try:
        ref = max(os.stat(os.path.join(DIR, f)).st_mtime for f in os.listdir(DIR) if f.endswith(".hapi") and "clockskew" not in f)
        if now < ref - 86400 or now > ref + 30 * 86400: return os.path.join(DIR, "nile-clockskew.hapi")
    except ValueError: pass
    return os.path.join(DIR, time.strftime("nile-%Y-%m-%d.hapi"))
def log(name, *vals):
    """append one record; a new day file starts with the FMT table (FMT itself first, DataFlash convention)"""
    tid, fmt, cols = MSGS[name]
    try:
        p = _path()
        with open(p, "ab") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            if f.tell() == 0:
                f.write(_fmt_record(128, "FMT", "BBnNZ", "Type,Length,Name,Format,Columns"))
                for n, (t, fm, co) in MSGS.items(): f.write(_fmt_record(t, n, fm, co))
            f.write(HEAD + bytes([tid]) + _pack(fmt, (int(time.time() * 1e6),) + tuple(vals)))
    except Exception: pass
# ---- reader (own, no dependency) ----
def read(path=None):
    p = path or sorted(glob.glob(os.path.join(DIR, "*.hapi")))[-1]; data = open(p, "rb").read(); i = 0; fmts = {}
    while i + 3 <= len(data):
        if data[i:i + 2] != HEAD: i += 1; continue
        t = data[i + 2]
        if t == 128:
            tid, ln = struct.unpack_from("<BB", data, i + 3); name = data[i + 5:i + 9].rstrip(b"\0").decode(); fm = data[i + 9:i + 25].rstrip(b"\0").decode(); co = data[i + 25:i + 89].rstrip(b"\0").decode()
            fmts[tid] = (name, fm, co.split(",")); i += 89; continue
        if t not in fmts: i += 1; continue
        name, fm, cols = fmts[t]; j = i + 3; vals = []
        for c in fm:
            n = _SZ[c]; raw = data[j:j + n]; j += n
            vals.append(raw.rstrip(b"\0").decode("utf-8", "replace") if c in "nNZ" else struct.unpack("<" + {"Q": "Q", "I": "I", "H": "H", "B": "B", "f": "f"}[c], raw)[0])
        yield name, dict(zip(cols, vals)); i = j
def main(argv):
    if argv[:1] == ["csv"]:
        want = argv[1] if len(argv) > 1 and argv[1].isupper() else None; path = argv[2] if len(argv) > 2 else (argv[1] if len(argv) > 1 and not argv[1].isupper() else None)
        first = True
        for name, rec in read(path):
            if want and name != want: continue
            if first: print("Msg," + ",".join(rec.keys())); first = False
            print(name + "," + ",".join(str(v) for v in rec.values()))
        return 0
    if argv[:1] == ["info"]:
        path = argv[1] if len(argv) > 1 else None; c = {}
        for name, _ in read(path): c[name] = c.get(name, 0) + 1
        print("BLACKBOX %s: %s" % (path or "latest", c)); return 0
    print(__doc__); return 2
if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
