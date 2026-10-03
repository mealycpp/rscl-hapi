# HAPI foundation — the rules every layer and every future paper inherits

1. LAYERS ARE STRICT. Each layer's output is the next layer's only input. No layer
   reaches around another. (This is why L1 could be calibrated alone, and why the
   baselines plug in at L2's position without touching anything else.)

2. FACTS AND JUDGMENT ARE SEPARATE. Layer 1 emits evidence with no verdict in it.
   Layer 2 emits verdicts with no action in it. Layer 3 acts with no judgment in it.
   Judgment lives in exactly one place: the reconcile loop.

3. ONE SOURCE OF DESIRED STATE. manifest/nile.yaml says what the cluster should be.
   role.yaml says what a package IS. Nothing declares the same fact twice.

4. COEXISTENCE. HAPI never destroys what exists. mode: observe is the default; actions
   require explicit enforce; HAPI writes only under /opt/hapi, /var/lib/hapi, /etc/hapi;
   services absent from the manifest are invisible to it.

5. GROUND TRUTH IS EXTERNAL. Golden answers are constants computed offline and stored in
   the repo. They never come from the system under test. A transport bug can then only
   cause false FAILs (safe), never false passes.

6. ONE WAY IN. deploy/push.sh is the only path code takes to a node. Anything on a node
   that push.sh did not put there is, by definition, drift.

7. FINDINGS ARE PRESERVED, NOT FIXED. Drift discovered in the field is evidence. It gets
   photographed into docs/findings/ and left alone until explicitly ruled on.

8. CALIBRATE BEFORE TRUSTING. No probe is believed until a controlled perturbation moves
   the coordinate it claims to measure, and reverting restores it. An instrument that has
   not been calibrated produces numbers, not measurements.

Consequence: the paper is a snapshot of a system built to these rules, not a thing built
to make a paper. Each later paper (trust plane, scheduler, OS) extends the same layers.
