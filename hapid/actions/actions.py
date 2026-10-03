#!/usr/bin/env python3
"""HAPI Layer 3 -- action verbs. Dumb by design: no judgment, no retries, no
convergence logic (that is Layer 4). Every action is an explicit shell command
so it is auditable and reproducible.

SAFETY:
  * dry-run is the DEFAULT; execution requires mode: enforce for that role
  * HAPI never programs the FPGA directly -- it corrects the declared artifact
    and restarts the unit, letting the role's own start path load the fabric
  * commands touch ONLY the role's declared artifact paths and its unit
"""
import json, os, subprocess, sys
R = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))

_MAN = None
def _man():
    global _MAN
    if _MAN is None:
        sys.path.insert(0, os.path.join(R, "hapid"))
        from yamlmini import yload
        _MAN = yload(os.path.join(R, "manifest", "nile.yaml"))
    return _MAN

def fabric_owner(node):
    """'exclusive' means HAPI may load this node's fabric. Anything else means it
    may not. Default is SHARED, because the fabric is one exclusive resource per
    node and another system may be holding it -- a node is HAPI's only if the
    manifest says so. Eventually this becomes a lease on the witness, held by
    whichever system is running; until every system takes that lease, refusing is
    the only safe default."""
    n = (_man().get("nodes", {}) or {}).get(node, {})
    return (n.get("fabric", "shared") if isinstance(n, dict) else "shared")

def _fabric_refusal(node, spec, what):
    if not spec.get("bitstream"): return None
    if fabric_owner(node) == "exclusive": return None
    return ("REFUSED %s on %s: this role's start path loads the fabric, and the "
            "node is fabric: shared -- another system may hold it" % (what, node), [])

def _host(node):
    n = (_man().get("nodes", {}) or {}).get(node)
    a = n.get("addr") if isinstance(n, dict) else None
    return a or node

def _ssh(node, cmd):
    return ["ssh", "-o", "BatchMode=yes", "xilinx@%s" % _host(node), cmd]

def _scp(src, node, dst):
    return ["scp", "-q", src, "xilinx@%s:%s" % (_host(node), dst)]

# ---- the five verbs; each returns (description, [argv, ...]) ----

def redeploy_artifact(node, role, kind, spec):
    """kind in {bitstream, worker}: push the declared artifact from the repo."""
    path = spec[kind]["file"]
    local = os.path.join(R, "roles", role["name"], role["version"],
                         kind, os.path.basename(path))
    return ("redeploy %s -> %s:%s" % (kind, node, path),
            [_scp(local, node, path + ".hapi-new"),
             _ssh(node, "mv -f %s.hapi-new %s" % (path, path))])

def _query(node, cmd, timeout=10):
    """Read-only query run NOW (plan time); local when node is this host."""
    import socket, subprocess
    nd = (_man().get("nodes") or {}).get(node) or {}
    argv = (["bash", "-c", cmd] if (nd.get("hostname") or node) == socket.gethostname() else
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "xilinx@" + _host(node), cmd])
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout
    except Exception:
        return None, ""

def _conflict_refusal(node, unit):  # HAPI-CONFLICT
    """Starting a unit makes systemd STOP every unit it conflicts with, in either
    direction. atend-worker conflicts with khonsu-service and ring-service --
    other systems on the same node. HAPI never stops another system as a side
    effect: an active conflicting service refuses the start, and so does not
    being able to check (unknown is not safe)."""
    rc, out = _query(node, "for u in $(systemctl show %s -p Conflicts -p ConflictedBy --value); do "
                           "case $u in *.service) [ \"$(systemctl is-active $u)\" = active ] && echo $u;; esac; done; true" % unit)
    if rc != 0:
        return ("REFUSED start of %s on %s: cannot read its conflicts -- a start could stop another system" % (unit, node), [])
    act = sorted(set(out.split()) - {unit})
    if act:
        return ("REFUSED start of %s on %s: conflicts with ACTIVE %s -- starting it would stop another system"
                % (unit, node, ", ".join(act)), [])
    return None

def restart(node, spec):
    """Restart the unit. Whether that reloads the fabric depends on the role's
    load method: alloc_hold_pynq_venv loads in ExecStartPre (always);
    pynq_overlay workers attach with download=False and load only when PYNQ's
    statefile disagrees. Refused on shared fabric, and refused if the start
    would stop another system (Conflicts=)."""
    u = spec["worker"]["unit"]
    r = _fabric_refusal(node, spec, "restart %s" % u)
    if r: return r
    r = _conflict_refusal(node, u)
    if r: return r
    return ("restart %s on %s (re-runs its own bitstream load)" % (u, node),
            [_ssh(node, "sudo systemctl restart %s" % u)])

def load_personality(node, spec):
    """Program the fabric with the declared bitstream. HAPI's own explicit load:
    the role's start path attaches with download=False and never loads, so
    without this verb 'reprogram' replaced a file and called the fabric fixed.
    Records what it loaded in /var/lib/hapi/loaded.json for the collector."""
    bit = spec["bitstream"]["file"]
    interp = (spec.get("worker") or {}).get("interpreter", "python3")
    rec = json.dumps({"file": bit, "sha256": spec["bitstream"].get("sha256"), "by": "hapi"})
    method = spec["bitstream"].get("load") or "pynq_overlay"  # HAPI-LOAD
    if method not in ("pynq_overlay", "alloc_hold_pynq_venv"):
        return ("REFUSED load on %s: role declares unknown load method %r" % (node, method), [])
    if method == "alloc_hold_pynq_venv":
        # The unit's ExecStartPre loads the bitstream AND holds the CMA buffers the
        # worker maps. An out-of-band load would reprogram the fabric underneath
        # live mappings; the only correct load is the unit's own start.
        d, c = restart(node, spec)
        if d.startswith("REFUSED"): return d, []
        u = spec["worker"]["unit"]
        return ("load %s via %s's own start path (%s)" % (os.path.basename(bit), u, method),
                c + [_ssh(node, "sudo mkdir -p /var/lib/hapi && echo '%s' | sudo tee /var/lib/hapi/loaded.json >/dev/null" % rec),
                     _ssh(node, "sudo mkdir -p /etc/hapi && printf 'BIT=%s\\nUNIT=%s\\nSETTLE=%s\\n' | sudo tee /etc/hapi/role.env >/dev/null"
                          % (bit, u, (spec.get("settle") or {}).get("startup_s", 45)))])
    return ("load %s into the fabric of %s" % (os.path.basename(bit), node),
            [_ssh(node, "sudo /bin/bash -lc \"%s -c 'from pynq import Overlay; Overlay(\\\"%s\\\", download=True)'\"" % (interp, bit)),
             _ssh(node, "sudo mkdir -p /var/lib/hapi && echo '%s' | sudo tee /var/lib/hapi/loaded.json >/dev/null" % rec),
             _ssh(node, "sudo mkdir -p /etc/hapi && printf 'BIT=%s\\nUNIT=%s\\nSETTLE=%s\\n' | sudo tee /etc/hapi/role.env >/dev/null"
                  % (bit, (spec.get("worker") or {}).get("unit", ""), (spec.get("settle") or {}).get("startup_s", 45)))])

def reprogram(node, role, spec):
    """Wrong personality: fix the artifact, PROGRAM THE FABRIC, then restart so
    the workers attach to what was just loaded."""
    r = _fabric_refusal(node, spec, "reprogram")
    if r: return r
    d1, c1 = redeploy_artifact(node, role, "bitstream", spec)
    d2, c2 = load_personality(node, spec)
    if d2.startswith("REFUSED"): return d2, []  # HAPI-LOAD: never replace a file and skip the load
    if (spec["bitstream"].get("load") or "pynq_overlay") == "alloc_hold_pynq_venv":
        d3, c3 = "no separate restart (the load was the unit start)", []
    else:
        d3, c3 = restart(node, spec)
        if d3.startswith("REFUSED"): return d3, []
    return ("reprogram: %s; %s; %s" % (d1, d2, d3), c1 + c2 + c3)

def _roles_get(spec):
    import verdict; return verdict._roles(R)(spec)

def reboot(node, spec=None):
    """Node answers SSH but something below the service is wedged. Safe only
    because the boot-convergence hook restores the declared fabric on the way
    back up; before that hook existed, a reboot CAUSED the boot race."""
    # HAPI-REBOOT: a reboot stops EVERYTHING on the node, so it needs a window
    # (fabric exclusive to HAPI) AND no active service outside HAPI's manifest.
    if fabric_owner(node) != "exclusive":
        return ("REFUSED reboot of %s: no window open (fabric: shared)" % node, [])
    ours = set()
    for a in (_man().get("assignments") or {}).values():
        sp = a.get("role", "none") if isinstance(a, dict) else a
        if sp != "none":
            u = (_roles_get(sp).get("worker") or {}).get("unit")
            if u and u != "none": ours.add(u)
    # foreign = active AND locally installed (/etc/systemd/system) AND not ours.
    # OS units live under /lib; tailscaled is the network HAPI itself rides on.
    rc, out = _query(node, "for u in $(systemctl list-units --type=service --state=active --no-legend --plain | awk '{print $1}'); do "
                           "case $(systemctl show $u -p FragmentPath --value) in /etc/systemd/system/*) echo $u;; esac; done")
    if rc != 0:
        return ("REFUSED reboot of %s: cannot list its services -- unknown is not safe" % node, [])
    foreign = sorted(u for u in out.split() if u not in ours and not u.startswith("hapi-") and u != "tailscaled.service")
    if foreign:
        return ("REFUSED reboot of %s: active services outside HAPI's manifest would be killed: %s"
                % (node, ", ".join(foreign[:6])), [])
    return ("reboot %s (window open, no foreign services; boot convergence restores the fabric)" % node,
            [_ssh(node, "sudo systemctl reboot")])

def rebind(node, spec):
    """Endpoint missing/wrong: the endpoint is produced by the unit, so restart."""
    d, c = restart(node, spec)
    return ("rebind endpoint :%s via %s" % (spec["endpoint"]["port"], d), c)

def reenroll(node, spec):
    """Membership: write HAPI's own identity file. Touches nothing else."""
    return ("reenroll %s (write /etc/hapi/node.yaml)" % node,
            [_ssh(node, "sudo mkdir -p /etc/hapi && "
                        "echo 'name: %s' | sudo tee /etc/hapi/node.yaml >/dev/null" % node)])

VERBS = {"reprogram": reprogram, "reboot": reboot, "load": load_personality, "redeploy": redeploy_artifact,
         "restart": restart, "rebind": rebind, "reenroll": reenroll}

# ---- gap -> plan ----

def plan_for(node, role, spec, failed):
    """failed: set of coordinate letters that are False. Returns [(verb, desc, cmds)]."""
    out = []
    if "P" in failed: out.append(("reprogram",) + reprogram(node, role, spec))
    if "S" in failed:
        d, c = redeploy_artifact(node, role, "worker", spec)
        d2, c2 = restart(node, spec)
        out.append(("redeploy", d + " then " + d2, c + c2))
    if "E" in failed and "S" not in failed: out.append(("rebind",) + rebind(node, spec))
    if "M" in failed: out.append(("reenroll",) + reenroll(node, spec))
    if "H" in failed and not ({"P","S","E","M"} & failed):
        out.append(("restart",) + restart(node, spec))   # Type III: links green, path broken
    return out

def execute(plan, mode="observe"):
    """Executes ONLY when mode == 'enforce'. Otherwise prints the plan."""
    for verb, desc, cmds in plan:
        if mode != "enforce":
            print("  [dry-run] %-10s %s" % (verb, desc))
            for c in cmds: print("             $ %s" % " ".join(c))
            continue
        print("  [EXEC] %-10s %s" % (verb, desc))
        for c in cmds:
            r = subprocess.run(c, capture_output=True, text=True, timeout=120)
            print("         rc=%d %s" % (r.returncode, (r.stderr or "").strip()[:120]))
