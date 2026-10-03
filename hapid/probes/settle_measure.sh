#!/usr/bin/env bash
# Measure per-role realization latency: after a cold start, how long until
# the endpoint binds and until h1 answers. Produces settle.startup_s, the
# budget reconcile.py needs to distinguish "not ready yet" from
# "not ready ever". Read-only w.r.t. artifacts; restarts the unit only.
# Usage: settle_measure.sh <node> <unit> <port> <h1-op> [reps]
set -u
n=$1; u=$2; p=$3; op=$4; reps=${5:-3}
here=$(dirname "$0")
echo "$n  $u.service  :$p  h1=$op"
for i in $(seq 1 "$reps"); do
  ssh -o BatchMode=yes "xilinx@$n" "sudo systemctl stop $u.service"
  if ssh -o BatchMode=yes "xilinx@$n" "ss -ltn | grep -q :$p"; then
    echo "  rep $i: WARNING :$p still bound after stop -- skipped"; continue
  fi
  bind_ms=$(ssh -o BatchMode=yes "xilinx@$n" \
    "s=\$(date +%s%3N); sudo systemctl start $u.service; \
     until ss -ltn | grep -q :$p; do sleep 0.05; done; \
     echo \$(( \$(date +%s%3N) - s ))")
  h0=$(date +%s%3N); deadline=$(( $(date +%s) + 120 )); ok=1
  until python3 "$here/hprobe.py" "$n" "$p" "$op" >/dev/null 2>&1; do
    [ "$(date +%s)" -gt "$deadline" ] && { ok=0; break; }
    sleep 0.1
  done
  if [ "$ok" = 1 ]; then
    echo "  rep $i: endpoint ${bind_ms}ms (node-local)  |  h1 +$(( $(date +%s%3N) - h0 ))ms (from master)"
  else
    echo "  rep $i: endpoint ${bind_ms}ms  |  h1 NEVER ANSWERED within 120s"
  fi
done
