# PR #21 independent acceptance report

## Scope and decision

This review is read-only-first and preserves all 228 formal results, their
provenance, original certification labels, and the historical execution HEAD.

Current decision: **BLOCK**.

The archive identity, CSV reconstruction, and statistical reproducibility
checks pass. The remaining blocker is the requested independent exact
NO_MULTICUT diagnostic: its small opt-in test exists, but this review did not
run it because it invokes new Gurobi optimization and the task explicitly
requires the diagnostic scope to be listed before execution.

## Evidence status

| Requirement | Status | Evidence |
|---|---|---|
| 228 result/provenance pairs | PASS | Read-only verifier checks exact key set, pair count, result SHA-256, identities, and provenance |
| Post-archive HEAD recovery | PASS | Historical execution HEAD is retained; verifier accepts later archive HEAD only after ancestry and source-hash checks |
| Summary CSV consistency | PASS | All 228 rows are reconstructed and compared with immutable result fields |
| Original certification labels | PASS | 217 strict and 11 non-strict records retained; strict formula independently recomputed |
| Reproducible paired statistics | PASS | Strict filtering, geometric means, 100,000 fixed-seed cluster bootstrap, Wilcoxon, and Holm correction implemented |
| Scaling30 shared-seed dependence | PASS | Explicit seed clustering across L/XL/XXL and dependency audit |
| `source_code_comparison_valid` | NOT EVIDENCE | Historical runner writes this as a constant; independent SHA-256 verification is used instead |
| NO_MULTICUT exact diagnostic | NOT RUN | Explicit opt-in Gurobi test added; no formal result is touched |

## Exact diagnostic scope required to unblock

The opt-in test uses only a deterministic tiny fixture. It checks:

1. aggregate-cut tightness at the generation point;
2. aggregate-cut validity at an independent probe inventory;
3. product subproblem dual feasibility and strong duality;
4. objective agreement between aggregate and structured PRB solves;
5. the existing exact-certification and global-coupling conditions.

It does not read, overwrite, or rerun any of the 228 formal records. It must be
explicitly enabled with `RUN_SMB_NO_MULTICUT_GUROBI=1`; otherwise pytest skips it.

Until that diagnostic is separately authorized and passes, the minimal and
evidence-preserving acceptance decision remains **BLOCK**.
