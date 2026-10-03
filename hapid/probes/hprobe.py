#!/usr/bin/env python3
"""H-probe: golden-transaction client. Length-prefixed JSON (RSCL family)."""
import socket, struct, json, sys, time


def _msg_sizes():
    """Exact message sizes the roles' lane protocols accept, declared by each role package (catalog msg_bytes).
    HAPI's core names no accelerator: a new fabric with a different block size is covered by declaring it."""
    import glob, json as _js, os as _os
    root = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "..", "roles")
    out = set()
    for f in glob.glob(_os.path.join(root, "*", "*", "catalog.json")):
        try: c = _js.load(open(f))
        except Exception: continue
        for impls in c.get("functions", {}).values():
            for e in impls:
                if e.get("msg_bytes") and (e.get("request_key") == "jobs" or e.get("op") == "jobs"): out.add(int(e["msg_bytes"]))
    return out or {32}
MSG_SIZES = _msg_sizes()

def txn(host, port, obj, timeout=5.0):
    # HAPI-GUARD: the khnum lane protocol ({"jobs": [[hex, cs], ...]}) hashes exactly KHNUM_MSG bytes. A longer message is
    # silently truncated by the node's driver, a shorter one kills a lane worker (node then fails silent). Never send either.
    _j = obj.get("jobs") if isinstance(obj, dict) else None
    if isinstance(_j, list) and _j and all(isinstance(x, (list, tuple)) and len(x) == 2 and isinstance(x[0], str) for x in _j):
        _bad = [(k, len(x[0]) // 2) for k, x in enumerate(_j) if (len(x[0]) // 2) not in MSG_SIZES]
        if _bad: raise ValueError("input guard: this lane protocol hashes exactly %s-byte messages (declared by the role packages); job(s) %s" % (sorted(MSG_SIZES), ", ".join("#%d=%dB" % b for b in _bad[:6])))
    if isinstance(_j, list) and _j and all(isinstance(x, dict) and "a_hex" in x for x in _j):     # wave protocol
        _bw = [(k, len(x["a_hex"]) // 2) for k, x in enumerate(_j) if (len(x["a_hex"]) // 2) not in MSG_SIZES]
        _bw += [(k, len(x["b_hex"]) // 2) for k, x in enumerate(_j) if x.get("b_hex") and (len(x["b_hex"]) // 2) not in MSG_SIZES]
        if _bw: raise ValueError("input guard: this wave protocol takes exactly %s-byte operands; job(s) %s" % (sorted(MSG_SIZES), ", ".join("#%d=%dB" % b for b in _bw[:6])))
    t0 = time.time()
    with socket.create_connection((host, port), timeout=timeout) as s:
        s.settimeout(timeout)
        b = json.dumps(obj).encode()
        s.sendall(struct.pack(">I", len(b)) + b)
        hdr = b""
        while len(hdr) < 4:
            c = s.recv(4 - len(hdr))
            if not c: raise RuntimeError("closed")
            hdr += c
        n = struct.unpack(">I", hdr)[0]
        body = b""
        while len(body) < n:
            c = s.recv(n - len(body))
            if not c: raise RuntimeError("closed mid-body")
            body += c
    return json.loads(body), round((time.time() - t0) * 1000, 1)

if __name__ == "__main__":
    host, port, op = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    try:
        r, ms = txn(host, port, {"op": op})
        print(json.dumps({"ok": True, "ms": ms, "resp": r}))
    except Exception as e:
        print(json.dumps({"ok": False, "err": str(e)}))
