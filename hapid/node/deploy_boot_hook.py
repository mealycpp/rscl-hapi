#!/usr/bin/env python3
"""Install the boot-convergence backstop on the named nodes: /opt/hapi/boot_converge.sh,
hapi-boot-converge.service (enabled), and /etc/hapi/role.env derived from the node's
role package (BIT, UNIT, SETTLE). Idempotent. Ends with a DRY run on each node.
  usage: deploy_boot_hook.py NODE..."""
import base64, os, socket, subprocess, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), ".."))
import verdict
R = verdict.ROOT
man = verdict.yload(os.path.join(R, "manifest", "nile.yaml")); get = verdict._roles(R)
hook = open(os.path.join(R, "hapid", "node", "boot_converge.sh"), "rb").read()
unit = open(os.path.join(R, "deploy", "systemd", "hapi-boot-converge.service"), "rb").read()
b64 = lambda x: base64.b64encode(x).decode()
rc = 0
for n in sys.argv[1:]:
    a = (man.get("assignments") or {}).get(n)
    spec = a.get("role", "none") if isinstance(a, dict) else (a or "none")
    if spec == "none": print("  %-12s no role -- skipped" % n); continue
    r = get(spec); bit = (r.get("bitstream") or {}).get("file"); u = (r.get("worker") or {}).get("unit")
    if not bit or not u: print("  %-12s role declares no bitstream/unit -- skipped" % n); continue
    env = "BIT=%s\nUNIT=%s\nSETTLE=%s\n" % (bit, u, (r.get("settle") or {}).get("startup_s", 45))
    cmd = ("set -e; echo %s | base64 -d > /tmp/.hb; bash -n /tmp/.hb; "
           "sudo -n install -m 755 /tmp/.hb /opt/hapi/.bc.new; sudo -n mv -f /opt/hapi/.bc.new /opt/hapi/boot_converge.sh; rm -f /tmp/.hb; "
           "echo %s | base64 -d | sudo -n tee /etc/systemd/system/hapi-boot-converge.service >/dev/null; "
           "sudo -n mkdir -p /etc/hapi; echo %s | base64 -d | sudo -n tee /etc/hapi/role.env >/dev/null; "
           "sudo -n systemctl daemon-reload; sudo -n systemctl enable hapi-boot-converge.service >/dev/null 2>&1; "
           "sudo -n env DRY=1 /opt/hapi/boot_converge.sh 2>&1 | tail -1") % (b64(hook), b64(unit), b64(env.encode()))
    nd = (man.get("nodes") or {}).get(n) or {}
    argv = (["bash", "-c", cmd] if (nd.get("hostname") or n) == socket.gethostname() else
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "xilinx@" + verdict.host_of(man, n), cmd])
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=120)
        out = (p.stdout.strip().splitlines() or [p.stderr.strip() or "no output"])[-1]
        if p.returncode: rc = 1
    except Exception as x: out = "FAILED %s" % type(x).__name__; rc = 1
    print("  %-12s %s" % (n, out[out.find("hapi-boot"):] if "hapi-boot" in out else out))
sys.exit(rc)
