#!/usr/bin/env python3
"""hapi repin agent -- deploy hapid/lease.py to every node in the manifest,
verify each node's hash, and move the node_contract pin ONLY if every node
verified. A partial deploy keeps the old pin, so the changed nodes show
AGENT SKEW (the truth) instead of the manifest certifying a mixed fleet."""
import hashlib, os, re, socket, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import verdict
ROOT = verdict.ROOT

def main(argv):
    if argv[:1] == ["role"]: return repin_role(argv)
    if argv[:1] != ["agent"]:
        print("usage: hapi repin agent"); return 2
    data = open(os.path.join(ROOT, "hapid", "lease.py"), "rb").read()
    want = hashlib.sha256(data).hexdigest()
    mp = os.path.join(ROOT, "manifest", "nile.yaml"); man = verdict.yload(mp)
    dst = man["node_contract"]["agent"]["file"]; me = socket.gethostname()
    sh = ("cat > /tmp/.hapi-agent.new && sudo -n mkdir -p {d} && sudo -n cp /tmp/.hapi-agent.new {f}.new "
          "&& sudo -n chmod 755 {f}.new && sudo -n mv -f {f}.new {f} && rm -f /tmp/.hapi-agent.new "
          "&& sha256sum {f} | cut -d' ' -f1").format(d=os.path.dirname(dst), f=dst)
    bad = []
    print("deploying %s (%s) to %d nodes" % (dst, want[:12], len(man["nodes"])))
    for n, nd in man["nodes"].items():
        nd = nd if isinstance(nd, dict) else {}
        cmd = (["bash", "-c", sh] if (nd.get("hostname") or n) == me else
               ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "xilinx@" + verdict.host_of(man, n), sh])
        try:
            out = subprocess.run(cmd, input=data, capture_output=True, timeout=30).stdout.decode().split()
            got = out[-1] if out else "no output"
        except Exception as x: got = type(x).__name__
        if got != want: bad.append(n)
        print("  %-12s %s" % (n, "ok" if got == want else "FAILED (%s)" % got[:16]))
    if bad:
        print("\nNOT pinned: %d/%d nodes failed %s -- manifest keeps the old pin." % (len(bad), len(man["nodes"]), bad))
        return 1
    txt = open(mp).read()
    new, k = re.subn(r"(agent:\s*\{file:\s*%s,\s*sha256:\s*)[0-9a-f]{64}" % re.escape(dst), r"\g<1>" + want, txt)
    if k != 1: print("pin line not found in manifest -- not pinned"); return 1
    if new == txt: print("\nverified on all %d nodes; pin already %s" % (len(man["nodes"]), want[:12])); return 0
    open(mp, "w").write(new)
    subprocess.run(["git", "-C", ROOT, "commit", "-q", "-m",
                    "repin agent %s (verified %d/%d nodes)" % (want[:12], len(man["nodes"]), len(man["nodes"])),
                    "--", "manifest/nile.yaml"])
    for m in (man.get("control") or {}).get("masters") or []:
        nd = man["nodes"].get(m) if isinstance(man["nodes"].get(m), dict) else {}
        if (nd.get("hostname") or m) != me:
            subprocess.run(["ssh", "-o", "BatchMode=yes", "xilinx@" + verdict.host_of(man, m),
                            "cd ~/hapi && git pull -q && echo '  %s synced'" % m])
    print("\npinned %s -- verified on all %d nodes" % (want[:12], len(man["nodes"])))
    return 0

def repin_role(argv):
    """hapi repin role NAME@VER bitstream|worker [--yes]
    The repo copy roles/NAME/VER/KIND/<basename> is canonical: it is what redeploy
    pushes. Without --yes: report how every node running the role compares to the
    repo copy and to the current pin. With --yes: move the pin to the repo copy;
    nodes still on the old artifact then show SKEW until repaired in a window."""
    import json
    if len(argv) < 3 or argv[2] not in ("bitstream", "worker"):
        print("usage: hapi repin role NAME@VER bitstream|worker [--yes]"); return 2
    spec, kind, yes = argv[1], argv[2], "--yes" in argv
    name, ver = spec.split("@")
    rp = os.path.join(ROOT, "roles", name, ver, "role.yaml")
    sec = verdict.yload(rp).get(kind) or {}
    if not sec.get("file"):
        print("role %s declares no %s" % (spec, kind)); return 2
    canon = os.path.join(ROOT, "roles", name, ver, kind, os.path.basename(sec["file"]))
    if not os.path.exists(canon):
        print("REFUSED: no canonical copy at %s -- redeploy has nothing to push; add it to the repo first"
              % os.path.relpath(canon, ROOT)); return 1
    want = hashlib.sha256(open(canon, "rb").read()).hexdigest()
    old = sec.get("sha256", "TODO")
    subprocess.run([os.path.join(ROOT, "hapid", "probes", "probe_all.sh")], capture_output=True)
    man = verdict.yload(os.path.join(ROOT, "manifest", "nile.yaml"))
    nodes = [n for n, a in man["assignments"].items()
             if (a.get("role") if isinstance(a, dict) else a) == spec]
    print("%s %s   repo copy %s   pinned %s" % (spec, kind, want[:12], old[:12]))
    for n in nodes:
        try:
            got = json.load(open("%s/%s.json" % (verdict.EV, n)))["artifacts"].get(sec["file"])
        except Exception:
            got = None
        state = ("unreadable" if not got else "= repo copy" if got == want
                 else "= current pin (differs from repo copy)" if got == old else "differs from BOTH")
        print("  %-12s %s" % (n, state))
    if want == old:
        print("pin already equals the repo copy -- nothing to change"); return 0
    if not yes:
        print("DRY RUN: pin not moved. --yes makes the repo copy the truth."); return 1
    txt = open(rp).read()
    pat = r"(^%s:\s*\{file:\s*%s,\s*sha256:\s*)(TODO|[0-9a-f]{64})" % (kind, re.escape(sec["file"]))
    new, k = re.subn(pat, lambda m: m.group(1) + want, txt, flags=re.M)
    if k != 1:
        print("pin line not found in role.yaml -- not pinned"); return 1
    open(rp, "w").write(new)
    subprocess.run(["git", "-C", ROOT, "commit", "-q", "-m",
                    "repin %s %s -> %s (repo copy)" % (spec, kind, want[:12]), "--", os.path.relpath(rp, ROOT)])
    me = socket.gethostname()
    for m in (man.get("control") or {}).get("masters") or []:
        nd = (man.get("nodes") or {}).get(m) or {}
        if (nd.get("hostname") or m) != me:
            subprocess.run(["ssh", "-o", "BatchMode=yes", "xilinx@" + verdict.host_of(man, m),
                            "cd ~/hapi && git pull -q && echo '  %s synced'" % m])
    print("pinned %s %s = %s" % (spec, kind, want[:12])); return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
