#!/usr/bin/env python3
"""Offline test for HAPI-FLIGHTLOG: DataFlash parsing, chunking, window building, validation numbers. Run: python3 tests/test_flightlog.py"""
import os, sys, struct, random, tempfile, subprocess, json
H = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."); sys.path.insert(0, os.path.join(H, "hapid"))
import produce_flightlog as F
HEAD = b"\xA3\x95"
def fmt(tid, name, f, cols, ln): return HEAD + bytes([128]) + struct.pack("<BB", tid, ln) + name.encode().ljust(4, b"\0") + f.encode().ljust(16, b"\0") + cols.encode().ljust(64, b"\0")
out = fmt(128, "FMT", "BBnNZ", "Type,Length,Name,Format,Columns", 89) + fmt(1, "ATT", "Qfff", "TimeUS,Roll,Pitch,Yaw", 23) + fmt(3, "GPS", "QIfff", "TimeUS,Status,Lat,Lng,Alt", 27)
t = 5_000_000; random.seed(1)
for i in range(500):
    out += HEAD + bytes([1]) + struct.pack("<Qfff", t, random.random(), random.random(), random.random())
    if i % 10 == 0: out += HEAD + bytes([3]) + struct.pack("<QIfff", t + 200, 3, 34.05, -117.8, 300.0)
    t += 20000
out = out[:300] + b"\x00\x00garbage" + out[300:]     # junk in the middle must be skipped, not crash
p = os.path.join(tempfile.mkdtemp(), "f.bin"); open(p, "wb").write(out)
FAIL = []
def check(n, c):
    print(("PASS " if c else "FAIL ") + n)
    if not c: FAIL.append(n)
recs = [(a, b, c) for a, b, c in F.records(p) if a is not None]
check("records parsed with timestamps (~550, junk skipped)", 520 <= len(recs) <= 550)
check("record raw bytes keep the header", all(r[:2] == HEAD for _, _, r in recs))
check("ATT record is 23 bytes -> 1 chunk; GPS 27 -> 1 chunk", len(F.chunks(recs[0][2])) == 1 and all(len(c) == 64 for c in F.chunks(recs[0][2])))
check("chunk of a 40-byte record is 2 x 32", len(F.chunks(b"x" * 40)) == 2 and F.chunks(b"x" * 40)[1].endswith("00" * 24))
tpl = next(x for x in (os.path.join(H, "jobs", "examples", "window8_tree.json"), os.path.join(H, "pkg", "jobs", "examples", "window8_tree.json")) if os.path.exists(x))
r = subprocess.run([sys.executable, os.path.join(H, "hapid", "produce_flightlog.py"), p, "--template", tpl, "--records", "20", "--dry"], capture_output=True, text=True, env=dict(os.environ, HAPI_STATE=tempfile.mkdtemp()))
check("dry run exits 0", r.returncode == 0)
check("dry run reports windows and deadline", "windows" in r.stdout and "deadline" in r.stdout)
r2 = subprocess.run([sys.executable, os.path.join(H, "hapid", "produce_flightlog.py"), p, "--template", tpl, "--records", "2000", "--dry"], capture_output=True, text=True, env=dict(os.environ, HAPI_STATE=tempfile.mkdtemp()))
check("too many chunks per window is refused", r2.returncode != 0)
print("\n%d failure(s)" % len(FAIL)); sys.exit(1 if FAIL else 0)
