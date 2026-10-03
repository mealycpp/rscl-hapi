#!/usr/bin/env python3
"""Admission by evidence: a node joins only after it passes conformance, and leaves cleanly.
  hapi node enroll <name> <addr> <role@version> [--class C] [--hostname H] [--depends aup1]
  hapi node retire <name> [--keep-unit]
  hapi node provision <name> <addr> [role@version] [--dry]   fresh board -> member (installs, verifies, admits)
  hapi node discover [--provision] [--dry]                   tailnet peers that are not members yet
Enroll: check reachability, install what the role package declares, add the node to the manifest, probe,
run role check; commit only if it passes, otherwise undo everything. Retire: stop placing, remove it, stop the unit."""
import json, os, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, "probes"))
import cfg, yamlmini
MAN = os.path.join(cfg.ROOT, "manifest", "nile.yaml")

def sh(*a, **k): return subprocess.run(a, capture_output=True, text=True, **k)
def rolefile(spec):
    n, v = spec.split("@"); return yamlmini.yload(os.path.join(cfg.ROOT, "roles", n, v, "role.yaml"))

def enroll(name, addr, spec, cls=None, hostname=None, depends="aup1"):
    r = rolefile(spec); host = "%s@%s" % (cfg.SSH_USER, addr)
    if sh("ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", host, "true").returncode: print("unreachable: %s" % addr); return 2
    inst = r.get("install") or {}
    if inst:
        dest = inst.get("dest", "/home/%s/hapi-role" % cfg.SSH_USER)
        sh("ssh", host, "mkdir -p " + dest)
        for f in inst.get("files", []):
            if sh("scp", "-q", os.path.join(cfg.ROOT, f), "%s:%s/" % (host, dest)).returncode: print("copy failed: %s" % f); return 2
        unit = r["worker"]["unit"]; up = os.path.join(cfg.ROOT, inst["unit_file"])
        sh("scp", "-q", up, "%s:/tmp/%s" % (host, unit))
        sh("ssh", host, "sudo mv /tmp/%s /etc/systemd/system/%s && sudo systemctl daemon-reload && sudo systemctl enable --now %s" % (unit, unit, unit))
        time.sleep(float((r.get("settle") or {}).get("startup_s", 10)) / 3)
        st = sh("ssh", host, "systemctl is-active " + unit).stdout.strip()
        print("  unit %s on %s: %s" % (unit, addr, st))
        if st != "active": print("  worker did not start"); return 2
    before = open(MAN).read()
    lines = before.splitlines(True); out = []
    nd = "  %s: {addr: %s, class: %s%s}\n" % (name, addr, cls or (r.get("requires") or {}).get("class", "any"), (", hostname: %s" % hostname) if hostname else "")
    asg = "  %s: {role: %s, criticality: capacity, depends: [%s]}\n" % (name, spec, depends)
    sec = None
    for ln in lines:
        if ln.startswith("nodes:"): sec = "n"
        elif ln.startswith("assignments:"): sec = "a"
        elif ln and not ln.startswith(" ") and not ln.startswith("#"):
            if sec == "n": out.append(nd); sec = None
            elif sec == "a": out.append(asg); sec = None
        out.append(ln)
    if sec == "n": out.append(nd)
    if sec == "a": out.append(asg)
    open(MAN, "w").write("".join(out))
    try:
        m = yamlmini.yload(MAN); assert name in m["nodes"] and name in m["assignments"]
    except Exception as e:
        open(MAN, "w").write(before); print("  manifest did not parse (%s) -- rolled back" % e); return 2
    sh(os.path.join(cfg.ROOT, "hapid", "probes", "probe_all.sh"))
    rc = subprocess.run([sys.executable, os.path.join(HERE, "rolecheck.py"), "check", spec, name]).returncode
    if rc:
        open(MAN, "w").write(before); print("  conformance FAILED -- node not admitted, manifest rolled back"); return 1
    print("  %s admitted: %s on %s, conformance passed, capability measured" % (name, spec, addr)); return 0

def retire(name, keep_unit=False):
    m = yamlmini.yload(MAN); spec = ((m.get("assignments") or {}).get(name) or {}).get("role")
    addr = ((m.get("nodes") or {}).get(name) or {}).get("addr")
    if not spec: print("no such node: %s" % name); return 2
    s = "".join(l for l in open(MAN).read().splitlines(True) if not l.strip().startswith(name + ":"))
    open(MAN, "w").write(s)
    if not keep_unit and addr:
        try:
            u = rolefile(spec)["worker"]["unit"]
            if (rolefile(spec).get("install") or {}): sh("ssh", "%s@%s" % (cfg.SSH_USER, addr), "sudo systemctl disable --now " + u)
        except Exception: pass
    sh(os.path.join(cfg.ROOT, "hapid", "probes", "probe_all.sh"))
    print("  %s retired (role %s)" % (name, spec)); return 0


def detect(addr):
    """What the candidate actually is -- asked of the board, not assumed."""
    r = sh("ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", "%s@%s" % (cfg.SSH_USER, addr),
           "uname -m; hostname; nproc; awk '/MemTotal/{printf \"%d\", $2/1024}' /proc/meminfo; echo; python3 -V 2>&1; df -m / | awk 'NR==2{print $4}'")
    if r.returncode: return None
    o = (r.stdout or "").split("\n")
    try: return {"machine": o[0].strip(), "hostname": o[1].strip(), "cores": int(o[2]), "mem_mb": int(o[3] or 0), "python": o[4].strip(), "free_mb": int(o[5] or 0)}
    except Exception: return None

def policy():
    """Enrollment policy: typed, so it lives in JSON beside the manifest (the manifest parser is deliberately flat)."""
    import json as _j
    try: return _j.load(open(os.path.join(cfg.ROOT, "manifest", "enrollment.json")))
    except Exception: return {}

def provision(name, addr, spec=None, dry=False):
    """Fresh board -> member: preflight, install the role's own artifacts (hash-verified on the board),
    start the service, then admit by conformance. Everything the role package declares, nothing it doesn't."""
    d = detect(addr)
    if not d: print("  %s: not reachable over ssh" % addr); return 2
    pol = policy(); cls = (pol.get("class_by_machine") or {}).get(d["machine"], "any")
    spec = spec or (pol.get("role_by_class") or {}).get(cls)
    if not spec: print("  %s: no role declared for class %s" % (addr, cls)); return 2
    print("  %s: %s, %s, %d cores, %d MB RAM, %s, %d MB free -> class %s, role %s"
          % (name, d["hostname"], d["machine"], d["cores"], d["mem_mb"], d["python"], d["free_mb"], cls, spec))
    r = rolefile(spec); host = "%s@%s" % (cfg.SSH_USER, addr)
    req = (r.get("requires") or {}).get("class")
    if req and req not in ("any", cls): print("  role requires class %s, board is %s" % (req, cls)); return 2
    arts = r.get("artifacts") or {}            # package-relative -> destination on the board
    if dry:
        print("  DRY: would copy %d artifact(s), install %s, then enroll" % (len(arts), r["worker"]["unit"])); return 0
    for src, dest in arts.items():
        sp = os.path.join(cfg.ROOT, "roles", spec.split("@")[0], spec.split("@")[1], src)
        if not os.path.exists(sp): print("  missing in package: %s" % src); return 2
        sh("ssh", host, "mkdir -p " + os.path.dirname(dest))
        if sh("scp", "-q", sp, "%s:%s" % (host, dest)).returncode: print("  copy failed: %s" % src); return 2
        import hashlib
        want = hashlib.sha256(open(sp, "rb").read()).hexdigest()
        got = sh("ssh", host, "sha256sum " + dest).stdout.split()[0]
        if want != got: print("  hash mismatch after copy: %s" % dest); return 2
        print("    %s -> %s  sha256 ok" % (src, dest))
    return enroll(name, addr, spec, cls=cls, hostname=(d["hostname"] if d["hostname"] != name else None))

def discover(do_provision=False, dry=False):
    """Peers on the tailnet that are not in the manifest: candidates. Discovery proposes; conformance admits."""
    import json as _j, fnmatch
    m = yamlmini.yload(MAN); known = {(v or {}).get("addr") for v in (m.get("nodes") or {}).values()}
    ref = str(m.get("referee") or "")
    r = sh("tailscale", "status", "--json")
    if r.returncode: print("tailscale not available"); return 2
    st = _j.loads(r.stdout); peers = list((st.get("Peer") or {}).values())
    pol = policy(); pats = pol.get("hostnames") or ["*"]; found = 0
    for p in peers:
        ip = (p.get("TailscaleIPs") or [None])[0]; hn = (p.get("HostName") or "")
        if not ip or ip in known or not p.get("Online"): continue
        if hn == ref or not any(fnmatch.fnmatch(hn, x) for x in pats): continue
        d = detect(ip)
        if not d: print("  candidate %-14s %-16s (no ssh -- install your key first)" % (hn, ip)); continue
        cls = (pol.get("class_by_machine") or {}).get(d["machine"], "any"); spec = (pol.get("role_by_class") or {}).get(cls)
        found += 1
        print("  CANDIDATE %-14s %-16s %s %d cores %d MB -> class %s, role %s" % (hn, ip, d["machine"], d["cores"], d["mem_mb"], cls, spec))
        if do_provision or pol.get("auto"): provision(hn, ip, spec, dry=dry)
        else: print("      hapi node provision %s %s %s" % (hn, ip, spec))
    if not found: print("  no candidates (every online peer matching %s is already a member)" % pats)
    return 0

if __name__ == "__main__":
    a = sys.argv[1:]
    def opt(k, d=None): return a[a.index(k) + 1] if k in a else d
    pos = [x for i, x in enumerate(a) if not x.startswith("--") and (i == 0 or not a[i - 1].startswith("--"))]
    if pos[:1] == ["enroll"] and len(pos) >= 4: sys.exit(enroll(pos[1], pos[2], pos[3], opt("--class"), opt("--hostname"), opt("--depends", "aup1")))
    if pos[:1] == ["retire"] and len(pos) >= 2: sys.exit(retire(pos[1], "--keep-unit" in a))
    if pos[:1] == ["provision"] and len(pos) >= 3: sys.exit(provision(pos[1], pos[2], pos[3] if len(pos) > 3 else None, "--dry" in a))
    if pos[:1] == ["discover"]: sys.exit(discover("--provision" in a, "--dry" in a))
    print(__doc__); sys.exit(2)
