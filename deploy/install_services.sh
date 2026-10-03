#!/bin/bash
# Install/refresh HAPI's continuous services on this master host. Idempotent.
set -eu; cd "$(dirname "$0")"
pkill -f "hapid/ingest.py serve" 2>/dev/null || true
if [ "${1:-}" = "door" ]; then   # standby host: door + console + audit, no dispatcher
  sudo install -m 644 systemd/hapi-ingest.service systemd/hapi-audit.service systemd/hapi-audit.timer /etc/systemd/system/
  sudo systemctl daemon-reload && sudo systemctl enable --now hapi-ingest.service hapi-audit.timer; sleep 3
  systemctl --no-pager --lines=0 status hapi-ingest.service | grep -E 'hapi-|Active'; exit 0
fi
sudo install -m 644 systemd/hapi-ingest.service systemd/hapi-stream.service systemd/hapi-producer.service systemd/hapi-audit.service systemd/hapi-audit.timer /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now hapi-ingest.service hapi-stream.service hapi-producer.service hapi-audit.timer
sleep 3; systemctl --no-pager --lines=0 status hapi-ingest.service hapi-stream.service hapi-producer.service | grep -E 'hapi-|Active'
