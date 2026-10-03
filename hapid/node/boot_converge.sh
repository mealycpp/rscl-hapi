#!/bin/bash
# HAPI boot convergence -- node-local oneshot, BACKSTOP. After boot, ensure the
# fabric holds this node's declared bitstream; if not, restart the role unit so
# its own start path loads it. The known competing writer is the stock PYNQ
# bootpy.service (/boot/boot.py loads base.bit); role units are ordered after it
# (hapi-after-bootpy.conf), so this hook should find nothing to do.
# It judges only once the boot has SETTLED -- bootpy has exited and the role unit
# has been active for its settle time -- never at a fixed uptime, which could
# catch a correctly ordered role mid-load. Ceiling: judge anyway at MAX_WAIT.
#   /etc/hapi/role.env: BIT=<declared .bit> UNIT=<role unit> SETTLE=<startup_s>
#   DRY=1: report the decision, act on nothing.
L() { logger -s -t hapi-boot "$*"; }
[ -r /etc/hapi/role.env ] || { L "no /etc/hapi/role.env -- no declared role, nothing to do"; exit 0; }
. /etc/hapi/role.env
[ -n "$BIT" ] && [ -n "$UNIT" ] || { L "role declares no bitstream/unit -- nothing to do"; exit 0; }
SETTLE="${SETTLE:-45}"; MAX_WAIT="${MAX_WAIT:-600}"
up() { cut -d. -f1 /proc/uptime; }
settled() {
  [ "$(systemctl show bootpy.service -p ActiveState --value 2>/dev/null)" = "activating" ] && return 1
  [ "$(systemctl show "$UNIT" -p ActiveState --value)" = "active" ] || return 1
  t=$(systemctl show "$UNIT" -p ActiveEnterTimestampMonotonic --value)
  [ -n "$t" ] && [ "$t" -gt 0 ] || return 1
  now=$(awk '{printf "%d", $1*1000000}' /proc/uptime)
  [ $(( (now - t) / 1000000 )) -ge "$SETTLE" ]
}
while ! settled; do
  [ "$(up)" -ge "$MAX_WAIT" ] && { L "not settled by ${MAX_WAIT}s uptime -- judging anyway"; break; }
  sleep 5
done
want=$(basename "$BIT" .bit).bin
have=$(dmesg 2>/dev/null | grep "fpga_manager fpga0: writing" | tail -1 | sed "s/.*writing \([^ ]*\).*/\1/")
if [ "$have" = "$want" ]; then L "at $(up)s: fabric holds declared $BIT -- nothing to do"; exit 0; fi
if [ -n "$DRY" ]; then L "at $(up)s: DRY RUN -- kernel last wrote '${have:-nothing}', declared '$want'; would restart $UNIT"; exit 0; fi
L "at $(up)s: kernel last wrote '${have:-nothing}', declared '$want' -- restarting $UNIT"
systemctl restart "$UNIT"
