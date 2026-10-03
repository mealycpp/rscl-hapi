#!/usr/bin/env python3
"""Dispatcher-host load sampler for the NG-RES load sweep. Standalone: reads /proc only, writes one JSON line
per sample, touches nothing else. Run on aup1 beside the matrix:  python3 tools/cpusample.py OUT.jsonl [period_s]
Each line: t (epoch), load1 (1-min load average), cpu (busy fraction of all cores over the period), per-core busy
fractions, and the dispatcher process count (pgrep -f 'bin/hapi (stream|naive)'). Stop with Ctrl-C or SIGTERM."""
import json, os, signal, subprocess, sys, time

out = sys.argv[1] if len(sys.argv) > 1 else "cpusample.jsonl"
period = float(sys.argv[2]) if len(sys.argv) > 2 else 5.0

def cpu_times():
    rows = {}
    with open("/proc/stat") as f:
        for line in f:
            if line.startswith("cpu"):
                p = line.split(); name = p[0]; v = list(map(int, p[1:]))
                idle = v[3] + (v[4] if len(v) > 4 else 0); total = sum(v)
                rows[name] = (idle, total)
    return rows

def dispatchers():
    try:
        r = subprocess.run(["pgrep", "-fc", "bin/hapi (stream|naive)"], capture_output=True, text=True, timeout=5)
        return int(r.stdout.strip() or 0)
    except Exception:
        return -1

stop = False
def _sig(*_):
    global stop; stop = True
signal.signal(signal.SIGTERM, _sig); signal.signal(signal.SIGINT, _sig)

prev = cpu_times()
with open(out, "a") as f:
    while not stop:
        time.sleep(period)
        cur = cpu_times(); rec = {"t": round(time.time(), 3), "load1": os.getloadavg()[0], "disp": dispatchers()}
        busy = {}
        for k in cur:
            if k in prev:
                di = cur[k][0] - prev[k][0]; dt = cur[k][1] - prev[k][1]
                busy[k] = round(1.0 - di / dt, 4) if dt > 0 else None
        rec["cpu"] = busy.pop("cpu", None); rec["cores"] = busy
        f.write(json.dumps(rec) + "\n"); f.flush(); prev = cur
