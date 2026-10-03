#!/usr/bin/env python3
"""Responsive-but-wrong fault (false-ready Type III) -- RUNS ON THE WORKER, piped over ssh by `hapi inject wrong`.
Standard library only; imports nothing from HAPI (cfg.py rule for worker-side files).

The role's own service is never touched. For <secs> seconds a NAT redirect sends every connection arriving for the
service port to this proxy, which forwards it to the real service (original destination, reached via OUTPUT so it is
not redirected again) and corrupts digests in the responses:
  mode all     every digest-like hex value in every response gets its last nibble flipped (known-answer goldens fail too)
  mode subtle  every response EXCEPT the answer to the role's own known-answer golden request (passed in as its sha256):
               the golden keeps passing while every piece of real work comes back wrong
The service stays up, answers promptly, and passes liveness/exec probes: exactly the state no liveness check can see.
Cleanup: redirect removed and proxy stopped in `finally`, on SIGTERM/SIGHUP, and by a detached backup timer.
  sudo python3 wrongproxy.py <service_port> <secs> <all|subtle> [golden_request_sha256]      sudo python3 wrongproxy.py --check <service_port>"""
import json, os, re, signal, socket, struct, subprocess, sys, threading, time
TABLE = "hapi_inj"; HEX = re.compile(r"^[0-9a-fA-F]{32,}$"); SKIP_KEYS = {"a_hex", "b_hex", "seed_hex", "msg_hex", "input"}
SO_ORIGINAL_DST = 80

def sh(cmd):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True)

IPT = ("iptables-legacy", "iptables")   # REDIRECT target is built in on the PYNQ kernel (CONFIG_IP_NF_TARGET_REDIRECT=y); NFT_REDIR is not
def redirect_on(port, px):
    errs = []
    for ipt in IPT:
        r = sh("%s -t nat -I PREROUTING -p tcp --dport %d -j REDIRECT --to-ports %d" % (ipt, port, px))
        if r.returncode == 0: return ipt
        errs.append("%s: %s" % (ipt, (r.stderr or "").strip()[:120]))
    r = sh("nft add table ip %s && nft 'add chain ip %s pre { type nat hook prerouting priority -100 ; }' && "
           "nft add rule ip %s pre tcp dport %d redirect to :%d" % (TABLE, TABLE, TABLE, port, px))
    if r.returncode == 0: return "nft"
    sh("nft delete table ip %s" % TABLE); errs.append("nft: %s" % (r.stderr or "").strip()[:120])
    raise RuntimeError("no NAT redirect available -- " + " | ".join(errs))

def redirect_off(kind, port, px):
    if kind == "nft": sh("nft delete table ip %s" % TABLE)
    elif kind: sh("%s -t nat -D PREROUTING -p tcp --dport %d -j REDIRECT --to-ports %d" % (kind, port, px))

def corrupt(v, key=None):
    """flip the last nibble of every digest-like hex string; returns (value, n_flipped)."""
    if isinstance(v, str) and key not in SKIP_KEYS and HEX.match(v):
        return v[:-1] + "%x" % (int(v[-1], 16) ^ 1), 1
    if isinstance(v, list):
        out, n = [], 0
        for x in v:
            y, k = corrupt(x, key); out.append(y); n += k
        return out, n
    if isinstance(v, dict):
        out, n = {}, 0
        for kk, x in v.items():
            y, k = corrupt(x, kk); out[kk] = y; n += k
        return out, n
    return v, 0

def recv_frame(s):
    hdr = b""
    while len(hdr) < 4:
        c = s.recv(4 - len(hdr))
        if not c: return None
        hdr += c
    n = struct.unpack(">I", hdr)[0]; body = b""
    while len(body) < n:
        c = s.recv(n - len(body))
        if not c: raise RuntimeError("closed mid-body")
        body += c
    return body

def send_frame(s, b): s.sendall(struct.pack(">I", len(b)) + b)

STATS = {"conns": 0, "responses": 0, "corrupted": 0}; _sl = threading.Lock()
def canon(obj):
    import hashlib
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()
def handle(c, mode, fallback_port, golden_sha=None):
    try:
        try:
            raw = c.getsockopt(socket.SOL_IP, SO_ORIGINAL_DST, 16); dport = struct.unpack(">H", raw[2:4])[0]; dip = socket.inet_ntoa(raw[4:8])
        except OSError:
            dip, dport = "127.0.0.1", fallback_port
        u = socket.create_connection((dip, dport), timeout=30)
        with _sl: STATS["conns"] += 1
        while True:
            req = recv_frame(c)
            if req is None: break
            send_frame(u, req); resp = recv_frame(u)
            if resp is None: break
            try:
                rq = json.loads(req); rs = json.loads(resp)
                hit = mode == "all" or (golden_sha is not None and canon(rq) != golden_sha)
                n = 0
                if hit and isinstance(rs, dict):
                    rs, n = corrupt(rs)
                    if n: resp = json.dumps(rs).encode()
                with _sl:
                    STATS["responses"] += 1; STATS["corrupted"] += 1 if n else 0
            except ValueError: pass
            send_frame(c, resp)
    except Exception: pass
    finally:
        try: c.close()
        except Exception: pass

def main(argv):
    if argv[:1] == ["--check"]:
        port = int(argv[1]); px = 18000 + port % 1000
        kind = redirect_on(port + 50000 if port + 50000 < 65536 else 1, px)   # a port nothing uses: proves NAT works, redirects no traffic
        redirect_off(kind, port + 50000 if port + 50000 < 65536 else 1, px); print(json.dumps({"ok": True, "nat": kind})); return 0
    port, secs, mode = int(argv[0]), float(argv[1]), argv[2]; golden_sha = argv[3] if len(argv) > 3 else None
    if mode not in ("all", "subtle"): print("mode must be all|subtle"); return 2
    if mode == "subtle" and not golden_sha: print("subtle needs the golden request's sha256"); return 2
    px = 18000 + port % 1000
    ls = socket.socket(); ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); ls.bind(("0.0.0.0", px)); ls.listen(64); ls.settimeout(0.5)
    # backup cleanup, detached: removes the redirect even if this process is killed hard
    rule = "-t nat -D PREROUTING -p tcp --dport %d -j REDIRECT --to-ports %d" % (port, px)
    subprocess.Popen(["sh", "-c", "sleep %d; nft delete table ip %s 2>/dev/null; iptables-legacy %s 2>/dev/null; iptables %s 2>/dev/null"
                      % (int(secs) + 30, TABLE, rule, rule)], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    stop = []
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT): signal.signal(sig, lambda *a: stop.append(1))
    kind = None; t0 = time.time()
    try:
        kind = redirect_on(port, px)
        print(json.dumps({"event": "on", "t": t0, "port": port, "proxy": px, "mode": mode, "nat": kind}), flush=True)
        while not stop and time.time() - t0 < secs:
            try: c, _ = ls.accept()
            except socket.timeout: continue
            threading.Thread(target=handle, args=(c, mode, port, golden_sha), daemon=True).start()
    finally:
        redirect_off(kind, port, px); ls.close()
        print(json.dumps({"event": "off", "t": time.time(), "dur": round(time.time() - t0, 1), **STATS}), flush=True)
    return 0

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
