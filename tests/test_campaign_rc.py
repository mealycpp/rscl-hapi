#!/usr/bin/env python3
"""Offline tests for campaign.py's harness logic (HAPI-RC, HAPI-PHASE anchor). Stubs the dispatcher, producer, inject and services."""
import os, sys, json, tempfile, time, types, subprocess
os.environ["HAPI_STATE"] = tempfile.mkdtemp(); os.environ["HAPI_EVIDENCE"] = tempfile.mkdtemp()
H = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."); sys.path.insert(0, os.path.join(H, "hapid"))
import campaign, verdict, cfg
FAIL = []
def check(n, c):
    print(("PASS " if c else "FAIL ") + n)
    if not c: FAIL.append(n)
for d in ("new", "active"): os.makedirs(os.path.join(cfg.STATE, "spool", d), exist_ok=True)
os.makedirs(os.path.join(campaign.SDIR), exist_ok=True); os.makedirs(cfg.STATE + "/campaigns", exist_ok=True)
tpl = next(x for x in (os.path.join(H, "jobs", "examples", "window8_tree.json"), os.path.join(H, "pkg", "jobs", "examples", "window8_tree.json")) if os.path.exists(x))
class FakeProc:
    def __init__(self, rc, alive_for=0.0): self.rc = rc; self.t = time.time() + alive_for
    def poll(self): return None if time.time() < self.t else self.rc
    @property
    def returncode(self): return self.rc
    def wait(self, timeout=None): return self.rc
    def send_signal(self, s): self.t = 0
    def kill(self): self.t = 0
RC = {"disp": 0}
def fake_popen(cmd, **kw):
    if "stream" in cmd or "naive" in cmd:
        for c in ("clean", "sigstop"): open("/tmp/campaign_%s_hapi.log" % c, "w").write("STREAM abcd1234: 2 x t\n")
        open(os.path.join(campaign.SDIR, "abcd1234.jsonl"), "w").write(json.dumps({"cut": {"d1": "khnum-b3/lanes"}}) + "\n")
        return FakeProc(RC["disp"], alive_for=0.12)   # exits at count during the drain, before idle reaches 4, as the real dispatchers do   # exits at count before the drain, as the real dispatchers do
    return FakeProc(0, alive_for=0.2)   # producer
campaign.subprocess.Popen = fake_popen
campaign.sh = lambda c: 0
campaign.summary = lambda sid: {"n": 2, "on time": 2, "late": 0, "wrong": 0, "lost": 0, "replaced": 0, "p50": 1, "p95": 1, "max": 1}
_rs = time.sleep; campaign.time.sleep = lambda s: _rs(s / 100.0)   # harness waits scaled 100x (8 s -> 80 ms, drain 4 x 5 s -> 200 ms)
# 1. dispatcher exit 1 (some windows lost/wrong) is NOT death -> rc 0
RC["disp"] = 1; rc = campaign.main(["clean", "hapi", "2", "--template", tpl]); rec = json.loads(open(cfg.STATE + "/campaigns/log.jsonl").read().splitlines()[-1])
check("dispatcher exit 1 = summary, not death (campaign rc 0)", rc == 0 and rec["dispatcher_died"] is None and rec["dispatcher_rc"] == 1)
# 2. dispatcher exit 2 = death -> rc 5
RC["disp"] = 2; rc = campaign.main(["clean", "hapi", "2", "--template", tpl]); rec = json.loads(open(cfg.STATE + "/campaigns/log.jsonl").read().splitlines()[-1])
check("dispatcher exit 2 = death (campaign rc 5)", rc == 5 and rec["dispatcher_died"] == 2)
# 3. exit 0 = clean
RC["disp"] = 0; rc = campaign.main(["clean", "hapi", "2", "--template", tpl]); rec = json.loads(open(cfg.STATE + "/campaigns/log.jsonl").read().splitlines()[-1])
check("exit 0 = clean (rc 0, dispatcher_rc 0)", rc == 0 and rec["dispatcher_rc"] == 0)
# 4. phase anchor with an auto target reads the cluster-wide refresh, not a file named auto
ev = verdict.EV; os.makedirs(ev, exist_ok=True); t0 = time.time()
for n in ("khnum-b1", "aup2"): json.dump({"received": t0}, open(os.path.join(ev, n + ".json"), "w"))
import threading
def bump():
    _rs(0.6); json.dump({"received": t0 + 5}, open(os.path.join(ev, "khnum-b1.json"), "w"))
threading.Thread(target=bump, daemon=True).start()
RC["disp"] = 0; t1 = time.time(); rc = campaign.main(["sigstop", "hapi", "2", "--template", tpl, "--board", "auto", "--phase", "1:2"]); rec = json.loads(open(cfg.STATE + "/campaigns/log.jsonl").read().splitlines()[-1])
check("auto target: phase anchored on the cluster refresh (no 150 s wait)", rec["phase"]["t0"] == t0 + 5 and time.time() - t1 < 20)
print("\n%d failure(s)" % len(FAIL)); sys.exit(1 if FAIL else 0)
