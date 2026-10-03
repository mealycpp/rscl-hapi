<p align="center">
  <img src="docs/img/banner.svg" alt="HAPI — Holistic Assurance of Platform Integrity" width="100%">
</p>

<p align="center">
  <img alt="NG-RES 2027: submitted" src="https://img.shields.io/badge/NG--RES%202027-submitted-c9a227?style=for-the-badge&labelColor=0b1a33">
  <img alt="Python: 3" src="https://img.shields.io/badge/Python-3-c9a227?style=for-the-badge&labelColor=0b1a33">
  <img alt="platform: AUP-ZU3 + PYNQ-Z2" src="https://img.shields.io/badge/platform-AUP--ZU3%20%2B%20PYNQ--Z2-1f4e79?style=for-the-badge&labelColor=0b1a33">
  <img alt="status: research code" src="https://img.shields.io/badge/status-research%20code-1f4e79?style=for-the-badge&labelColor=0b1a33">
</p>

> A readiness verdict is an observation with a validity horizon. HAPI treats it as one: readiness only selects
> candidates, every stage of work is authorized immediately before it runs, and every result is checked before it is accepted.

## What HAPI does

A cluster scheduler reads a node's readiness, an observation taken earlier, and dispatches work to it later. In between,
the node can stop serving, change its hardware personality, or answer wrongly while still reachable, and every
periodically sampled readiness mechanism keeps reporting it ready until its next look. HAPI is the run-time system of
the RSCL heterogeneous FPGA cluster, and it closes that gap at the point of use:

| Stage | What it does | What it catches |
|---|---|---|
| **Evidence** | Seven coordinates per node — **P** personality, **S** service, **E** endpoint, **D** dependencies, **H** health, **M** membership, **C** control — proven from records stamped at receipt, three-valued, with a 120 s shelf life | identity faults: wrong fabric, wrong software, dead endpoints |
| **Lease + challenge** | A slot lease on the board, issued with a fresh, lane-addressed challenge checked against a software twin on the dispatcher | function faults the challenge input exercises, refused before the stage runs |
| **Result check** | The stage result is recomputed on a second board; a disagreement is arbitrated by the twin | everything that went wrong between the challenge and the result |
| **Refutation memory** | A node that fails is out until evidence stamped after its refutation proves all seven coordinates; a silent board is confirmed with its own operating system | repeat failures, silent boards |

## Results (NG-RES 2027 submission)

| Measured | Result |
|---|---|
| Dispatch on readiness alone, responsive-but-wrong node | wrong attestation accepted in **83 %** of exposed windows |
| With the result check, one faulty board | **0 of 247** accepted wrong |
| Every R2 node wrong alike (common-mode) | the check passes **110 of 110** wrong; the lease-time challenge refuses **112 of 112** |
| False-ready exposure against an independent referee | **9.6×** below unit state, **2.4×** below an exec probe |
| Price | one to three worker requests per stage; on the dispatcher's request path, not in the fabric |

Every zero is reported with its denominator and Wilson bound, every outcome is graded by an offline oracle that recomputes
each result from the raw ledger, and the predictions for each campaign were written before it ran.

## Platform

| Role | Nodes | Function |
|---|---|---|
| R1 | 2 × AMD AUP-ZU3 (Zynq UltraScale+) | four-lane SHAKE-256; dispatcher and standby master |
| R2 | 8 × PYNQ-Z2 (Zynq-7000) + 2 software nodes | twenty-lane Ascon-CXOF128 |

Workload: attestation of a real flight log — Merkle tree over 112 chunks per window, signed by the master — under a
15 s firm deadline.

## How HAPI maps onto the cluster

<p align="center"><img src="docs/img/hapi-mapping.svg" alt="HAPI on two AUP-ZU3 masters and eight PYNQ-Z2 boards" width="100%"></p>

## One window, every stage authorized at the point of use

<p align="center"><img src="docs/img/hapi-window.svg" alt="One attestation window through HAPI" width="100%"></p>

## Bring HAPI up on your own boards

HAPI drives boards it does not own: it needs SSH to each node, a systemd worker per role, and a manifest that says what
each node is supposed to be. The steps below are the ones used on the RSCL cluster.

| # | Step | Command | What happens |
|---|---|---|---|
| 1 | Describe the cluster | `cp manifest/nile.example.yaml manifest/nile.yaml` | list every node (address, board class, `role@version`) and the masters under `control` |
| 2 | Prepare each master | `deploy/control_host.sh` | creates the control SSH key and pins every node's host key; add the printed public key to `authorized_keys` on every node |
| 3 | Ship the code | `deploy/push.sh` | rsyncs the repo to `/opt/hapi` on every node (edit its node list first); the referee never ships |
| 4 | Admit each board | `hapi node enroll <name> <addr> <role@version>` | installs the role package, probes it, runs conformance, and only then commits it |
| 5 | Start the evidence | `deploy/install_probe_timer.sh` | every 60 s the master records **P S E D H M C** for every node |
| 6 | Start the services | `deploy/install_services.sh` (master) · `deploy/install_services.sh door` (standby) | door, window stream, producer and audit on the master; door and audit on the standby |
| 7 | Check it | `hapi status` · `hapi place jobs/examples/window8_tree.json` | the verdict table; where a window would run, with every rejected cut explained |
| 8 | Run one window | `hapi submit jobs/examples/window8_tree.json` | place, lease, challenge, run, check, record: one window with its proof |
| 9 | Run a workload | `hapi flightlog LOG.bin --dry` · `hapi produce …` | validate a flight log, then push windows through the door |
| 10 | Audit | `hapi audit random` · `hapi blackbox info` | re-derive a finished window on boards of the auditor's choosing; read the day's black box |

### What a healthy cluster looks like

`hapi status` on the RSCL cluster, 3 October 2026:

```text
HAPI Layer 2 -- verdict map   mode=observe   (observe: reports only, never acts)

node         role          P   S   E   D   H   M   C    READY  notes
aup1         aten@0.2.0    OK  OK  OK  OK  OK  OK  OK   READY
aup2         aten@0.2.0    OK  OK  OK  OK  OK  OK  OK   READY
khnum-b1     khnum@0.1.0   OK  OK  OK  OK  OK  OK   -   READY
khnum-b2     khnum@0.1.0   OK  OK  OK  OK  OK  OK   -   READY
khnum-b3     khnum@0.1.0   OK  OK  OK  OK  OK  OK   -   READY
khnum-b4     khnum@0.1.0   OK  OK  OK  OK  OK  OK   -   READY
khnum-b5     khnum@0.1.0   OK  OK  OK  OK  OK  OK   -   READY
khnum-b6     khnum@0.1.0   OK  OK  OK  OK  OK  OK   -   READY
khnum-b7     khnum@0.1.0   OK  OK  OK  OK  OK  OK   -   READY
pynq-khnum   khnum@0.1.0   OK  OK  OK  OK  OK  OK   -   READY
soc-a        soft@0.1.0    OK  OK  OK  OK  OK  OK   -   READY
soc-b        soft@0.1.0    OK  OK  OK  OK  OK  OK   -   READY

P=personality S=service E=endpoint D=deps H=health M=membership C=control   OK / !! fail / ? undeterminable
fabric identity attested on all 12 nodes by the kernel's last-write record (name-level; build-ID register pending)
control: 2/2 master hosts eligible to take over (aup1:ok, aup2:ok)
```

How to read it:

- **One row per node, one column per coordinate.** A node is `READY` only when every coordinate it carries is `OK`; a single `!!` (fails) or `?` (cannot be determined) makes it not ready.
- **`C` (control) applies to the masters only**, so the boards show `-`. Both masters being `ok` means either can take over.
- **`P` reads the kernel's record of the last fabric write**, so it names the personality but does not yet prove the bits; a build-ID register in the designs will close that.
- **`mode=observe`** means HAPI only reports. Repair needs an explicit `hapi window open`.
- **READY here is a candidate list, not a permission.** Every stage still has to pass its own lease, challenge and check before its result is accepted.

### Add your own accelerator

A role is a package under `roles/<name>/<version>/role.yaml` (start from `roles/soft/0.1.0/role.yaml`):

- **worker:** the worker file, its SHA-256 pin, its systemd unit and interpreter;
- **endpoint:** the port and protocol the worker answers on;
- **golden:** a known-answer request (`h2`) that the refresh issues every 60 s;
- **install:** the files and unit that `hapi node enroll` puts on the board.

The lease-time challenge needs a software twin of the role's function on the dispatcher, so that a fresh random input
can be checked; HAPI's twins today are SHAKE-256 and Ascon-CXOF128.

## Repository layout

| Path | Contents |
|---|---|
| `hapid/` | the run-time: evidence, placement, lease, execute, refutation, ledger |
| `bin/hapi` | operator CLI (`status`, `referee`, `campaign`, `inject`, …) |
| `roles/` | role packages: pinned worker hashes, endpoints, known-answer goldens |
| `manifest/nile.example.yaml` | cluster manifest template (copy to `manifest/nile.yaml`, fill in addresses) |
| `referee/`, `injector/` | the independent referee and the fault injectors |
| `tools/` | campaign matrix, sweeps, oracle grading, metrics |
| `tests/` | unit and regression tests |
| `docs/OPERATOR.md` | operator guide |

## Quick start

```bash
cp manifest/nile.example.yaml manifest/nile.yaml   # fill in node addresses
hapi status                                         # verdict table for every node
hapi referee                                        # score the four readiness stacks against the golden
```

Campaigns run through `tools/matrix.sh` and are graded with `tools/grade_policy.py`; see `docs/OPERATOR.md`.

## Command reference

`hapi` is on the PATH of both masters. Commands marked ⚠ change the cluster or inject faults; run them only when that is the point.

**Observe** (read-only)

| Command | What it shows |
|---|---|
| `hapi status` | probe every node and print the verdict table (P S E D H M C per node) |
| `hapi referee` | score the four readiness stacks (A, B, B+, HAPI) against the referee's own challenge |
| `hapi jury` | who holds mastership, and with how many jurors |
| `hapi plan` | what the reconciler *would* do; never acts |
| `hapi profiles` | what the ledger knows per node: streak, measured latencies |

**Jobs and windows**

| Command | What it does |
|---|---|
| `hapi job check J.json` | validate a job spec (functions, graph, limits); runs nothing |
| `hapi place J.json` | decide where a job would run, with every rejected cut explained; runs nothing |
| `hapi submit J.json` | place, lease, challenge, run, check, record: one job with its proof |
| `hapi stream S.json` | feed copies of a template job through submit; every outcome accounted for |
| `hapi ingest serve \| push J.json [--wait] \| status ID` | the front door: producers push jobs, the stream drains them |
| `hapi produce J.json --n N [--rate R]` | an external producer pushing windows through the door |
| `hapi flightlog LOG.bin [--records K] [--speed S] [--dry]` | replay an ArduPilot log as attestation windows |

**Evidence and audit** (read-only)

| Command | What it gives |
|---|---|
| `hapi report [stream\|latest]` | one CSV row per window plus a JSON summary |
| `hapi audit <job>\|random\|sample [K]\|log [N]` | re-derive every claim of a finished window on boards of the auditor's choosing |
| `hapi blackbox csv [MSG] \| info` | the day's black box (`.hapi`, DataFlash layout; opens in MAVExplorer or Mission Planner) |
| `hapi grade <stream>` | score a finished stream; counts answers that were wrong |
| `hapi compare <A> <B>` | compare two campaign runs |

**Membership and repair** ⚠

| Command | What it does |
|---|---|
| `hapi node enroll <name> <addr> <role@ver>` | admit a node: install, probe, conformance, then commit |
| `hapi node retire <name>` | remove a node cleanly |
| `hapi window open N…` · `hapi window close` | declare nodes fabric-exclusive and enter enforce; leave it |
| `hapi repair` | run the reconciler for real (needs an open window) |
| `hapi clear N…` | lift a node's quarantine |
| `hapi reboot N` | reboot a node, wait, show the boot hook's decision and the verdict |
| `hapi repin agent` · `hapi repin role R@V K [--yes]` | redeploy and pin the lease agent; move a role artefact's pin |

**Experiments** ⚠

| Command | What it does |
|---|---|
| `hapi naive S.json` | the naive baseline: same door, no readiness, no check |
| `hapi inject <action> [--dry]` | inject one fault (`sigstop`, `wrong`, `bootpy`, `reboot`) on an allowed node |
| `hapi campaign <case> <policy> <N> [--phase T1:DUR]` | one controlled-interval run of a fault case against one policy |
| `tools/matrix.sh` | a full campaign matrix (cases × policies × repetitions), graded by `tools/grade_policy.py` |

## Status

Research code of the Reconfigurable Space Computing Lab. Private; license to be announced.

---

<p align="center">
  <img src="docs/img/rscl-logo.png" alt="RSCL — Reconfigurable Space Computing Lab" height="120"><br>
  <b>Reconfigurable Space Computing Lab (RSCL)</b><br>
  Cal Poly Pomona
</p>

<p align="center"><sub>SUPPORTED BY</sub></p>
<p align="center">
  <img src="docs/img/sponsor-afrl.png" alt="Air Force Research Laboratory" height="56">&nbsp;&nbsp;&nbsp;
  <img src="docs/img/sponsor-dod.png" alt="U.S. Department of Defense" height="56">&nbsp;&nbsp;&nbsp;
  <img src="docs/img/sponsor-neec.png" alt="Naval Engineering Education Consortium" height="56">&nbsp;&nbsp;&nbsp;
  <img src="docs/img/sponsor-onr.png" alt="Office of Naval Research" height="56">&nbsp;&nbsp;&nbsp;
</p>

