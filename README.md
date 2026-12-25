<p align="center">
  <img src="docs/readme/banner.svg" alt="HAPI: Holistic Assurance of Platform Integrity" width="100%">
</p>

<p align="center"><a href="https://github.com/mealycpp"><img src="docs/brand/rscl.png" alt="RSCL seal" width="210"></a></p>

<p align="center">
  <img alt="Paper" src="https://img.shields.io/badge/paper-NG--RES%202027%20%C2%B7%20accepted-d9b24a?style=for-the-badge&labelColor=0b1a33">
  <img alt="Cluster" src="https://img.shields.io/badge/cluster-12%20nodes%20%C2%B7%20NILE--A2P8-2f81f7?style=for-the-badge&labelColor=0b1a33">
  <img alt="Roles" src="https://img.shields.io/badge/roles-SHAKE--256%20%C2%B7%20Ascon--CXOF128-00b894?style=for-the-badge&labelColor=0b1a33">
  <img alt="Code" src="https://img.shields.io/badge/python-on%20the%20masters-f47230?style=for-the-badge&labelColor=0b1a33&logo=python&logoColor=white">
</p>

# HAPI

HAPI is the run-time system of the NILE-A2P8 FPGA cluster (defined [below](#the-cluster-nile-a2p8)). It verifies that every node is what the manifest says it is, and it refuses to call a node ready when it cannot prove it. A scheduler normally reads a node's readiness, an observation taken earlier, and uses it later as permission to dispatch. HAPI moves that permission to the point of use: sampled readiness only selects candidates, and every stage is authorized just before it runs and accepted only after its result is checked.

> [!IMPORTANT]
> Five boards on this cluster served the vendor's base image for 7.6 days while three conventional readiness stacks reported all five ready. HAPI exists because of that week.

**Contents** · [The cluster](#the-cluster-nile-a2p8) · [How it works](#how-it-works) · [Results](#results) · [Operator guide](#operator-guide) · [Repository layout](#repository-layout) · [Rules](#rules-that-are-not-optional) · [Paper](#paper) · [Acknowledgments](#acknowledgments)

---

## The cluster: NILE-A2P8

NILE-A2P8 is the lab's heterogeneous edge cluster. The name gives its hardware: **A2** for two AMD AUP-ZU3 boards and **P8** for eight AMD PYNQ-Z2 boards, on one gigabit Ethernet switch. Two software nodes complete the twelve that HAPI manages.

| Nodes | Board | Role | What it serves |
|---|---|---|---|
| `aup1`, `aup2` | AUP-ZU3 (Zynq UltraScale+) | `aten` (R1 in the paper) | four-lane SHAKE-256 accelerator; both are masters, one dispatching and one standing by |
| `khnum-b1` … `khnum-b7`, `pynq-khnum` | PYNQ-Z2 (Zynq-7000) | `khnum` (R2 in the paper) | twenty-lane Ascon-CXOF128 accelerator |
| `soc-a`, `soc-b` | processor only | `soft` | the R2 function in software, no fabric |

---

## How it works

<p align="center">
  <img src="docs/readme/architecture.png" alt="HAPI architecture: evidence above the authorization boundary selects, use below it authorizes" width="92%">
</p>

Everything above the red line is evidence. A tick every 60 s turns it into candidates. Everything below the line is authority, made and withdrawn at use.

### One stage, start to finish

```mermaid
sequenceDiagram
    autonumber
    participant D as Dispatcher
    participant T as Twin (reference code)
    participant N as Node (executor)
    participant C as Second board (checker)
    D->>N: lease the lanes (ssh)
    D->>N: fresh challenge on the same lanes (tcp)
    N-->>D: challenge answer
    D->>T: compare with the twin's answer
    alt wrong, refused or timed out
        D--xN: refute the node, re-place the stage
    else lease granted and challenge correct
        D->>N: run the stage
        N-->>D: result y
        D->>C: recompute the result
        C-->>D: result y'
        alt y differs from y'
            D->>T: the twin decides
            D--xN: refute whichever node disagrees with the twin
        else y equals y'
            D->>D: accept, record every stamp in the ledger
        end
    end
```

### The life of a node

```mermaid
stateDiagram-v2
    direction LR
    [*] --> Undeterminable
    Undeterminable --> Candidate: tick proves P S E D H M C
    Candidate --> Authorized: lease granted and challenge correct
    Authorized --> Candidate: stage accepted
    Candidate --> Refuted: wrong challenge or timeout
    Authorized --> Refuted: failed run, mismatch or timeout
    Refuted --> Candidate: evidence newer than the refutation
    Candidate --> Undeterminable: record older than 120 s

    classDef good fill:#0d5f4c,stroke:#00b894,color:#ffffff
    classDef bad fill:#6b1f1f,stroke:#ec4647,color:#ffffff
    classDef wait fill:#5a4706,stroke:#f2a600,color:#ffffff
    classDef auth fill:#123f73,stroke:#2f81f7,color:#ffffff
    class Candidate good
    class Authorized auth
    class Refuted bad
    class Undeterminable wait
```

A refuted node returns only at a tick, and only on evidence stamped after its refutation. That is a readiness claim, not a repair claim: a fault the tick cannot exercise is caught again at the next use.

### The seven coordinates

Readiness is the conjunction of seven coordinates. Each is proven from the evidence record, never assumed.

| | Coordinate | Fails when |
|:-:|---|---|
| 🟨 **P** | personality | the kernel's last fabric write is not this role's bitstream, or the bitstream file's hash differs from the pin |
| 🟦 **S** | service | unit inactive, or the worker or environment hash differs from the pin |
| 🟦 **E** | endpoint | the role's port is not bound |
| 🟦 **D** | dependencies | a node its manifest entry depends on is not ready |
| 🟩 **H** | health | the pinned known-answer request is wrong or unanswered at the tick |
| 🟦 **M** | membership | the reported hostname differs from the manifest |
| 🟪 **C** | control | masters only: reaches no working node, or fewer than 6 of 10 jurors answer its lease read |

`OK` proven · `!!` failed · `?` could not be determined · `-` not declared for this role.
A node with any `?` is **not ready**. Absence of evidence is not evidence of readiness.
The placer reads P to M; for a software node it reads only S, E and M.

---

## Results

The paper's ablation runs six policies under four injected faults. Five are one program with steps switched off; the sixth, naive, is a plain round-robin dispatcher. An offline oracle regrades every hash and tree result (a signature has no software reference).

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/readme/ablation-dark.png">
    <img src="docs/readme/ablation-light.png" alt="Three bar charts: wrong attestations accepted with one faulty board, windows missed with a stopped worker, and wrong attestations accepted when all ten R2 nodes are wrong alike" width="100%">
  </picture>
</p>

| Finding | Evidence |
|---|---|
| **Readiness is not execution authority.** | Dispatch on readiness alone accepted the wrong attestation in 92 of 98 windows. |
| **The challenge and the check cover different intervals.** | The challenge alone still let 4 of 203 through, each after a challenge that passed. With the check: 0 of 599. |
| **Recovery follows evidence, not time.** | Without refutation memory a silent board costs every window that meets it: 42 to 61 % missed. |
| **Replication does not catch a role that is wrong alike.** | With all ten R2 nodes corrupted the same way, the check accepted all 110 windows. The challenge accepted 0 of 112. |

<table>
<tr>
<td width="50%">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/readme/referee-dark.png">
    <img src="docs/readme/referee-light.png" alt="False-ready exposure in node-seconds for four readiness stacks: unit state 3,457; port probe 1,052; exec probe (status request) 872; HAPI 361" width="100%">
  </picture>
</td>
<td width="50%">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/readme/rate-dark.png">
    <img src="docs/readme/rate-light.png" alt="Windows on time out of 60 as the arrival period shrinks: HAPI 54, 54, 41; lease-only 60, 58, 57" width="100%">
  </picture>
</td>
</tr>
<tr>
<td><sub>The referee issues its own fresh challenge every 30 s. These numbers measure agreement with that challenge, not with an injection record.</sub></td>
<td><sub>The price. HAPI spends up to three worker requests per stage and delivers 99.4 % of no-fault windows on time at the application's 3.75 s period.</sub></td>
</tr>
</table>

---

## Operator guide

All commands run on either AUP. Both hold the repo and both are eligible masters. `hapi` is on the PATH, and the console is served on port `7811` of the active master.

### Daily

| Command | What it does |
|---|---|
| `hapi status` | probe every node and print the verdict table |
| `hapi referee` | score all four stacks (A, B, B+, HAPI) against the golden |
| `hapi jury` | who holds mastership, and with how many jurors |
| `hapi plan` | what the reconciler **would** do; never acts |

An example verdict table:

```text
node         role          P   S   E   D   H   M   C    READY  notes
aup1         aten@0.2.0    OK  OK  OK  OK  OK  OK  OK   READY
khnum-b3     khnum@0.1.0   !!  OK  OK  OK  OK  OK   -   no     fabric holds base.bin
soc-a        soft@0.1.0    OK  OK  OK  OK  OK  OK   -   READY
```

The notes column says why. `fabric holds base.bin` means the FPGA has the wrong image whatever is on disk. This is the boot-race fault.

### Repairing

HAPI never loads a fabric on a node it does not own. Every node defaults to `fabric: shared`, because other systems live on these boards. To let HAPI repair fabric-backed roles, open a window on specific nodes.

```mermaid
flowchart LR
    O["hapi window open<br/>khnum-b3 khnum-b6"]:::open --> R["hapi repair<br/>load, restart, settle, verify"]:::act --> C["hapi window close<br/>back to observe"]:::close
    classDef open fill:#5a4706,stroke:#f2a600,color:#ffffff
    classDef act fill:#123f73,stroke:#2f81f7,color:#ffffff
    classDef close fill:#0d5f4c,stroke:#00b894,color:#ffffff
```

```bash
hapi window open khnum-b3 khnum-b6     # marks them exclusive, enters enforce, commits
hapi repair                            # reconciles: load fabric, restart, settle, verify
hapi window close                      # back to observe, drops exclusives, commits
```

The git log is the record of every window. `plan` refuses inside a window and `repair` refuses outside one, so they cannot be confused. Before opening a window, confirm nothing else is running on those boards:

```bash
ssh xilinx@<node> 'systemctl list-units --type=service --state=running --no-pager'
```

Repair order is topological: a role is never repaired before what it depends on. After acting on a node, HAPI waits that role's declared settle budget before judging it again (15 s aten, 45 s khnum). Observation continues throughout.

> [!WARNING]
> After `retry_budget` failed repairs a node is marked **needs-human** and HAPI stops touching it. The mark persists across runs. Look at the node, fix the cause, then run `hapi clear <node>`.

### After a power outage or reboot

Three minutes after boot, and every five minutes after, each AUP's timer runs one mastership check. Whoever wins a majority of the ten jurors takes one full evidence round and writes the verdict to its journal.

```bash
journalctl -u hapi-master.service -n 40        # on either AUP
hapi status
```

> [!CAUTION]
> **Check the timers first.** The AUP's hardware clock does not keep time through a power cut and can boot decades in the future. When NTP then steps the clock back, the HAPI timers are left scheduled years ahead and mastership never runs. `FORCE=force` in `/etc/default/fake-hwclock` on both AUPs prevents this. If it happens anyway:
>
> ```bash
> systemctl list-timers 'hapi*' --no-pager      # a NEXT of 2105, or n/a, is the symptom
> sudo systemctl restart hapi-probe.timer hapi-heal.timer hapi-audit.timer \
>      hapi-master-acquire.timer hapi-master.timer
> sudo systemctl start hapi-master.service      # take mastership now
> ```

Boards that lost the boot race show `P !!  fabric holds base.bin`. Repair is a window:

```bash
hapi window open khnum-b1 khnum-b2 khnum-b4 khnum-b5 khnum-b6
hapi repair
hapi window close
```

### If a master dies

```mermaid
flowchart LR
    A["aup1 holds the lease<br/>TTL 420 s"]:::auth -- "aup1 stops" --> L["lease lapses"]:::wait
    L -- "next tick, every 300 s" --> J{"6 of 10<br/>jurors answer?"}
    J -- yes --> B["aup2 takes mastership<br/>epoch N+1"]:::good
    J -- no --> X["nobody is master<br/>observation continues"]:::bad
    classDef auth fill:#123f73,stroke:#2f81f7,color:#ffffff
    classDef wait fill:#5a4706,stroke:#f2a600,color:#ffffff
    classDef good fill:#0d5f4c,stroke:#00b894,color:#ffffff
    classDef bad fill:#6b1f1f,stroke:#ec4647,color:#ffffff
```

Nothing on the workers depends on a master being alive. Killing aup1 stops observation and repair, not service. Verify from the surviving AUP:

```bash
hapi jury
ssh xilinx@<any node> 'python3 /opt/hapi/lease.py read'
```

A master that lost mastership while away sees `!! epoch N -> M: displaced` on its next run and treats its prior work as stale. With fewer than six jurors nobody is master: there is no split-brain and no repair. If the board rail is down and only the AUPs are up, that is the expected state.

### Running a campaign

```bash
OUT=~/hapi/docs/campaigns/$(date +%F) CASES="clean sigstop wrong wrongsub" tools/rerun.sh
touch /tmp/matrix.stop                 # clean stop after the trial in progress
```

> [!WARNING]
> Always pass `OUT`. Without it `tools/rerun.sh` writes into `docs/campaigns/2026-09-21-after`, the folder behind the paper's numbers. Run the `bootpy` and `reboot` cases in daytime only: a reload over busy lanes can freeze a Zynq-7000 until someone power-cycles it.

### Adding a node or a role

<details>
<summary><b>Node</b></summary>

Add it under `nodes:` (addr, class, hostname if it differs), put it in `control.jury`, install the agent (`/opt/hapi/lease.py`, pinned under `node_contract`), and assign a role under `assignments:`.
</details>

<details>
<summary><b>Role</b></summary>

Create `roles/<name>/<version>/role.yaml` with the bitstream (file, sha256), the worker (file, sha256, unit, interpreter, imports, env_sha256), the endpoint, `requires`, `settle` (measure it with `hapid/probes/settle_measure.sh`), and the golden `h1` and `h2`. Artifacts live beside it and are what `repair` deploys. Coordinates a role does not declare are not-applicable, not failures.

Until `repin` exists, the artifact copy and its hash move by hand and must move together. The system catches a stale pin as `S !!`.
</details>

---

## Repository layout

```text
manifest/nile.yaml      desired state, the only source of truth
roles/                  role packages and their artifacts
hapid/                  the dispatcher: evidence, verdict, placer, lease, challenge, check, ledger, console
injector/               fault injection; never calls into HAPI
baselines/              the three conventional readiness stacks (A, B, B+)
referee/                the outside judge of the four readiness stacks
tools/                  campaign matrices, grading and metrics
tests/                  unit tests the campaign runner requires to pass first
deploy/                 push, service install and systemd units
docs/                   foundation, runbook, schema, the prediction file, role conformance records
```

| On every node | |
|---|---|
| `/opt/hapi/lease.py` | the agent |
| `/var/lib/hapi/` | per-node state: lease, epoch, quarantine, `loaded.json` |
| `/tmp/hapi-evidence/` | the latest snapshot, wiped on reboot |

## Rules that are not optional

1. `mode: observe` is the default. Enforce only inside a window.
2. HAPI writes only under `/opt/hapi`, `/var/lib/hapi`, `/etc/hapi`, and its own unit files.
3. It never loads a fabric on a shared node. No exceptions, no flags.
4. The injector never calls into HAPI. It must be able to restore a trial even if HAPI is broken.
5. No pin, citation, or claim enters the repo unverified. That includes ours.

---

## Paper

**HAPI: Holistic Assurance of Platform Integrity for False-Ready Nodes in FPGA Clusters.**
Mohamed El-Hadedy. NG-RES 2027, Selected Workshop Proceedings from HiPEAC 2027 (OASIcs).

```bibtex
@inproceedings{elhadedy2027hapi,
  author    = {Mohamed El-Hadedy},
  title     = {{HAPI}: Holistic Assurance of Platform Integrity for False-Ready Nodes in {FPGA} Clusters},
  booktitle = {Selected Workshop Proceedings from HiPEAC 2027: PARMA-DITAM, NG-RES, and OpenSoC4HE},
  series    = {OASIcs},
  publisher = {Schloss Dagstuhl -- Leibniz-Zentrum f{\"u}r Informatik},
  year      = {2027}
}
```

## License

Copyright © 2026 Mohamed El-Hadedy, Reconfigurable Space Computing Lab (RSCL), California State Polytechnic University, Pomona. **All rights reserved.**

This repository is published so the paper's results can be read and examined. You may view it, and run it unmodified to examine or reproduce those results for non-commercial academic review. Copying, redistribution, modification, derivative works, and commercial or operational use need prior written permission. See [`LICENSE`](LICENSE). The vendored Ascon reference (`hapid/ascon_ref.py`) keeps its own license.

## Acknowledgments

The Reconfigurable Space Computing Lab (RSCL@CPP) gratefully acknowledges the support of its sponsors.

<p align="center">
  <img src="docs/brand/sponsors.png" alt="Sponsors: AFRL, Agreement FA8650-24-2-2403; U.S. DoD, Award W911NF-24-1-0265; U.S. Navy NEEC, Grant N00174-23-1-0002; ONR SFRP, Summer Faculty Research Program" width="100%">
</p>

| Sponsor | Award |
|---|---|
| Air Force Research Laboratory (AFRL) | Agreement FA8650-24-2-2403 |
| U.S. Department of Defense (DoD) | Award W911NF-24-1-0265 |
| U.S. Navy, Naval Engineering Education Center (NEEC) | Grant N00174-23-1-0002 |
| Office of Naval Research (ONR) | Summer Faculty Research Program (SFRP) |

The views and conclusions contained herein are those of the author and should not be interpreted as necessarily representing the official policies or endorsements, either expressed or implied, of AFRL or the U.S. Government.

<p align="center">
  <sub>Prof. Mohamed El-Hadedy · Reconfigurable Space Computing Lab (RSCL) · California State Polytechnic University, Pomona</sub>
</p>
