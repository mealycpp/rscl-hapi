#!/usr/bin/env python3
"""HAPI-POOL: fresh challenge inputs with their twin answers, computed ahead of time, out of the dispatcher's process.

Oct 5 ledger: an R2 board answers a fresh challenge in ~90 ms (median; 26 Sep at 3.75 s, 27 Sep at 6.25 s and a quiet
6 Oct alike), yet the stage records charged the challenge 0.8-1.0 s. The difference was the master, not the board:
fresh_challenge computed the twin's expected answers inline, in the challenge thread, in pure Python (the vendored
Ascon-CXOF128 reference: ~9.4 ms per lane on this A53), eight leaf stages per window under one interpreter lock, two
windows overlapping at 3.75 s. The twin does not have to run at lease time; only the input has to be unseen.

A child process (this file run as a script) draws random inputs, computes the twin, and writes one (input, answer)
pair per line to its stdout; the dispatcher reads them into a bounded queue. Backpressure is the pipe: with the stock
full the child blocks on write and costs nothing. A pair is drawn once and discarded, so every challenge input is
still random and unseen by the node -- only WHEN the twin ran has changed, not what is sent or how it is checked.

The dispatcher never waits for the pool. A draw that finds the stock short computes the rest inline (as before) and the
caller records the miss in provenance (pre_dispatch_golden.pool = [hit, miss]), so a run where the pool starved or its
child died is visible, never silent. HAPI_POOL=0 disables the pool (inline twin, the 26 Sep behaviour);
HAPI_POOL_STOCK sets the stock per (msg_bytes, cs) (default 512 pairs; the pipe holds ~500 more)."""
import os, queue, subprocess, sys, threading, time

ENABLED = os.environ.get("HAPI_POOL", "1") not in ("0", "", "no", "off")
STOCK = int(os.environ.get("HAPI_POOL_STOCK", 512))
RESTART_S = 30.0          # a dead child is started again at most this often; until then every draw is a miss
_pools = {}; _plock = threading.Lock()

class _Pool:
    def __init__(self, msg_bytes, cs):
        self.msg_bytes = int(msg_bytes); self.cs = str(cs); self.q = queue.Queue(maxsize=STOCK)
        self.p = None; self.started = 0.0; self.dead = True; self.restarts = -1
        self.start()
    def start(self):
        self.started = time.time(); self.dead = False; self.restarts += 1
        self.p = subprocess.Popen([sys.executable, os.path.abspath(__file__), str(self.msg_bytes), self.cs],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True, bufsize=1)   # stderr inherited: a child's traceback lands in the dispatcher's log
        threading.Thread(target=self._reader, args=(self.p,), daemon=True, name="hapi-pool-%d" % self.p.pid).start()
    def _reader(self, p):
        try:
            for line in p.stdout:
                try: m, e = line.split()
                except ValueError: continue
                self.q.put((m, e))          # blocks while the stock is full -> the pipe fills -> the child blocks on write
        except Exception: pass
        finally:
            self.dead = True
            try: p.stdout.close()
            except Exception: pass
            try: p.wait(timeout=5)
            except Exception: pass
            sys.stderr.write("pool: child %d for (%d, %r) ended (rc %s)\n" % (p.pid, self.msg_bytes, self.cs, p.returncode)); sys.stderr.flush()
    def alive(self):
        if self.dead or self.p.poll() is not None: self.dead = True
        return not self.dead

def _pool(msg_bytes, cs):
    key = (int(msg_bytes), str(cs))
    with _plock:
        P = _pools.get(key)
        if P is None: P = _pools[key] = _Pool(*key)
        elif not P.alive() and time.time() - P.started > RESTART_S: P.start()
        return P

def draw(msg_bytes, cs, w):
    """Up to w (msg_hex, expected_hex) pairs for (msg_bytes, cs), each drawn once; fewer -- possibly none -- when the
    stock is short, the child is dead, or the pool is off. Never blocks: the caller computes what is missing inline."""
    if not ENABLED or w <= 0: return []
    P = _pool(msg_bytes, cs); out = []
    for _ in range(int(w)):
        try: out.append(P.q.get_nowait())
        except queue.Empty: break
    return out

def warm(msg_bytes=32, cs="hapi-fresh"):
    """Start the child now (e.g. from the streamer at start-up) so the first window does not pay the misses."""
    if ENABLED: _pool(msg_bytes, cs)

def stock(msg_bytes=32, cs="hapi-fresh"):
    """(pairs in the queue, child alive, restarts) -- for the console and tests."""
    key = (int(msg_bytes), str(cs))
    with _plock: P = _pools.get(key)
    return (P.q.qsize(), P.alive(), P.restarts) if P else (0, False, 0)

def serve(msg_bytes, cs, out):
    """The child: random inputs and their twin answers, one pair per line, until the reader goes away."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import cxof_twin
    mb = int(msg_bytes); csb = cs.encode()
    try: os.nice(5)                       # never ahead of the dispatcher for a core; there are idle ones
    except Exception: pass
    try:
        while True:
            m = os.urandom(mb)
            out.write(m.hex() + " " + cxof_twin.cxof(m, csb).hex() + "\n"); out.flush()
    except (BrokenPipeError, OSError, KeyboardInterrupt):
        # the reader is gone. The failed flush leaves the line in the buffer, and the interpreter flushes stdout once
        # more at exit -> a second EPIPE, "Exception ignored", rc 120 (seen on aup1, Python 3.10). Point stdout at
        # /dev/null first (the recipe in the Python docs, signal.SIGPIPE note) so the exit is silent and rc is 0.
        try: os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except Exception: pass
        return 0

if __name__ == "__main__":
    if len(sys.argv) != 3: print("usage: pool.py msg_bytes customization", file=sys.stderr); sys.exit(2)
    sys.exit(serve(sys.argv[1], sys.argv[2], sys.stdout))
