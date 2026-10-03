#!/usr/bin/env python3
"""Software twin for the khnum role: Ascon-CXOF128 per NIST SP 800-232 (vendored reference, ascon_ref.py).
A khnum lane job is (32-byte message, customization string) -> 32-byte digest; chain n = n successive applications.
Independent of every board: it catches spec-level errors that board-vs-board cross-checks share."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ascon_ref as A

def cxof(msg, cs, chain=1, n=32):
    x = bytes(msg)
    for _ in range(max(1, chain)): x = A.ascon_hash(x, "Ascon-CXOF128", n, cs)
    return x

def check(jobs, res):
    """jobs: [[msg_hex, cs], ...] as sent; res: [digest_hex, ...] as returned. -> list of mismatch notes (empty = exact)."""
    bad = []
    if len(res or []) != len(jobs): return ["%d results for %d jobs" % (len(res or []), len(jobs))]
    for i, (h, cs) in enumerate(jobs):
        m = bytes.fromhex(h); ref = cxof(m, cs.encode() if isinstance(cs, str) else cs).hex()
        if ref != res[i]: bad.append("#%d %dB lane=%s ref=%s" % (i, len(m), res[i][:12], ref[:12]))
    return bad
