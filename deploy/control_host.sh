#!/bin/bash
# Prepare THIS host to act as a HAPI master: ssh identity for every manifest
# address, host keys pinned by IP. Idempotent. Run on each host in control.masters.
set -u
M=$(dirname "$0")/../manifest/nile.yaml
K=~/.ssh/hapi_control_ed25519
[ -f $K ] || { ssh-keygen -t ed25519 -N "" -C "hapi-control@$(hostname)" -f $K >/dev/null; echo "NEW KEY GENERATED -- authorize it on every node before relying on this host"; }
chmod 600 ~/.ssh/config
for ip in $(grep -oE "addr: *[0-9.]+" "$M" | awk '{print $2}'); do
  ssh-keygen -F "$ip" -f ~/.ssh/known_hosts >/dev/null 2>&1 || ssh-keyscan -T 5 -t ed25519 "$ip" >> ~/.ssh/known_hosts 2>/dev/null
done
echo "control host $(hostname): key $(ssh-keygen -lf $K.pub | cut -d' ' -f2), $(for ip in $(grep -oE "addr: *[0-9.]+" "$M" | awk "{print \$2}"); do ssh-keygen -F $ip -f ~/.ssh/known_hosts >/dev/null 2>&1 && echo x; done | wc -l) hosts pinned"
echo "public key (must be in authorized_keys on every node):"; cat $K.pub
