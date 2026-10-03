#!/bin/bash
# NG-RES load sweep: clean, hapi + lease-only, 3 runs/point, 60 windows, deadline 15 s. Knee-run form.
cd ~/hapi
for pt in "3.75 0.2 4" "4.50 0.1667 3.333" "5.00 0.15 3.0" "5.50 0.1364 2.727" "6.25 0.12 2.4" "7.50 0.1 2.0"; do
  set -- $pt; P=$1; S=$2; L=$3; OUT=$HOME/hapi/docs/campaigns/2026-10-02-sweep-$P
  [ -e /tmp/matrix.stall ] && { echo "STALL present, not launching $P"; exit 3; }
  echo "$(date -u +%FT%TZ) launch sweep-$P SPEED=$S LAG=$L"
  OUT=$OUT REPS=3 N=60 CASES="clean" STACKS="hapi lease-only" PHASES="" BOARD=auto \
    TEMPLATE=jobs/examples/window8_tree_all.json LOG=$HOME/flights/vtol_0714_1906.bin RECORDS=60 \
    TYPES=ATT,XKF1,XKF2,BARO,RCIN,RATE SPEED=$S LAG=$L tools/rerun.sh
  until grep -q 'MATRIX DONE' "$OUT/matrix.out" 2>/dev/null; do
    [ -e "$OUT/STALL" ] || [ -e /tmp/matrix.stall ] && { echo "STALL at $P"; exit 3; }
    sleep 60
  done
  echo "$(date -u +%FT%TZ) done sweep-$P: $(tail -1 $OUT/matrix.out)"
done
echo "SWEEP COMPLETE"
