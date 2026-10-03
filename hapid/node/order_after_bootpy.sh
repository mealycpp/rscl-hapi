#!/bin/bash
# Run on a node with U=<role unit>. Orders the role unit after the stock PYNQ
# bootpy.service so the role bitstream is the LAST fabric write at boot.
# Additive (a systemd drop-in); the stock image is not modified. Idempotent.
systemctl cat bootpy.service >/dev/null 2>&1 || { echo "no bootpy -- nothing to order"; exit 0; }
A=" $(systemctl show bootpy.service -p After --value) "
case "$A" in *" multi-user.target "*|*" $U "*) echo "REFUSED: bootpy is ordered after multi-user.target or $U (cycle)"; exit 0;; esac
D=/etc/systemd/system/$U.d; F=$D/hapi-after-bootpy.conf
sudo mkdir -p $D
printf '[Unit]\n# HAPI: stock bootpy.service (/boot/boot.py) loads base.bit at boot.\n# The role bitstream must be the last fabric write, so start after it exits.\nAfter=bootpy.service\n' | sudo tee $F >/dev/null
sudo systemctl daemon-reload
if sudo systemd-analyze verify $U 2>&1 | grep -qi "ordering cycle"; then
  sudo rm -f $F; sudo systemctl daemon-reload; echo "CYCLE detected -- reverted"; exit 1; fi
systemctl show $U -p After --value | tr ' ' '\n' | grep -qx bootpy.service && echo "ordered after bootpy (oneshot => waits for exit)" || echo "NOT ORDERED"
