#!/usr/bin/env python3
"""HAPI Layer 1 -- node-local fact collector. Facts only, no judgment.
READ-ONLY: opens files, reads systemd state. Never writes, never signals."""
import json, subprocess, hashlib, os, socket, sys, time

def sh(c):
    try: return subprocess.run(c, shell=True, capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception as e: return "ERR:%s" % e

def sha256(p):
    try:
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
        return h.hexdigest()
    except Exception: return None

def fpga():
    try: return open("/sys/class/fpga_manager/fpga0/state").read().strip()
    except Exception: return None

def loaded():
    """What the kernel last wrote to the fabric -- whoever wrote it. Other loaders
    exist (PYNQ's boot overlay, the pipeline script) and none of them tell us, so
    the kernel log is ground truth; HAPI's own record is secondary."""
    import re
    out = {}
    try:
        r = sh("sudo -n dmesg 2>/dev/null | grep 'fpga_manager fpga0: writing' | tail -1")
        m = re.search(r"\[\s*([0-9.]+)\].*writing (\S+) to", r or "")
        if m: out = {"name": m.group(2), "at_uptime": float(m.group(1))}
    except Exception: pass
    try: out["hapi"] = json.load(open("/var/lib/hapi/loaded.json"))
    except Exception: pass
    return out or None

def identity():
    d = {"hostname": socket.gethostname()}
    try: d["uptime_s"] = float(open("/proc/uptime").read().split()[0])  # HAPI-BOOT
    except Exception: pass
    try:
        for ln in open("/etc/hapi/node.yaml"):
            if ":" in ln:
                k, v = ln.split(":", 1); d[k.strip()] = v.strip()
    except Exception: pass
    return d

def ports():
    s = set()
    for ln in sh("ss -tln").splitlines()[1:]:
        p = ln.split()
        if len(p) >= 4 and ":" in p[3]:
            q = p[3].rsplit(":", 1)[-1]
            if q.isdigit(): s.add(int(q))
    return sorted(s)

def service(u):
    i = {}
    for ln in sh("systemctl show %s --property=ActiveState,SubState,MainPID,"
                 "ExecMainStartTimestamp,FragmentPath,ExecStart" % u).splitlines():
        if "=" in ln:
            k, v = ln.split("=", 1); i[k] = v
    es = i.pop("ExecStart", "")
    m = es.split("path=", 1)[1].split(";", 1)[0].strip() if "path=" in es else None
    i["exec_path"] = m
    i["exec_sha256"] = sha256(m) if m else None
    if i.get("FragmentPath"): i["unit_sha256"] = sha256(i["FragmentPath"])
    return i

units = [a for a in sys.argv[1:] if not a.startswith("file:")]   # the role packages say which units exist; no defaults here
files = [a[5:] for a in sys.argv[1:] if a.startswith("file:")] or [
    "/home/xilinx/khnum/deploy/khnum.bit", "/home/xilinx/khnum/khnum_node.py",
    "/home/xilinx/aten/fpga/ring_v1/aten_ring_v1_1e.bit",
    "/home/xilinx/atend/atend/target/release/atend"]
ev = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
      "identity": identity(), "fpga": {"state": fpga(), "loaded": loaded()},
      "ports": ports(), "services": {}, "artifacts": {},
      "host": {"cores": os.cpu_count(), "machine": os.uname().machine,                      # HAPI-HOST: ARM side of the node
               "load1": (lambda: float(open("/proc/loadavg").read().split()[0]))() if os.path.exists("/proc/loadavg") else None}}
for u in units:
    s = service(u)
    if s.get("FragmentPath"): ev["services"][u] = s
for f in files:
    ev["artifacts"][f] = sha256(f)
print(json.dumps(ev, indent=1))
