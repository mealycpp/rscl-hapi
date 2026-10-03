#!/bin/bash
# Refresh sweep: sigstop 5:40, hapi + lease-only, 3 runs/cell, 6.25 s windows; dispatcher refresh 30/60/120 s.
# hapi-probe.timer untouched (stays 60 s).
cd ~/hapi
for R in 30 60 120; do
  OUT=$HOME/hapi/docs/campaigns/2026-10-02-refresh-$R
  [ -e /tmp/matrix.stall ] && { echo "STALL present, not launching $R"; exit 3; }
  echo "$(date -u +%FT%TZ) launch refresh-$R"
  OUT=$OUT REPS=3 N=60 CASES="sigstop" STACKS="hapi lease-only" PHASES="5:40" BOARD=auto \
    TEMPLATE=jobs/examples/window8_tree_all.json LOG=$HOME/flights/vtol_0714_1906.bin RECORDS=60 \
    TYPES=ATT,XKF1,XKF2,BARO,RCIN,RATE SPEED=0.12 LAG=2.4 REFRESH=$R tools/rerun.sh || exit 2
  until grep -q 'MATRIX DONE' "$OUT/matrix.out" 2>/dev/null; do
    [ -e "$OUT/STALL" ] || [ -e /tmp/matrix.stall ] && { echo "STALL at $R"; exit 3; }
    sleep 60
  done
  echo "$(date -u +%FT%TZ) done refresh-$R: $(tail -1 $OUT/matrix.out)"
done
echo "REFRESH SWEEP COMPLETE"
