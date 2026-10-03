#!/bin/bash
# Install/refresh the evidence probe timer on this master host. Idempotent.
set -eu; cd "$(dirname "$0")"
sudo install -m 644 systemd/hapi-probe.service systemd/hapi-probe.timer /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now hapi-probe.timer
systemctl list-timers --all | grep hapi-probe || true
