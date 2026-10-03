#!/usr/bin/env python3
"""Offline test for tools/attest_verify.py: honest windows verify; a forged leaf digest, a refused window and a tampered log byte are each named."""
import os, sys, json, struct, random, tempfile, subprocess
H = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."); sys.path.insert(0, os.path.join(H, "hapid")); sys.path.insert(0, os.path.join(H, "tools"))
import produce_flightlog as F, cxof_twin, shake_twin
S = tempfile.mkdtemp(); st = os.path.join(S, "st"); os.makedirs(st + "/results"); os.makedirs(st + "/streams"); os.environ["HAPI_STATE"] = st
HEAD = b"\xA3\x95"
def fmt(tid, name, f, cols, ln): return HEAD + bytes([128]) + struct.pack("<BB", tid, ln) + name.encode().ljust(4, b"\0") + f.encode().ljust(16, b"\0") + cols.encode().ljust(64, b"\0")
out = fmt(128, "FMT", "BBnNZ", "Type,Length,Name,Format,Columns", 89) + fmt(1, "ATT", "Qfff", "TimeUS,Roll,Pitch,Yaw", 23); t = 1_000_000; random.seed(3)
for i in range(400): out += HEAD + bytes([1]) + struct.pack("<Qfff", t, random.random(), random.random(), random.random()); t += 20000
log = os.path.join(S, "f.bin"); open(log, "wb").write(out)
tpl = next(x for x in (os.path.join(H, "jobs", "examples", "window8_tree.json"), os.path.join(H, "pkg", "jobs", "examples", "window8_tree.json")) if os.path.exists(x))
T = json.load(open(tpl)); leaves = sorted(k for k in T["input"] if k.startswith("d")); K = 60
recs = [x for x in F.records(log) if x[0] is not None]
def tree_root(lv):
    lv = list(lv)
    while len(lv) > 1:
        nx = [shake_twin.golden({"mode": 1, "iters": 1, "a_hex": lv[i], "b_hex": lv[i + 1]}) for i in range(0, len(lv) - 1, 2)]; lv = nx + ([lv[-1]] if len(lv) % 2 else [])
    return lv[0]
wmap = []
for wi in range(3):
    grp = recs[wi * K:(wi + 1) * K]; jobs = []
    for tt, n, r in grp: jobs += [[c, "fl:%s" % n] for c in F.chunks(r)]
    per = {k: [] for k in leaves}
    for j, jb in enumerate(jobs): per[leaves[j % len(leaves)]].append(jb)
    prov = {}; res = {}; dig = []
    for k in leaves:
        o = [cxof_twin.cxof(bytes.fromhex(h), cs.encode()).hex() for h, cs in per[k]]
        if wi == 1 and k == "d3": o[0] = o[0][:-1] + ("0" if o[0][-1] != "0" else "1")
        prov[k] = {"input": per[k]}; res[k] = {"res": o}; dig += o
    root = tree_root(dig); prov["t"] = {"input": {"leaves": dig}}; res["t"] = {"root_hex": root}
    prov["s"] = {"input": {"seed_hex": "00" * 32, "bits": 4, "h": 2, "leaf": 0, "msg_hex": root}}; res["s"] = {"leaf": 0, "md_hex": "ab", "sig_hex": "cd", "auth_hex": "ef"}
    json.dump({"provenance": {"nodes": prov, "verified": True}, "result": res}, open(st + "/results/job%d.json" % wi, "w")); wmap.append({"i": wi, "job": "job%d" % wi, "t_us": grp[0][0]})
wmap.append({"i": 3, "job": None, "t_us": recs[3 * K][0], "refused": "door"})
pj = st + "/streams/produce-r1.json"; json.dump({"run": "r1", "jobs": ["job0", "job1", "job2"], "flightlog": log, "K": K, "types": [], "template": tpl, "windows": wmap}, open(pj, "w"))
data = bytearray(open(log, "rb").read()); off = data.find(recs[2 * K + 5][2]); data[off + 10] ^= 0xFF; tl = os.path.join(S, "t.bin"); open(tl, "wb").write(data)
FAIL = []
def check(n, c):
    print(("PASS " if c else "FAIL ") + n)
    if not c: FAIL.append(n)
def run(*a): return subprocess.run([sys.executable, os.path.join(H, "tools", "attest_verify.py"), pj] + list(a), capture_output=True, text=True, env=dict(os.environ)).stdout
o = run("--log", log)
check("honest: 2 verified, 1 mismatch (forged leaf), 1 gap", "verified 2  mismatch 1  gaps 1" in o)
check("forged leaf digest named (window 1, d3)", "window    1  job1  MISMATCH(d3:leaf digest)" in o)
check("refused window reported as a gap", "GAP(refused at the door)" in o)
o2 = run("--log", tl)
check("tampered log byte located to its window and leaf", "MISMATCH(d6:records)" in o2 and "window    2" in o2)
o3 = run()
check("without the log, records are not checked and the forged leaf is still caught", "records vs" not in o3 and "d3:leaf digest" in o3)
print("\n%d failure(s)" % len(FAIL)); sys.exit(1 if FAIL else 0)
