#!/usr/bin/env bash
# Experiment apparatus -- deliberately NOT part of HAPI and never calls into
# hapid/. Injection and restoration must be independent of the system under
# test: a broken HAPI must not be able to strand a trial.
set -eu
R=$(cd "$(dirname "$0")/.." && pwd)
push() { scp -q "$2" "xilinx@$1:$3.inj"
         ssh -o BatchMode=yes "xilinx@$1" "mv -f $3.inj $3 && sudo systemctl restart $4"
         echo "$1: $(basename "$2") -> $3, restarted $4"; }
B3=/home/xilinx/khnum/deploy/khnum.bit
A2=/home/xilinx/atend/atend/target/release/atend
case "${1:-}" in
  d1)         push khnum-b3 "$R/specimens/2026-09-18/khnum-b3.khnum.bit" $B3 khnum-node.service ;;
  d1-restore) push khnum-b3 "$R/roles/khnum/0.1.0/bitstream/khnum.bit"   $B3 khnum-node.service ;;
  d2)         push aup2 "$R/specimens/2026-09-18/aup2.atend" $A2 atend-worker.service ;;
  d2-restore) push aup2 "$R/roles/aten/0.1.0/worker/atend"   $A2 atend-worker.service ;;
  t3)         u=$(case "$2" in aup*) echo atend-worker;; *) echo khnum-node;; esac)
              ssh -o BatchMode=yes "xilinx@$2" "sudo systemctl kill -s SIGSTOP $u.service"
              echo "$2: SIGSTOP -> $u.service" ;;
  t3-restore) u=$(case "$2" in aup*) echo atend-worker;; *) echo khnum-node;; esac)
              ssh -o BatchMode=yes "xilinx@$2" "sudo systemctl kill -s SIGCONT $u.service"
              echo "$2: SIGCONT -> $u.service" ;;
  *) echo "usage: $0 d1|d1-restore|d2|d2-restore|t3 <node>|t3-restore <node>"; exit 2 ;;
esac
