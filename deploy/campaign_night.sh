#!/bin/bash
# Overnight data collection (Sep 20): lane scaling, then heal-time distribution on b6/b7. Results in docs/campaigns/2026-09-20-night/.
cd /home/xilinx/hapi || exit 1
OUT=docs/campaigns/2026-09-20-night; mkdir -p $OUT; MODE=${1:-full}
log() { echo "$(date -u +%FT%TZ) $*" | tee -a $OUT/night.log; }
log "campaign start mode=$MODE"
sudo systemctl stop hapi-producer; sleep 20
python3 - "$OUT" "$MODE" <<'PY'
import json, sys, time, hashlib, re, copy, urllib.request, urllib.error, os
OUT, MODE = sys.argv[1], sys.argv[2]; BASE = "http://127.0.0.1:7811"
T = json.load(open("jobs/examples/window8_tree.json")); pat = re.compile(r"^\$d\d\.out\[0\]$")
def tpl(w):
    refs = ["$d%d.out[%d]" % (i, j) for i in range(1, 9) for j in range(w)]
    def ex(x):
        if isinstance(x, list) and len(x) == 8 and all(isinstance(e, str) and pat.match(e) for e in x): return list(refs)
        if isinstance(x, list): return [ex(e) for e in x]
        if isinstance(x, dict): return {k: ex(v) for k, v in x.items()}
        return x
    return ex(copy.deepcopy(T))
def spec(t, w, tag):
    s = json.loads(json.dumps(t))
    for i in range(1, 9): s["input"]["d%d" % i] = [[hashlib.sha256(("%s-%d-%d-%f" % (tag, i, j, time.time())).encode()).hexdigest(), "hapi-dev%d" % i] for j in range(w)]
    return s
def push(s):
    while True:
        try: return json.load(urllib.request.urlopen(urllib.request.Request(BASE + "/jobs", data=json.dumps(s).encode(), headers={"Content-Type": "application/json"}), timeout=10))["job"]
        except urllib.error.HTTPError as e:
            if e.code == 503: time.sleep(1); continue
            raise
def wait(ids, lim=600):
    done = {}; t_end = time.time() + lim
    while len(done) < len(ids) and time.time() < t_end:
        for j in ids:
            if j in done: continue
            try: st = json.load(urllib.request.urlopen(BASE + "/jobs/" + j, timeout=10))
            except Exception: continue
            if st.get("status") not in ("queued", "running"): done[j] = st
        time.sleep(0.5)
    return done
def prov(j):
    try: return json.load(open("/var/lib/hapi/results/%s.json" % j))["provenance"]
    except Exception: return {}
lanes = [1, 2] if MODE == "dry" else [1, 2, 4, 8, 12, 16, 20]; N = 2 if MODE == "dry" else 15
rows = []
for w in lanes:
    t = tpl(w)
    for n in range(N):
        j = push(spec(t, w, "lat-%d-%d" % (w, n))); t0 = time.time(); st = wait([j])[j] if wait([j]) else {}
        st = wait([j]).get(j, {}); P = prov(j); ks = {k: v for k, v in (P.get("nodes") or {}).items() if k.startswith("d")}
        runs = [v.get("run_ms") for v in ks.values() if v.get("run_ms") is not None]
        rows.append({"phase": "latency", "lanes": w, "job": j, "status": st.get("status"), "verified": st.get("verified"), "met": st.get("met"),
                     "latency_s": st.get("latency_s"), "khnum_run_ms": runs, "wall_ms": (P.get("stages") or {}).get("wall")})
        r = rows[-1]; print("lat w=%2d n=%2d %s verified=%s latency=%s khnum_run_ms median=%s" % (w, n, r["status"], r["verified"], r["latency_s"], sorted(runs)[len(runs)//2] if runs else None), flush=True)
    json.dump(rows, open(os.path.join(OUT, "scaling.json"), "w"), indent=1)
for w in ([1] if MODE == "dry" else [1, 20]):
    t = tpl(w); n = 4 if MODE == "dry" else 30; t0 = time.time(); ids = [push(spec(t, w, "thr-%d-%d" % (w, k))) for k in range(n)]
    d = wait(ids, 900); el = time.time() - t0; ok = [j for j in ids if d.get(j, {}).get("status") == "DONE" and d[j].get("verified") is True]
    rows.append({"phase": "throughput", "lanes": w, "windows": n, "verified": len(ok), "elapsed_s": round(el, 1), "windows_per_s": round(len(ok) / el, 3), "digests_per_s": round(len(ok) * 8 * w / el, 1)})
    print("thr w=%2d %d/%d verified in %.1f s -> %.3f windows/s, %.1f khnum digests/s" % (w, len(ok), n, el, len(ok) / el, len(ok) * 8 * w / el), flush=True)
json.dump(rows, open(os.path.join(OUT, "scaling.json"), "w"), indent=1)
bad = [r for r in rows if r["phase"] == "latency" and not (r["status"] == "DONE" and r["verified"] is True)]
print("SCALING DONE: %d latency windows, %d not verified" % (len([r for r in rows if r["phase"] == "latency"]), len(bad)), flush=True)
sys.exit(1 if bad else 0)
PY
rc=$?; sudo systemctl start hapi-producer; log "scaling rc=$rc; producer resumed"
[ "$MODE" = dry ] && { log "dry run done"; exit $rc; }
[ $rc = 0 ] || { log "scaling had unverified windows -> heal sampling NOT started"; exit 1; }
for k in $(seq 1 11); do
  [ $k = 1 ] || sleep 1920
  b=$([ $((k % 2)) = 1 ] && echo khnum-b6 || echo khnum-b7)
  n0=$(grep -c "\"node\": \"$b\", \"event\": \"healed\"" /var/lib/hapi/heal.jsonl 2>/dev/null || echo 0)
  python3 - "$b" <<'PY'
import socket, struct, json, sys
b = json.dumps({"jobs": [["01" * 31, "hapi-t"]]}).encode(); s = socket.create_connection((sys.argv[1], 9700), 5); s.sendall(struct.pack(">I", len(b)) + b); s.settimeout(10)
try: s.recv(4)
except Exception: pass
PY
  tk=$(date +%s.%N); log "heal sample $k: worker killed on $b"
  th=""; tr=""
  for i in $(seq 1 60); do sleep 5
    n1=$(grep -c "\"node\": \"$b\", \"event\": \"healed\"" /var/lib/hapi/heal.jsonl 2>/dev/null || echo 0)
    [ -z "$th" ] && [ "$n1" -gt "$n0" ] && th=$(date +%s.%N)
    grep -q "\"node\": \"$b\", \"event\": \"needs_human\"" <(tail -3 /var/lib/hapi/heal.jsonl) && { log "  $b flagged needs-human -> stopping heal sampling"; exit 2; }
    if [ -n "$th" ]; then r=$(curl -s localhost:7811/api/state | python3 -c "import sys,json;print(json.load(sys.stdin)['ready']['$b'].get('ready'))"); [ "$r" = True ] && { tr=$(date +%s.%N); break; }; fi
  done
  [ -n "$tr" ] || { log "  $b not back READY within 5 min -> stopping heal sampling"; exit 3; }
  python3 -c "import json;print(json.dumps({'sample':$k,'board':'$b','kill_to_healed_s':round($th-$tk,1),'kill_to_ready_s':round($tr-$tk,1),'heal_record':json.loads(open('/var/lib/hapi/heal.jsonl').read().splitlines()[-1])}))" >> $OUT/heal_samples.jsonl
  log "  $b healed after $(python3 -c "print(round($th-$tk,1))") s, READY after $(python3 -c "print(round($tr-$tk,1))") s"
done
log "campaign complete"
