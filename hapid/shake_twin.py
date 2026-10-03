"""Software twin of aten's wave jobs: SHAKE-256 with 32-byte output, bit-exact with the lanes (from the ATEN client/testbench)."""
import hashlib
def golden(job):
    p = bytes.fromhex(job["a_hex"]) + (bytes.fromhex(job["b_hex"]) if job.get("mode") else b"")
    out = hashlib.shake_256(p).digest(32)
    for _ in range(int(job["iters"]) - 1): out = hashlib.shake_256(out).digest(32)
    return out.hex()
def check_wave(jobs, results_hex):
    """indices of jobs whose recorded result differs from the twin"""
    return [i for i, (j, r) in enumerate(zip(jobs, results_hex)) if golden(j) != r]
