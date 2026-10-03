#!/bin/bash
# HAPI-COMMONMODE copy of matrix.sh (Oct 3): wrongall runs prove every target NAT-clean instead of restarting a board.
# HAPI overnight fault matrix. REPS x shuffled(CASES x STACKS); one injection per run.
# Board alternates by rep (odd b6, even b7). Before each run: wait for 12/12 READY.
# After each fault run: restore the board (wait for ssh, restart khnum-node, clear quarantine).
# touch /tmp/matrix.stop -> ends after the current run.   DRY=1 -> print the plan only.
# HAPI-STALL (Sep 23): a failed precondition or a failed run is a DECISION, not a warning. The matrix writes
#   $OUT/STALL (+ /tmp/matrix.stall) with board/reason/not-ready nodes, leaves the cluster as it is (services
#   stopped, nothing restarted) for diagnosis, and exits 3. rerun.sh refuses to launch while a STALL exists.
HAPI=$HOME/hapi/bin/hapi
REPS=${REPS:-20}; N=${N:-15}; RATE=${RATE:-0.2}
CASES=${CASES:-"clean sigstop bootpy reboot"}; STACKS=${STACKS:-"hapi naive"}
TEMPLATE=${TEMPLATE:-}   # e.g. jobs/examples/window8_tree_long.json (HAPI-LONGTREE); default = campaign.py default (window8_tree)
LOG=${LOG:-}; RECORDS=${RECORDS:-20}; SPEED=${SPEED:-1.0}; TYPES=${TYPES:-}; LAG=${LAG:-}   # HAPI-FLIGHTLOG: LOG=path.bin -> every campaign replays it as the workload
REFRESH=${REFRESH:-60}   # HAPI-SWEEP: evidence refresh period passed to every campaign (F4: run the matrix once per value)
PHASES=${PHASES:-}      # HAPI-PHASE: e.g. "5:40 30:10 55:40" -> each case x stack also runs once per phase (T1:DUR after the refresh)
OUT=${OUT:-$HOME/hapi/docs/campaigns/2026-09-20-matrix}; mkdir -p "$OUT"; P="$OUT/progress.jsonl"
SSHO="-o BatchMode=yes -o ConnectTimeout=5"
ST="$OUT/status.last"
run=0
stall()   { m="{\"t\":$(date +%s),\"run\":$run,\"stall\":true,\"board\":\"$1\",\"reason\":\"$2\",\"not_ready\":\"$3\"}"
            echo "$m" >> "$P"; echo "$m" > "$OUT/STALL"; cp "$OUT/STALL" /tmp/matrix.stall
            echo "MATRIX STALL after $run runs: $2 ($1) not_ready=[$3] -- cluster left as is; see $OUT/STALL"; exit 3; }
status()  { $HAPI status > "$ST" 2>/dev/null; }                      # one probe per call, kept on disk
ready()   { grep -cE ' READY *$' "$ST"; }                            # same READY test as before
notready(){ awk 'NF && $1!="node" && $1!="HAPI" && $0 !~ /^(P=|fabric|control)/ && $0 !~ / READY *$/ {print $1}' "$ST" | tr "\n" " " | sed "s/ *$//"; }
gate()    { for i in $(seq 1 30); do status; [ "$(ready)" = "12" ] && return 0; sleep 30; done; return 1; }
restore() { local i ok=0                                                # returns 1 on ssh timeout or restart failure; outcome recorded
            for i in $(seq 1 60); do timeout 8 ssh $SSHO xilinx@$1 true 2>/dev/null && { ok=1; break; }; sleep 10; done
            if [ $ok = 0 ]; then echo "{\"t\":$(date +%s),\"run\":$run,\"restore\":\"ssh-timeout\",\"board\":\"$1\",\"tries\":60}" >> "$P"; return 1; fi
            if ! timeout 90 ssh $SSHO xilinx@$1 'sudo systemctl restart khnum-node' >/dev/null 2>&1; then
              echo "{\"t\":$(date +%s),\"run\":$run,\"restore\":\"restart-failed\",\"board\":\"$1\",\"tries\":$i}" >> "$P"; return 1; fi
            $HAPI clear $1 >/dev/null 2>&1
            echo "{\"t\":$(date +%s),\"run\":$run,\"restore\":\"ok\",\"board\":\"$1\",\"tries\":$i}" >> "$P"; return 0; }
natclean(){ NATLEFT=""; local n r                                   # HAPI-COMMONMODE: no NAT redirect may outlive a wrongall run
            for n in ${NATHOSTS:-${TARGETS//,/ }}; do                 # NATHOSTS: the ssh hosts behind the targets
              r=$(timeout 20 ssh $SSHO xilinx@$n 'sudo iptables-legacy -t nat -S PREROUTING 2>/dev/null; sudo iptables -t nat -S PREROUTING 2>/dev/null; sudo nft list table ip hapi_inj 2>/dev/null; echo NATCHECK_OK' 2>/dev/null)
              echo "$r" | grep -q NATCHECK_OK || { NATLEFT="$NATLEFT $n(ssh)"; continue; }
              echo "$r" | grep -qi "redirect" && NATLEFT="$NATLEFT $n"
            done
            echo "{\"t\":$(date +%s),\"run\":$run,\"natcheck\":\"$([ -z "$NATLEFT" ] && echo clean || echo left)\",\"left\":\"$NATLEFT\"}" >> "$P"; [ -z "$NATLEFT" ]; }
[ "$1" = "--natcheck" ] && { P=/dev/null; natclean; echo "natcheck: ${NATLEFT:-clean}"; exit 0; }
if [ -z "$DRY" ]; then
  [ -f "$OUT/STALL" ] || [ -f /tmp/matrix.stall ] && { echo "STALL marker present ($OUT/STALL or /tmp/matrix.stall): read it, then delete it to relaunch"; exit 3; }
  echo "{\"t\":$(date +%s),\"start\":true,\"reps\":$REPS,\"n\":$N,\"rate\":$RATE,\"cases\":\"$CASES\",\"stacks\":\"$STACKS\"}" >> "$P"
  sudo systemctl stop hapi-producer hapi-stream
fi
for rep in $(seq 1 $REPS); do
  if [ -n "$BOARD" ]; then board=$BOARD; elif [ $((rep % 2)) -eq 1 ]; then board=khnum-b6; else board=khnum-b7; fi   # BOARD=auto: inject where the work is (campaign picks)
  for combo in $(for c in $CASES; do for s in $STACKS; do
        case $c in sigstop|wrong|wrongsub|wrongall) for p in ${PHASES:-none}; do echo "$c|$s|$p"; done;; *) echo "$c|$s|none";; esac; done; done | shuf); do
    [ -f /tmp/matrix.stop ] && { echo "stop file: ending after $run runs"; break 2; }
    cs=${combo%%|*}; rest=${combo#*|}; st=${rest%%|*}; ph=${rest##*|}; run=$((run+1))
    pha=""; [ "$ph" != "none" ] && pha="--phase $ph"
    if [ -n "$DRY" ]; then echo "run $run  rep $rep  $cs  $st  $board  ${pha:-}"; continue; fi
    log="$OUT/run$(printf %03d $run)-$cs-$st-$board.log"
    gate || stall "$board" "gate: not 12/12 READY ($(ready)/12) after 30 tries" "$(notready)"
    pkill -INT -f "stream.py /tmp/campaign_S.json" 2>/dev/null; pkill -INT -f "naive.py /tmp/campaign_S.json" 2>/dev/null
    pkill -f "hapid/produce.py" 2>/dev/null; sleep 2
    pgrep -f "stream.py /tmp/campaign_S.json|naive.py /tmp/campaign_S.json" >/dev/null && stall "$board" "stale dispatcher still alive after SIGINT (would duplicate windows)" ""
    t0=$(date +%s)
    timeout 2700 $HAPI campaign $cs $st $N --rate $RATE --board $board ${TARGETS:+--targets $TARGETS} --refresh $REFRESH ${TEMPLATE:+--template $HOME/hapi/$TEMPLATE} ${LOG:+--log $LOG --records $RECORDS --speed $SPEED} ${TYPES:+--types $TYPES} ${LAG:+--lag $LAG} $pha > "$log" 2>&1; rc=$?
    sudo systemctl stop hapi-producer hapi-stream
    tb=$board; [ "$board" = "auto" ] && tb=$(grep -oE "BOARD auto -> [a-z0-9-]+" "$log" | tail -1 | awk '{print $4}'); tb=${tb:-$board}   # the board actually faulted
    s=$(grep -oE 'CAMPAIGN (DONE|FAILED rc=[0-9]+): .*' "$log" | tail -1 | sed -E 's/^CAMPAIGN (DONE|FAILED rc=[0-9]+): //')
    python3 -c 'import json,sys; json.loads(sys.argv[1])' "${s:-null}" 2>/dev/null || s=null
    echo "{\"t\":$t0,\"run\":$run,\"rep\":$rep,\"case\":\"$cs\",\"stack\":\"$st\",\"board\":\"$tb\",\"rc\":$rc,\"dur\":$(( $(date +%s) - t0 )),\"phase\":\"$ph\",\"refresh\":$REFRESH,\"summary\":${s:-null}}" >> "$P"
    [ "$cs" = "wrongall" ] && { natclean || stall "$tb" "proxy redirect left after wrongall on:$NATLEFT" ""; }   # HAPI-COMMONMODE: no restart, prove every target clean
    [ "$cs" != "wrongall" ] && [ "$cs" != "clean" ] && [ "$tb" != "auto" ] && { restore $tb || stall "$tb" "restore failed after $cs (see restore record)" ""; }
    [ $rc -eq 124 ] && stall "$tb" "campaign timed out (2700 s) during $cs/$st" ""
    [ $rc -ne 0 ]   && stall "$tb" "campaign rc=$rc during $cs/$st (4 inject failed, 5 dispatcher died/drain timeout, 6 grade failed, 7 no stream id)" ""
    [ "$s" = "null" ] && stall "$tb" "no parsable summary from $cs/$st" ""
  done
done
if [ -z "$DRY" ]; then gate; sudo systemctl start hapi-stream hapi-producer; fi
echo "MATRIX DONE: $run runs"
