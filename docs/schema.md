# Trial record schema — FROZEN before trial 1
campaign, trial, stack{A|B|HAPI}, fault_class{1|2|3|power}, fault_id,
t_power_restored, t_reported_ready, t_golden_scored,
reported_ready{0|1}, golden_pass{0|1}, notes
Derived: F_R = mean(reported_ready & !golden_pass); T_OR = t_golden_scored - t_power_restored
Per-trial evidence: results/<campaign>/trial_<n>/evidence_<node>.jsonl (per-layer, timestamped)
