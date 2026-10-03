# HAPI — operator guide

HAPI keeps the NILE cluster **honest**: it verifies that every node is actually
what the manifest says it is — fabric personality, software, endpoint,
dependencies, health, membership — and refuses to call a node ready when it
cannot prove it. In `enforce` mode it also repairs. Everything it does is
driven by one file, `manifest/nile.yaml`, and one directory of role packages,
`roles/`.

All commands run on either AUP (both hold the repo and both are eligible
masters). `hapi` is on the PATH.

## Daily

    hapi status      probe every node, print the verdict table
    hapi referee     score all four stacks (A, B, B+, HAPI) against the golden
    hapi jury        who holds mastership, and with how many jurors
    hapi plan        what the reconciler WOULD do -- never acts

### Reading the verdict

    node       role         P   S   E   D   H   M   READY  notes

| col | means | fails when |
|---|---|---|
| P | personality | file hash wrong, OR the kernel's last fabric write is not this role's bitstream |
| S | software | worker hash, unit state, or the interpreter's resolved imports differ from the pin |
| E | endpoint | declared port not bound |
| D | dependencies | a role it depends on is not READY |
| H | health | the golden fails (h2 = a known-answer job through the fabric; h1 = liveness) |
| M | membership | hostname differs from the declared one |

`OK` / `!!` fail / `?` could not determine / `-` not declared for this role.
**`?` is not OK.** A node with any `?` is not READY. Absence of evidence is not
evidence of readiness.

The `notes` column says why. `fabric holds base.bin` means the FPGA has the
wrong image regardless of what is on disk — this is the boot-race fault.

## Repairing

HAPI never loads a fabric on a node it does not own. Every node defaults to
`fabric: shared` because other systems live on these boards. To let HAPI repair
fabric-backed roles, open a **window** on specific nodes:

    hapi window open khnum-b3 khnum-b6     # marks them exclusive, enters enforce, commits
    hapi repair                            # reconciles: load fabric, restart, settle, verify
    hapi window close                      # back to observe, drops exclusives, commits

The git log is the record of every window. `plan` refuses inside a window and
`repair` refuses outside one, so they cannot be confused. Before opening a
window, confirm nothing else is running on those boards:

    ssh xilinx@<node> 'systemctl list-units --type=service --state=running --no-pager'

Repair order is topological — a role is never repaired before what it depends
on. After acting on a node, HAPI waits that role's declared settle budget
before judging it again (15 s aten, 45 s khnum); observation continues
throughout.

### Quarantine

After `retry_budget` failed repairs a node is marked needs-human and HAPI stops
touching it. Persistent across runs. Look at it, fix the cause, then:

    hapi clear khnum-b4

## After a power outage or reboot

Nothing to type. Three minutes after boot, and every five minutes after, each
AUP's timer runs one mastership check: whoever wins a majority of the ten
jurors takes one full evidence round and writes the verdict to its journal.

    journalctl -u hapi-master.service -n 40        # on either AUP

Then `hapi status` to see the cluster. **Expect the boot race** until the
unit ordering is fixed: PYNQ's boot overlay writes `base.bin` ~15 s after
khnum-node writes `khnum.bin`, and khnum-node attaches without loading. Boards
that lost the race show `P !!  fabric holds base.bin`. Repair is a window:

    hapi window open khnum-b1 khnum-b2 khnum-b4 khnum-b5 khnum-b6
    hapi repair
    hapi window close

## If a master dies

The other AUP takes over on its next timer tick once the lease lapses (TTL
420 s, checks every 300 s). Nothing on the workers depends on a master being
alive — killing aup1 stops observation and repair, not service. Verify:

    hapi jury                                      # on the surviving AUP
    ssh xilinx@<any node> 'python3 /opt/hapi/lease.py read'

A master that lost mastership while away sees `!! epoch N -> M: displaced` on
its next run and treats its prior work as stale.

## If the jury cannot reach quorum

Six of ten must answer. Fewer, and **nobody is master** — no split-brain, and
no repair. Observation still runs (it is never gated by the lease). Restore
enough jurors and mastership resumes on the next tick. If the board rail is
down and only the AUPs are up, that is the expected state.

## Adding a node or a role

Node: add it under `nodes:` (addr, class, hostname if it differs), put it in
`control.jury`, install the agent (`/opt/hapi/lease.py`, pinned under
`node_contract`), assign a role under `assignments:`.

Role: `roles/<name>/<version>/role.yaml` — bitstream (file, sha256), worker
(file, sha256, unit, interpreter, imports, env_sha256), endpoint, requires,
settle (measure it: `hapid/probes/settle_measure.sh`), golden h1 and h2.
Artifacts live beside it and are what `repair` deploys. Coordinates a role
does not declare are not-applicable, not failures.

Until `repin` exists, the artifact copy and its hash move by hand and must
move together — the system will catch a stale pin as `S !!`, which is
correct, and annoying.

## Where things are

    manifest/nile.yaml      desired state -- the only source of truth
    roles/                  role packages and their artifacts
    specimens/              field faults archived before repair, replayable
    docs/findings/          what we found, dated, corrected in place
    referee/results/        campaign records (gitignored, bulk)
    /opt/hapi/lease.py      the agent, on every node
    /var/lib/hapi/          per-node HAPI state (lease, epoch, quarantine, loaded.json)
    /tmp/hapi-evidence/     the latest snapshot (wiped on reboot)

## Rules that are not optional

- `mode: observe` is the default. Enforce only inside a window.
- HAPI writes only under /opt/hapi, /var/lib/hapi, /etc/hapi, and its own unit files.
- It never loads a fabric on a `shared` node. No exceptions, no flags.
- The injector (`injector/`) never calls into HAPI. It must be able to restore a trial even if HAPI is broken.
- No pin, citation, or claim enters the repo unverified. That includes ours.
