# HAPI runbook
- Laws: manifest is the only want; deploy/push.sh is the only deploy; referee shares specs, never state.
- unattended-upgrades: HOLD on all nodes during campaigns.

## Coexistence law (HAPI must not disturb production systems)
1. mode: observe is the default. Layer 3 actions refuse to run on a role unless it is
   explicitly mode: enforce, set only for a campaign window on designated nodes.
2. HAPI writes ONLY under /opt/hapi, /var/lib/hapi, /etc/hapi. It opens ~/khnum, ~/atend,
   ~/aten, ~/shepset* READ-ONLY, and never modifies, moves, or deletes them.
3. Services absent from manifest/nile.yaml are invisible to HAPI (SHEPSET, jupyter, wadjet,
   samba keep running untouched). HAPI never enumerates-and-acts; it acts only on named roles.
4. Golden transactions use the service's normal request path (e.g. op:ping, op:stats) --
   side-effect free, identical to production traffic.

## h2 gating (fabric golden transactions are NOT side-effect free)
The fabric golden acquires the service lock, consumes fabric cycles, and increments
production counters (khnum: SERVED/LANEJ via CL.step; aten: batches via run_jobs).
Therefore:
5. h1 (stats/ping) is the ONLY probe permitted in the steady-state loop. It takes no
   lock and touches no counter.
6. h2 runs ONLY (a) once, deliberately, to capture golden constants, or (b) after a
   reconfiguration/recovery event on that role, or (c) inside a declared campaign
   window on designated nodes. Never on a timer, never fleet-wide.
7. Every h2 execution is logged with the counter deltas it caused, so its footprint on
   production telemetry is accounted for rather than hidden.
