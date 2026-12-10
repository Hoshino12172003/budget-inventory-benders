"""Reproduce strict-pair SMB ablation statistics from verified result JSON."""
from __future__ import annotations

import argparse
from collections import defaultdict
import csv
import json
import math
from pathlib import Path
import random
import statistics
import sys
from typing import Any

from scipy.stats import wilcoxon

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENTS = ROOT / "experiments"
if str(EXPERIMENTS) not in sys.path:
    sys.path.insert(0, str(EXPERIMENTS))

from verify_smb_component_ablation_archive import ARMS, load_validated_records

COMPARATORS = tuple(arm for arm in ARMS if arm != "FULL")
BOOTSTRAP_REPLICATES = 100_000
BOOTSTRAP_SEED = 20261208


def strict_pairs(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    indexed = {record["key"]: record["result"] for record in records}
    output = []
    case_keys = sorted({(d, c, r) for d, c, _a, r in indexed})
    for arm in COMPARATORS:
        for dataset, case, repeat in case_keys:
            full = indexed[(dataset, case, "FULL", repeat)]
            ablated = indexed[(dataset, case, arm, repeat)]
            if not (full["strict_certification"] and ablated["strict_certification"]):
                continue
            speedup = float(ablated["core_runtime_s"]) / float(full["core_runtime_s"])
            if not math.isfinite(speedup) or speedup <= 0.0:
                raise ValueError(f"invalid paired speedup: {(dataset, case, arm, repeat)}")
            output.append(
                {
                    "dataset": dataset,
                    "case": case,
                    "repeat": repeat,
                    "arm": arm,
                    "full_s": float(full["core_runtime_s"]),
                    "ablation_s": float(ablated["core_runtime_s"]),
                    "speedup": speedup,
                    "log_speedup": math.log(speedup),
                    "full_iterations": int(full["iterations"]),
                    "ablation_iterations": int(ablated["iterations"]),
                    "full_cuts": int(full["cuts"]),
                    "ablation_cuts": int(ablated["cuts"]),
                }
            )
    return output


def cluster_id(row: dict[str, Any]) -> str:
    if row["dataset"] == "SCALING":
        return f"SCALING:{row['case'].rsplit('_', 1)[1]}"
    return f"RENAULT:{row['case']}"


def percentile(sorted_values: list[float], probability: float) -> float:
    return sorted_values[int(probability * (len(sorted_values) - 1))]


def cluster_bootstrap(rows: list[dict[str, Any]], *, seed: int) -> tuple[float, float]:
    clusters: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        clusters[cluster_id(row)].append(float(row["log_speedup"]))
    cluster_values = list(clusters.values())
    rng = random.Random(seed)
    estimates = []
    for _ in range(BOOTSTRAP_REPLICATES):
        selected = [rng.choice(cluster_values) for _ in cluster_values]
        estimates.append(sum(sum(values) for values in selected) / sum(len(values) for values in selected))
    estimates.sort()
    return math.exp(percentile(estimates, 0.025)), math.exp(percentile(estimates, 0.975))


def holm(p_values: dict[str, float]) -> dict[str, float]:
    ordered = sorted(p_values, key=lambda arm: (p_values[arm], arm))
    adjusted: dict[str, float] = {}
    running = 0.0
    count = len(ordered)
    for rank, arm in enumerate(ordered):
        running = max(running, min(1.0, (count - rank) * p_values[arm]))
        adjusted[arm] = running
    return adjusted


def wilcoxon_p(values: list[float]) -> float:
    nonzero = [value for value in values if value != 0.0]
    if not nonzero:
        return 1.0
    return float(
        wilcoxon(nonzero, zero_method="wilcox", alternative="two-sided", method="auto").pvalue
    )


def analyze(pairs: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    raw: dict[tuple[str, str], dict[str, Any]] = {}
    dependency_rows = []
    for scope_index, scope in enumerate(("ALL", "SCALING", "RENAULT")):
        pair_p: dict[str, float] = {}
        cluster_p: dict[str, float] = {}
        for arm_index, arm in enumerate(COMPARATORS):
            rows = [
                row for row in pairs
                if row["arm"] == arm and (scope == "ALL" or row["dataset"] == scope)
            ]
            logs = [float(row["log_speedup"]) for row in rows]
            clusters: dict[str, list[float]] = defaultdict(list)
            for row in rows:
                clusters[cluster_id(row)].append(float(row["log_speedup"]))
            cluster_means = [statistics.mean(values) for values in clusters.values()]
            pair_p[arm] = wilcoxon_p(logs)
            cluster_p[arm] = wilcoxon_p(cluster_means)
            ci_low, ci_high = cluster_bootstrap(
                rows, seed=BOOTSTRAP_SEED + 100 * scope_index + arm_index
            )
            raw[(scope, arm)] = {
                "scope": scope,
                "arm": arm,
                "n_strict_pairs": len(rows),
                "n_independent_clusters": len(clusters),
                "full_wins": sum(float(row["speedup"]) > 1.0 for row in rows),
                "ablation_wins": sum(float(row["speedup"]) < 1.0 for row in rows),
                "ties": sum(float(row["speedup"]) == 1.0 for row in rows),
                "geometric_mean_speedup": math.exp(statistics.mean(logs)),
                "cluster_bootstrap_ci95_low": ci_low,
                "cluster_bootstrap_ci95_high": ci_high,
                "bootstrap_replicates": BOOTSTRAP_REPLICATES,
                "bootstrap_seed": BOOTSTRAP_SEED + 100 * scope_index + arm_index,
                "pair_wilcoxon_p_two_sided": pair_p[arm],
                "cluster_wilcoxon_p_two_sided": cluster_p[arm],
                "formal_inference_unit": "seed_cluster" if scope == "SCALING" else (
                    "dataset_prefixed_seed_or_case_cluster" if scope == "ALL" else "renault_case"
                ),
            }
            if scope == "SCALING":
                counts = sorted(len(values) for values in clusters.values())
                dependency_rows.append(
                    {
                        "arm": arm,
                        "strict_pairs": len(rows),
                        "unique_seed_clusters": len(clusters),
                        "minimum_sizes_per_seed": counts[0],
                        "maximum_sizes_per_seed": counts[-1],
                        "shared_seed_dependency_detected": any(count > 1 for count in counts),
                    }
                )
        pair_adjusted = holm(pair_p)
        cluster_adjusted = holm(cluster_p)
        for arm in COMPARATORS:
            raw[(scope, arm)]["pair_wilcoxon_holm_p"] = pair_adjusted[arm]
            raw[(scope, arm)]["cluster_wilcoxon_holm_p"] = cluster_adjusted[arm]
    return [raw[(scope, arm)] for scope in ("ALL", "SCALING", "RENAULT") for arm in COMPARATORS], dependency_rows


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT / "experiments/analysis/smb_component_ablation_v1",
    )
    args = parser.parse_args()
    records, verification = load_validated_records(verify_inputs=True)
    if verification["status"] != "PASS":
        raise RuntimeError(f"archive verification failed: {verification['failures']}")
    pairs = strict_pairs(records)
    summary, dependency = analyze(pairs)
    write_csv(args.output_dir / "strict_pairs_reproduced.csv", pairs)
    write_csv(args.output_dir / "statistical_summary_reproduced.csv", summary)
    write_csv(args.output_dir / "scaling_seed_dependency_audit.csv", dependency)
    methodology = {
        "archive_verification_status": verification["status"],
        "strict_pair_rule": "FULL and ablation both retain original strict_certification=true",
        "speedup": "ablation core_runtime_s / FULL core_runtime_s",
        "geometric_mean": "exp(mean(log(speedup))) over strict pairs",
        "bootstrap": {
            "replicates": BOOTSTRAP_REPLICATES,
            "base_seed": BOOTSTRAP_SEED,
            "method": "percentile cluster bootstrap of mean log speedup",
            "SCALING_cluster": "shared random seed across L10, XL10 and XXL10",
            "RENAULT_cluster": "case",
            "ALL_cluster": "dataset-prefixed Scaling seed or Renault case",
        },
        "wilcoxon": {
            "alternative": "two-sided",
            "zero_method": "wilcox",
            "formal_p_value": "cluster-level mean log speedups",
            "sensitivity_p_value": "individual strict pairs",
            "multiplicity": "Holm correction across five ablation arms within each scope",
        },
    }
    (args.output_dir / "statistical_methodology.json").write_text(
        json.dumps(methodology, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(f"PASS: {len(pairs)} strict pairs; {len(summary)} statistical rows")


if __name__ == "__main__":
    main()
