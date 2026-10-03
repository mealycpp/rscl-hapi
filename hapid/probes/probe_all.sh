#!/bin/bash
# Layer 1 fan-out: collect facts from every node in the manifest.
set -uo pipefail
cd "$(dirname "$0")"
NODES=$(sed -n '/^nodes:/,/^referee:/p' ../../manifest/nile.yaml \
        | grep -E '^  [a-z0-9-]+:' | awk -F: '{gsub(/ /,"",$1); print $1}')

nhost() { H=$(grep -E "^  $1:" ../../manifest/nile.yaml \
          | sed -n 's/.*addr: *\([0-9.]*\).*/\1/p' | head -1); echo ${H:-$1}; }
# HAPI-ART: derived from the role packages, never hand-maintained.
ART=$(python3 art.py) || { echo "probe: cannot derive artifact list" >&2; exit 1; }
mkdir -p /tmp/hapi-evidence
# HAPI-ENV: what each role interpreter would resolve, hashed ON the node, stored as evidence (S sub-link).
ENVS=$(python3 envspec.py 2>/dev/null)
# HAPI-ATOMIC: write to a temp file, rename into place. A reader sees the old
# snapshot or the new one, never an empty file. '>' emptied every remote file
# for the whole ssh round trip; a verdict reading then saw all remote nodes as
# unreachable (04:29 UTC 2026-09-19: 8 healthy boards isolated during a
# one-node repair). The lock keeps two probes from fanning out at once.
exec 9>/tmp/hapi-evidence/.probe.lock
flock -w 90 9 || { echo "probe: lock held > 90 s by another probe" >&2; exit 1; }
for n in $NODES; do
  ( T=/tmp/hapi-evidence/.$n.json.$$
    if [ "$n" = "$(hostname)" ]; then
      python3 collect.py $ART > $T 2>&1
    else
      timeout 20 ssh -o BatchMode=yes -o ControlMaster=auto -o ControlPath=~/.ssh/hapi-cm-%C -o ControlPersist=120 -o ServerAliveInterval=5 -o ServerAliveCountMax=2 xilinx@$(nhost $n) python3 - $ART < collect.py > $T 2>&1
    fi
    L=$(echo "$ENVS" | awk -v n="$n" '$1==n {print $2, $3}')
    if [ -n "$L" ]; then set -- $L; I=$1; M=${2:-}
      if [ "$n" = "$(hostname)" ]; then $I - "$M" < envhash.py > $T.env 2>/dev/null
      else timeout 25 ssh -o BatchMode=yes -o ControlMaster=auto -o ControlPath=~/.ssh/hapi-cm-%C -o ControlPersist=120 -o ServerAliveInterval=5 -o ServerAliveCountMax=2 xilinx@$(nhost $n) "$I - $M" < envhash.py > $T.env 2>/dev/null; fi
      python3 - $T $T.env "$I" "$M" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
try: env = json.load(open(sys.argv[2]))
except Exception: env = {}
env["interpreter_req"] = sys.argv[3]; env["imports_req"] = [x for x in sys.argv[4].split(",") if x]
d["env"] = env; json.dump(d, open(sys.argv[1], "w"))
PY
      rm -f $T.env
    fi
    python3 -c "import json,sys,time; d=json.load(open(sys.argv[1])); d['received']=time.time(); json.dump(d,open(sys.argv[1],'w'))" $T 2>/dev/null  # HAPI-RECV: master-clock stamp
    mv -f $T /tmp/hapi-evidence/$n.json ) &
done
wait
printf "%-13s %-10s %-22s %s\n" node fpga ports services
for n in $NODES; do
  python3 - "$n" <<'PY'
import json, sys
n = sys.argv[1]
try:
    ev = json.load(open("/tmp/hapi-evidence/%s.json" % n))
    fp = ev["fpga"]["state"] or "?"
    ports = ",".join(str(p) for p in ev["ports"] if p not in (22,53,80,139,445))
    svcs = ";".join("%s=%s" % (u.split('.')[0], s.get("ActiveState"))
                    for u, s in ev["services"].items()) or "-"
    print("%-13s %-10s %-22s %s" % (n, fp, ports, svcs))
except Exception as e:
    print("%-13s COLLECT-FAILED (%s)" % (n, e))
PY
done
