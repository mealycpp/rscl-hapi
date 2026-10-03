#!/usr/bin/env python3
"""Every path, port and tunable in one place.

RULE: files that EXECUTE ON A WORKER (probes/collect.py, probes/envhash.py, probes/envspec.py) must never import
this or any HAPI module -- they are piped to the node over ssh, where HAPI does not exist. That is what makes the
zero-agent footprint possible, and their paths are the node's own, not the master's.
 Nothing in HAPI hardcodes where state lives or how long to wait;
the environment overrides each value, and the manifest overrides what is properly a cluster decision."""
import os
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
STATE = os.environ.get("HAPI_STATE", "/var/lib/hapi")          # spool, results, streams, ledger, blackbox
EVID = os.environ.get("HAPI_EVIDENCE", "/tmp/hapi-evidence")   # per-probe evidence drop
DOOR_PORT = int(os.environ.get("HAPI_INGEST_PORT", 7811))
DOOR_HOST = os.environ.get("HAPI_INGEST_HOST", "127.0.0.1")
CUT_BOUND = int(os.environ.get("HAPI_CUT_BOUND", 4096))        # exhaustive placement up to here, fan-out beyond
PROV_INPUT_MAX = int(os.environ.get("HAPI_PROV_INPUT_MAX", 65536))
ADMIT_WAIT_MAX_S = float(os.environ.get("HAPI_ADMIT_WAIT_MAX_S", 30))
EVIDENCE_MAX_AGE_S = float(os.environ.get("HAPI_EVIDENCE_MAX_AGE_S", 120))
SSH_USER = os.environ.get("HAPI_SSH_USER", "xilinx")
