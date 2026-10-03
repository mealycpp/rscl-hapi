#!/usr/bin/env python3
"""SoC lane server: the same lane protocol as the fabric roles, computed in software (Ascon-CXOF128).
Exists to show that a new role joins HAPI by declaration -- catalog, golden, twin, endpoint -- with no change
to HAPI's core, and to provide the CPU baseline a fabric is measured against.
  soft_node.py [--port 9800] [--workers 4]"""
import argparse, json, os, socket, struct, threading, time
from concurrent.futures import ThreadPoolExecutor
import ascon_ref as A
T0 = time.time(); SERVED = [0]; LOCK = threading.Lock()

def cxof(msg, cs, n=32): return A.ascon_hash(msg, "Ascon-CXOF128", n, cs)

def rx(s, n):
    b = b""
    while len(b) < n:
        c = s.recv(n - len(b))
        if not c: return None
        b += c
    return b

def handle(conn, pool, lanes, workers):
    try:
        while True:
            h = rx(conn, 4)
            if not h: return
            body = rx(conn, struct.unpack(">I", h)[0])
            if body is None: return
            req = json.loads(body)
            if req.get("op") == "stats":
                out = {"host": os.uname()[1], "lanes": lanes, "workers": workers, "served": SERVED[0],
                       "machine": os.uname().machine, "up": round(time.time() - T0), "busy": False}
            else:
                jobs = [(bytes.fromhex(x[0]), x[1].encode()) for x in req["jobs"]]
                res = list(pool.map(lambda j: cxof(j[0], j[1]).hex(), jobs))
                with LOCK: SERVED[0] += len(jobs)
                out = {"res": res}
            b = json.dumps(out).encode(); conn.sendall(struct.pack(">I", len(b)) + b)
    except Exception:
        return
    finally:
        try: conn.close()
        except Exception: pass

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--port", type=int, default=9800); ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args(); pool = ThreadPoolExecutor(max_workers=a.workers)
    s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind(("0.0.0.0", a.port)); s.listen(16)
    print("soft node ready on :%d | workers %d | %s" % (a.port, a.workers, os.uname().machine), flush=True)
    while True:
        c, _ = s.accept(); c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        threading.Thread(target=handle, args=(c, pool, a.workers, a.workers), daemon=True).start()
