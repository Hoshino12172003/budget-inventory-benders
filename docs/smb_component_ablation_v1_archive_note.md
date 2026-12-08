# SMB_COMPONENT_ABLATION_V1 archive note (2026-12-08)

Scope: 38 frozen test cases x 6 conditions = 228 result records. Source dataset: SCALING 180 (174 strictly certified); RENAULT 48 (43 strictly certified). Strict successes: 217/228. Unverified 11/228: L10_20260925 five arms excluding NO_MULTICUT; XXL10_20260926 NO_MODEL_REUSE; RENAULT 210330 five arms excluding NO_MULTICUT.

The bundled analysis uses strictly-certified paired comparisons; it does not retroactively reclassify any unverified cases. Each case was executed once; system timing noise is not quantified by these measurements.

IMPORTANT: This bundle contains user-supplied ablation_long.csv plus derived analysis only, NOT the 228 individual result.json/provenance.json pairs, memory monitoring logs, frozen source input files or raw solver logs. For full reproducibility, additionally commit selected local result.json and provenance.json files from experiments/results/smb_component_ablation_v1/SCALING and /RENAULT, and the experiments/*.py plus tests/test_smb_component_ablation.py source from the ablation worktree. DO NOT accidentally commit worker_logs, failed_logs_archive, locally extracted installation package, or sensitive license information.

Target branch should be based on experiment/renault8-prb-v2-paired-v1, not main, as main lacks the accelerated implementation. This is a staged PR archive and should not be merged into main without resolving dependent PR stacks and certification review.

Source SHA256 ablation_long.csv: 65eb98d8a7b2bc358aa282f998579fac2710d43d86c97565d1e071ba52587e75
