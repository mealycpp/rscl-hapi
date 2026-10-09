#!/bin/bash
# After-fix rerun (Sep 21): tests first, NAT check on both fault boards, then a short matrix with the two
# responsive-but-wrong cases added, plus the referee sampler. Output: docs/campaigns/2026-09-21-after/
set -e
cd ~/hapi
python3 tests/test_execute_refute.py > /tmp/t1.log 2>&1 && python3 tests/test_wrongproxy.py > /tmp/t2.log 2>&1 && python3 tests/test_policy.py > /tmp/t3.log 2>&1 && python3 tests/test_fresh.py > /tmp/t4.log 2>&1 && python3 tests/test_silent.py > /tmp/t5.log 2>&1 && python3 tests/test_pool.py > /tmp/t6.log 2>&1 && python3 tests/test_checksilent.py > /tmp/t7.log 2>&1 || { echo "TESTS FAILED"; cat /tmp/t1.log /tmp/t2.log /tmp/t3.log /tmp/t4.log /tmp/t5.log /tmp/t6.log /tmp/t7.log | grep -E 'FAIL|Error'; exit 1; }
echo "tests: PASS"
./bin/hapi inject wrong khnum-b6 --check && ./bin/hapi inject wrong khnum-b7 --check || { echo "NAT redirect unavailable on a fault board: run without wrong/wrongsub (CASES env)"; exit 1; }
if pgrep -f tools/matrix.sh >/dev/null; then echo "a matrix is still running: wait for it or touch /tmp/matrix.stop"; exit 1; fi
OUT=${OUT:-$HOME/hapi/docs/campaigns/2026-09-21-after}
if [ -f "$OUT/STALL" ] || [ -f /tmp/matrix.stall ]; then echo "STALL marker present -- read it first:"; cat "$OUT/STALL" /tmp/matrix.stall 2>/dev/null | sort -u; echo "then: rm -f $OUT/STALL /tmp/matrix.stall"; exit 3; fi
rm -f /tmp/matrix.stop
OUT=${OUT:-$HOME/hapi/docs/campaigns/2026-09-21-after}; mkdir -p "$OUT"
export REPS=${REPS:-3} CASES=${CASES:-"clean sigstop bootpy reboot wrong wrongsub"} OUT
nohup tools/matrix.sh > "$OUT/matrix.out" 2>&1 &
sleep 5
nohup python3 tools/refsample.py "$OUT" > "$OUT/refsample.out" 2>&1 &
echo "launched: $REPS reps x ($CASES) x (${STACKS:-hapi naive}) phases=(${PHASES:-none}) N=${N:-15} -> $OUT"
echo "progress: python3 tools/metrics.py $OUT      breakdown: python3 tools/latency_breakdown.py $(date +%s)"
