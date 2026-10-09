#!/usr/bin/env python3
"""HAPI-COMMONMODE (Oct 3): additive harness change for the common-mode cell. Run from ~/hapi.
Edits hapid/campaign.py (backup .bak_cm) and creates tools/matrix_cm.sh and tools/grade_policy_cm.py as copies.
execute.py, matrix.sh and grade_policy.py are not touched. Every anchor is checked before anything is written."""
import os, re, shutil, sys, py_compile, subprocess
C, M, G = "hapid/campaign.py", "tools/matrix.sh", "tools/grade_policy.py"
MC, GC = "tools/matrix_cm.sh", "tools/grade_policy_cm.py"
c, m, g = open(C).read(), open(M).read(), open(G).read()
if "HAPI-COMMONMODE" in c: sys.exit("campaign.py already patched -- nothing done")
for f in (MC, GC):
    if os.path.exists(f): sys.exit("%s exists -- nothing done" % f)

FUNC = '''def _commonmode(targets, d_s):
    """HAPI-COMMONMODE (Oct 3): the same responsive-but-wrong fault on every listed node at once (wrongsub: each node's
    pinned golden passes, every other response has its digests corrupted alike), started in parallel; returns (rc, {node: rc})."""
    # a target written "+name" starts 2 s after the others: it shares a host with another target (soc-b on khnum-b7),
    # and both injections write the same /tmp/hapi_wrongproxy.py there
    first = [n for n in targets if not n.startswith("+")]; late = [n[1:] for n in targets if n.startswith("+")]
    print("COMMONMODE wrongsub on %d nodes for %s s: %s (late: %s)" % (len(first) + len(late), d_s, ",".join(first), ",".join(late) or "-"), flush=True)
    go = lambda n: (n, subprocess.Popen([os.path.join(ROOT, "bin", "hapi"), "inject", "wrong", n, d_s, "subtle", "--any"],
                                        stdout=open("/tmp/campaign_inj_%s.log" % n, "w"), stderr=subprocess.STDOUT))
    pp = [go(n) for n in first]
    if late: time.sleep(2.0); pp += [go(n) for n in late]
    trc = {n: p.wait() for n, p in pp}; bad = sorted(n for n, r in trc.items() if r not in (0, 124))
    print("COMMONMODE inject rc per node: %s" % json.dumps(trc, sort_keys=True), flush=True)
    if bad: print("CAMPAIGN WARN: inject failed on %s; run will be marked, not counted" % bad, flush=True)
    return (trc[bad[0]] if bad else 0), trc

def main(argv):'''
CE = [  # (old, new) -- each old must occur exactly once
 ('def main(argv):', FUNC),
 ('board = opt("--board", "khnum-b6")\n',
  'board = opt("--board", "khnum-b6")\n    targets = [x for x in opt("--targets", "").split(",") if x]   # HAPI-COMMONMODE: wrongall faults every listed node at once\n    if case == "wrongall" and not targets: print("wrongall needs --targets n1,n2,..."); return 2\n'),
 ('if case not in ("sigstop", "wrong", "wrongsub"): print("--phase needs',
  'if case not in ("sigstop", "wrong", "wrongsub", "wrongall"): print("--phase needs'),
 ('if not board.startswith("auto") else sorted(_g.glob(',
  'if not board.startswith(("auto", "all")) else sorted(_g.glob('),
 ('t_fault, irc, died, drain = None, None, None, "ok"',
  't_fault, irc, died, drain = None, None, None, "ok"; trc = None'),
 ('"wrongsub": ["wrong", board, d_s, "subtle"]}[case]',
  '"wrongsub": ["wrong", board, d_s, "subtle"], "wrongall": []}[case]'),
 ('        irc = sh(" ".join([os.path.join(ROOT, "bin", "hapi"), "inject"] + inj',
  '        if case == "wrongall": irc, trc = _commonmode(targets, d_s)\n        else: irc = sh(" ".join([os.path.join(ROOT, "bin", "hapi"), "inject"] + inj'),
 ('"inject_rc": irc,', '"inject_rc": irc, "targets": (targets or None), "inject_rc_nodes": trc,'),
]
ME = [
 ('case $c in sigstop|wrong|wrongsub)', 'case $c in sigstop|wrong|wrongsub|wrongall)'),
 ('--board $board --refresh $REFRESH', '--board $board ${TARGETS:+--targets $TARGETS} --refresh $REFRESH'),
 ('    [ "$cs" != "clean" ] && [ "$tb" != "auto" ] && { restore $tb',
  '    [ "$cs" = "wrongall" ] && { natclean || stall "$tb" "proxy redirect left after wrongall on:$NATLEFT" ""; }   # HAPI-COMMONMODE: no restart, prove every target clean\n    [ "$cs" != "wrongall" ] && [ "$cs" != "clean" ] && [ "$tb" != "auto" ] && { restore $tb'),
 ('if [ -z "$DRY" ]; then\n  [ -f "$OUT/STALL" ]',
  '''natclean(){ NATLEFT=""; local n r                                   # HAPI-COMMONMODE: no NAT redirect may outlive a wrongall run
            for n in ${NATHOSTS:-${TARGETS//,/ }}; do                 # NATHOSTS: the ssh hosts behind the targets
              r=$(timeout 20 ssh $SSHO xilinx@$n 'sudo iptables-legacy -t nat -S PREROUTING 2>/dev/null; sudo iptables -t nat -S PREROUTING 2>/dev/null; sudo nft list table ip hapi_inj 2>/dev/null; echo NATCHECK_OK' 2>/dev/null)
              echo "$r" | grep -q NATCHECK_OK || { NATLEFT="$NATLEFT $n(ssh)"; continue; }
              echo "$r" | grep -qi "redirect" && NATLEFT="$NATLEFT $n"
            done
            echo "{\\"t\\":$(date +%s),\\"run\\":$run,\\"natcheck\\":\\"$([ -z "$NATLEFT" ] && echo clean || echo left)\\",\\"left\\":\\"$NATLEFT\\"}" >> "$P"; [ -z "$NATLEFT" ]; }
[ "$1" = "--natcheck" ] && { P=/dev/null; natclean; echo "natcheck: ${NATLEFT:-clean}"; exit 0; }
if [ -z "$DRY" ]; then
  [ -f "$OUT/STALL" ]'''),
]
GE = [
 ('and t0w <= t_e and t1w >= t_f and board in board_attempts(w)',
  'and t0w <= t_e and t1w >= t_f and (bool(c.get("targets")) or board in board_attempts(w))   # HAPI-COMMONMODE: whole role faulted -> every overlapping window'),
 ('                tl = lease_time(w, board)\n',
  '                tls = [x for x in (lease_time(w, b.lstrip("+")) for b in (c.get("targets") or [board])) if x is not None]; tl = min(tls) if tls else None\n'),
]
bad = [(f, o[:60]) for f, s, E in ((C, c, CE), (M, m, ME), (G, g, GE)) for o, _ in E if s.count(o) != 1]
if bad:
    for f, o in bad: print("ANCHOR NOT FOUND EXACTLY ONCE in %s: %r" % (f, o))
    sys.exit("nothing written")
for o, n in CE: c = c.replace(o, n)
for o, n in ME: m = m.replace(o, n)
for o, n in GE: g = g.replace(o, n)
m = m.replace("# HAPI overnight fault matrix.", "# HAPI-COMMONMODE copy of matrix.sh (Oct 3): wrongall runs prove every target NAT-clean instead of restarting a board.\n# HAPI overnight fault matrix.", 1)
g = g.replace('"""HAPI-T2:', '"""HAPI-COMMONMODE copy (Oct 3): a run that lists targets (the whole role faulted) exposes every window overlapping [t_f, t_e).\nHAPI-T2:', 1)
shutil.copy2(C, C + ".bak_cm"); open(C, "w").write(c)
open(MC, "w").write(m); os.chmod(MC, 0o755); open(GC, "w").write(g)
py_compile.compile(C, doraise=True); py_compile.compile(GC, doraise=True)
r = subprocess.run(["bash", "-n", MC]); assert r.returncode == 0, "matrix_cm.sh syntax"
print("PATCHED: %s (backup %s.bak_cm), created %s and %s; compile + bash -n OK" % (C, C, MC, GC))
