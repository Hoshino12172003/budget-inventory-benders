"""Post-run, read-only analysis of SMB component ablations.

Paired calculations use FULL and each removed-component arm on the same
(dataset, case, repeat). Strictly uncertified results are excluded, not hidden.
Repeats within a case are averaged before uncertainty estimates so repeated
wall-clock measurements are not mistaken for independent research instances.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import csv
import math
from pathlib import Path
import random
import statistics

ARMS = ("NO_MULTICUT", "NO_CACHE", "NO_MODEL_REUSE", "ONE_WORKER", "NO_DP")


def read_rows(path: Path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        row["strict_certification"] = row["strict_certification"] == "True"
        row["core_runtime_s"] = float(row["core_runtime_s"])
        row["objective_abs_error"] = float(row["objective_abs_error"])
        row["repeat"] = int(row["repeat"])
    return rows


def bootstrap_mean(values: list[float], *, samples: int = 10000, seed: int = 20261208):
    if not values:
        return None
    rng = random.Random(seed)
    samples_out = []
    for _ in range(samples):
        samples_out.append(statistics.mean(rng.choice(values) for _ in values))
    samples_out.sort()
    lo = samples_out[int(0.025 * (samples - 1))]
    hi = samples_out[int(0.975 * (samples - 1))]
    return (lo, hi)


def analyze(rows):
    unique = {}
    for r in rows:
        key = (r["dataset"], r["case"], r["repeat"], r["arm"])
        if key in unique:
            raise RuntimeError(f"Duplicate ablation row {key}")
        unique[key] = r
    bycase = defaultdict(list)
    incomplete = defaultdict(int)
    all_conditions = {(dataset,case,repeat)
                      for dataset,case,repeat,arm in unique}
    # Count missing/uncertified pairs as excluded, rather than simply omitting
    # cases where an arm could not complete.
    for dataset, case, repeat in all_conditions:
        base = unique.get((dataset,case,repeat,"FULL"))
        for arm in ARMS:
            r = unique.get((dataset,case,repeat,arm))
            if base is None or r is None or not (base["strict_certification"] and r["strict_certification"]):
                incomplete[(dataset, arm)] += 1
                continue
            ratio = r["core_runtime_s"] / base["core_runtime_s"]
            if not math.isfinite(ratio) or ratio <= 0:
                raise RuntimeError(f"Invalid paired ratio: {dataset} {case} {arm}")
            bycase[(dataset, arm, case)].append(ratio)
    records = []
    for dataset in sorted({q[0] for q in unique}):
        for arm in ARMS:
            # Each case contributes one ratio irrespective of repeat count.
            ratios = [statistics.geometric_mean(v) for (d,a,_),v in bycase.items() if d == dataset and a == arm]
            log_ratios = [math.log(x) for x in ratios]
            ci = bootstrap_mean(log_ratios)
            records.append({
                "dataset": dataset,
                "disabled_component": arm,
                "strict_paired_cases": len(ratios),
                "strict_pairs_excluded": incomplete[(dataset, arm)],
                "geomean_ablated_over_full": math.exp(statistics.mean(log_ratios)) if log_ratios else "",
                "geomean_delta_percent": 100*(math.exp(statistics.mean(log_ratios))-1) if log_ratios else "",
                "geomean_delta_ci95_low_percent": 100*(math.exp(ci[0])-1) if ci else "",
                "geomean_delta_ci95_high_percent": 100*(math.exp(ci[1])-1) if ci else "",
                "cases_where_full_faster": sum(x>1 for x in ratios),
                "cases_where_ablation_faster": sum(x<1 for x in ratios),
            })
    return records


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, default=Path("experiments/results/smb_component_ablation_v1/ablation_long.csv"))
    parser.add_argument("--output", type=Path, default=Path("experiments/results/smb_component_ablation_v1/ablation_paired_summary.csv"))
    args=parser.parse_args()
    rows=read_rows(args.input)
    summary=analyze(rows)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(summary[0]))
        writer.writeheader();writer.writerows(summary)
    for row in summary:
        print(f"{row['dataset']} {row['disabled_component']}: "
              f"strict cases={row['strict_paired_cases']}, "
              f"geomean overhead={row['geomean_delta_percent']}, "
              f"CI=({row['geomean_delta_ci95_low_percent']}, {row['geomean_delta_ci95_high_percent']})")
    print(args.output)


if __name__=="__main__":
    main()
