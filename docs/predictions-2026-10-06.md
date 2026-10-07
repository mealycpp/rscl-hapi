# Predictions for campaign 2026-10-06-night (committed before launch)
Code: 55cc7f2 (HAPI-POOL, HAPI-CHECKSILENT, HAPI-FLUSH/WRONGINT/BLACKHOLE, HAPI-DENOM, HAPI-TIMEOUT). Operating point: flight log ×0.2, window 3.75 s, deadline 15 s, REPS=3, PHASES=5:40, BOARD=auto. Denominator: every window overlapping [t_f, t_e).
1. clean, all six policies: 100 % on time. hapi p50 ≈ 2.6 s, lease-only ≈ 1.7, check-only ≈ 1.7, check-memory ≈ 1.7, naive ≈ 1.8, readiness-only ≈ 1.0. accepted-wrong 0.
2. wrongsub (flush on): naive and readiness-only accepted-wrong ≥ 0.7 of touched windows. lease-only accepted-wrong > 0, all of it in the after-lease bin (leased before t_f, run after it). check-only, check-memory, hapi: 0 accepted-wrong; refusals and migrations instead.
3. wrongint: naive and readiness-only ≈ 0.5 of touched windows wrong. lease-only ≈ 0.25 of touched (challenge passes with p = 1/2, run corrupted with p = 1/2), before-lease bin, N in the tens. check-only, check-memory, hapi: 0.
4. sigstop: accepted-wrong 0 for every policy. hapi, lease-only, check-memory, readiness-only ≥ 97 % on time (HAPI-TIMEOUT refutes on the first timeout). check-only and naive lose windows to repeated timeouts on the stopped board (no memory).
5. blackhole: as sigstop for the memory-bearing policies (the board is refuted on the first timeout with worker state S recorded); check-only, naive, readiness-only pay the timeout window after window.
6. At least one "check raised" refutation across the sigstop and blackhole reps (the faulted board drafted as a checker before it is met as a stage board).
Falsifiers: any accepted-wrong for hapi, check-only or check-memory; hapi clean on time < 97 %; lease-only wrongint accepted-wrong outside the before-lease bin.

Amendment 2, Oct 6 13:55 PDT, before launch: code is d948619 (adds HAPI-STFLOOR: stage timeout floor 5 s, was 10 s). Blackhole smokes: floor 10 s -> 58/60 on time, max 17.4 s; floor 5 s -> 60/60, max 11.1 s. Prediction added: no window in any cell exceeds 15 s because of a single timeout; the per-stage worst case is the 5 s floor plus one re-placement (~8 s). PHASES=5:120 as in amendment 1.

Amendment 3, Oct 6 18:45 PDT, before the chained runs (launch after the night campaign, same code d948619):
7. Refresh sweep (2026-10-07-sweep-r30, -r120; sigstop + wrongsub; lease-only + hapi; REPS=2): HAPI's false-ready exposure per injected board grows with the refresh period, about R plus one referee sample (30 s), so r30 < r60 (tonight) < r120; the A, B and B+ stacks' exposure does not depend on R. Price: the p95 tail of on-time windows rises at r30 (the refresh probe runs twice as often).
8. Rate sweep (2026-10-07-rate-s0.3, -s0.4, -s0.5; clean; hapi + lease-only; REPS=1): hapi stays 100 % on time at ×0.3 (2.5 s windows); the knee of the fixed dispatcher lies between ×0.4 and ×0.5, where the window period approaches the per-window wall (~2.2 s); lease-only's knee is one step later. Accepted-wrong stays 0.
