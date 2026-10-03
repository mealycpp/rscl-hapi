#!/bin/bash
# switch THIS AUP's aten personality: 0.2.0 (HAPI unit, lane 3 quarantined) | 0.1.0 (original atend-worker.service). Reversible.
set -eu; cd "$(dirname "$0")"; V="${1:-0.2.0}"
sudo install -m 644 systemd/hapi-aten-worker.service /etc/systemd/system/ && sudo systemctl daemon-reload
if [ "$V" = "0.2.0" ]; then sudo systemctl disable --now atend-worker.service; sudo systemctl enable --now hapi-aten-worker.service
else sudo systemctl disable --now hapi-aten-worker.service; sudo systemctl enable --now atend-worker.service; fi
for i in $(seq 1 60); do ss -tln | grep -q ':9201 ' && break; sleep 1; done
systemctl --no-pager --lines=0 status atend-worker.service hapi-aten-worker.service 2>/dev/null | grep -E 'hapi-aten|atend-worker|Active'
