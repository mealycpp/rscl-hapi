#!/usr/bin/env python3
# khnum_node.py - lane server + telemetry (per-CXOF-lane job counters)
import socket, struct, json, argparse, threading, time, os
import khnum_sig as K

LOCK = threading.Lock(); SERVED = [0]; T0 = time.time()
CL = None; LANES = 0; WORKERS = 0; LANEJ = []

def cpus():
    out = []
    for ln in open("/proc/stat"):
        if ln.startswith("cpu") and len(ln) > 3 and ln[3].isdigit():
            f = [int(x) for x in ln.split()[1:]]; out.append([f[3], sum(f)])
    return out

def temp():
    b = "/sys/bus/iio/devices/iio:device0/"
    try:
        r = float(open(b + "in_temp0_raw").read()); o = float(open(b + "in_temp0_offset").read())
        s = float(open(b + "in_temp0_scale").read()); return round((r + o) * s / 1000.0, 1)
    except Exception:
        return None

def rx(s, n):
    b = b""
    while len(b) < n:
        c = s.recv(n - len(b))
        if not c: return None
        b += c
    return b

def handle(conn):
    while True:
        hdr = rx(conn, 4)
        if not hdr: return
        body = rx(conn, struct.unpack(">I", hdr)[0])
        if body is None: return
        req = json.loads(body)
        if req.get("op") == "stats":
            out = {"host": os.uname()[1], "lanes": LANES, "workers": WORKERS,
                   "served": SERVED[0], "cpu": cpus(), "temp": temp(),
                   "lanej": list(getattr(CL, "lanej", [])), "busy": LOCK.locked(),
                   "up": round(time.time() - T0)}
        else:
            jobs = [(bytes.fromhex(h), cs.encode()) for h, cs in req["jobs"]]
            res = []
            with LOCK:
                CH = 40
                for k in range(0, len(jobs), CH):
                    ch = jobs[k:k + CH]
                    res.extend(CL.step(ch)); SERVED[0] += len(ch)
            out = {"res": [r.hex() for r in res]}
        b = json.dumps(out).encode()
        conn.sendall(struct.pack(">I", len(b)) + b)

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=9700)
    ap.add_argument("--workers", type=int, default=2, choices=[1, 2])
    ap.add_argument("--cores", type=int, default=0)
    a = ap.parse_args(); a.trace = False
    CL, _ = K.gate_and_spawn(a, "node")
    LANES = sum(CL.caps); WORKERS = a.workers; LANEJ = [0] * LANES
    s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("0.0.0.0", a.port)); s.listen(16)
    print("khnum node ready on :%d | workers %d | lanes %d" % (a.port, a.workers, LANES), flush=True)
    while True:
        c, _ = s.accept()
        c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        threading.Thread(target=lambda cc=c: (handle(cc), cc.close()), daemon=True).start()
