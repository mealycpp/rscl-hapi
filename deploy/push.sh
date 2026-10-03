#!/bin/bash
# THE ONLY channel code takes to a node. referee/ never ships.
set -euo pipefail
NODES="aup1 aup2 khnum-b1 khnum-b2 khnum-b3 khnum-b4 khnum-b5 khnum-b6 khnum-b7 pynq-khnum"
for n in ${1:-$NODES}; do
  echo "== $n"
  rsync -az --delete --exclude 'referee' --exclude '.git' --exclude 'results' \
    "$(dirname "$0")/.." "$n":/tmp/hapi-stage/ && \
  ssh "$n" 'sudo mkdir -p /opt && sudo rsync -a --delete /tmp/hapi-stage/hapi/ /opt/hapi/ && sudo mkdir -p /var/lib/hapi /etc/hapi'
done
