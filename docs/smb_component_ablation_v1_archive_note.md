# SMB_COMPONENT_ABLATION_V1 archive note

This branch archives the complete formal payload for 38 frozen cases and six
conditions: 228 `result.json` files, 228 matching `provenance.json` files, the
canonical long-form CSV, the execution-layer source files recorded by the
provenance, and reproducible analysis and verification code.

The archive deliberately excludes transient `worker_logs`, recovered failed
logs, local installation packages, and credentials. Those files are not part
of the formal result identity.

## Execution and archive identity

The formal records retain their historical execution Git HEAD:
`b4d20773d5f90892bed44f86b595f480335fd5b3`. They are not relabelled as results
solved at the later archive commit.

The historical commit alone is not a sufficient byte-level source identity:
the recorded ablation execution source was a working-tree source bundle. The
independent archive verifier therefore checks both parts of the evidence chain:

1. the historical execution HEAD exists and is an ancestor of the archive;
2. every recorded source SHA-256 matches the corresponding source file archived
   on this branch;
3. every result SHA-256 matches its immutable provenance record;
4. path, experiment, dataset, case, arm, input, certification, and CSV identities
   agree.

This preserves the historical execution identity while allowing verification
after subsequent documentation and audit commits.

## Certification scope

There are 217 strictly certified records and 11 records that retain their
original non-strict status. Derived paired analyses include an arm only when
both `FULL` and that arm are strictly certified for the same frozen case.

`source_code_comparison_valid` is a constant field written by the historical
runner. It is **not independent source-validation evidence**. Source comparison
is established only by the verifier's SHA-256 checks against provenance.

## Read-only verification

Run from the repository root:

```powershell
python experiments/verify_smb_component_ablation_archive.py
python experiments/analyze_smb_component_ablation_archive.py
```

The verifier is read-only and does not require the current Git HEAD to equal the
historical execution HEAD. The analysis script first requires the archive audit
to pass, then recreates strict pairs, cluster-aware bootstrap intervals,
Wilcoxon tests, and Holm corrections. Neither command calls an optimizer.
