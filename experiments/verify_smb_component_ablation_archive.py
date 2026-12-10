"""Read-only verification of the archived SMB component-ablation results.

The execution commit and the archive commit are deliberately separate.  The
former remains part of every original provenance record; archived source bytes
are verified with their recorded SHA-256 values under the current checkout.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
RESULT_ROOT = ROOT / "experiments/results/smb_component_ablation_v1"
SUMMARY = ROOT / "experiments/analysis/smb_component_ablation_v1/ablation_long.csv"
ARMS = ("FULL", "NO_MULTICUT", "NO_CACHE", "NO_MODEL_REUSE", "ONE_WORKER", "NO_DP")
SCALING_CASES = tuple(
    f"{size}_{seed}"
    for size in ("L10", "XL10", "XXL10")
    for seed in range(20260921, 20260931)
)
RENAULT_CASES = ("210129", "210202", "210310", "210323", "210330", "210428", "210611", "210628")
EXPECTED_KEYS = {
    (dataset, case, arm, 1)
    for dataset, cases in (("SCALING", SCALING_CASES), ("RENAULT", RENAULT_CASES))
    for case in cases
    for arm in ARMS
}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=ROOT, text=True, capture_output=True, check=check
    )


def _path_key(path: Path) -> tuple[str, str, str, int]:
    parts = path.relative_to(RESULT_ROOT).parts
    if len(parts) != 5 or parts[3] != "repeat_01" or parts[4] != "result.json":
        raise ValueError(f"unexpected result path: {path}")
    return parts[0], parts[1], parts[2], 1


def _csv_value_equal(field: str, recorded: str, result: Any) -> bool:
    if field == "strict_certification":
        return (recorded == "True") is bool(result)
    if field in {
        "repeat", "iterations", "cuts", "cache_hits", "cache_misses",
        "product_state_solves", "estimated_product_model_builds", "workers",
    }:
        return int(recorded) == int(result)
    if field in {"objective_abs_error", "core_runtime_s"}:
        return float(recorded) == float(result)
    return recorded == str(result)


def load_validated_records(*, verify_inputs: bool = True) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    failures: list[str] = []
    result_paths = sorted(RESULT_ROOT.glob("SCALING/*/*/repeat_*/result.json")) + sorted(
        RESULT_ROOT.glob("RENAULT/*/*/repeat_*/result.json")
    )
    provenance_paths = sorted(RESULT_ROOT.glob("SCALING/*/*/repeat_*/provenance.json")) + sorted(
        RESULT_ROOT.glob("RENAULT/*/*/repeat_*/provenance.json")
    )
    if len(result_paths) != 228 or len(provenance_paths) != 228:
        failures.append(
            f"expected 228 result/provenance files, found {len(result_paths)}/{len(provenance_paths)}"
        )

    records: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, int]] = set()
    execution_heads: set[str] = set()
    source_maps: set[str] = set()
    hardcoded_source_valid_count = 0
    for result_path in result_paths:
        try:
            key = _path_key(result_path)
        except ValueError as exc:
            failures.append(str(exc))
            continue
        provenance_path = result_path.with_name("provenance.json")
        if not provenance_path.is_file():
            failures.append(f"missing provenance: {provenance_path}")
            continue
        result = json.loads(result_path.read_text(encoding="utf-8"))
        provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
        identity = provenance.get("identity", {})
        if key in seen:
            failures.append(f"duplicate result identity: {key}")
        seen.add(key)
        expected_short_identity = {
            "dataset": key[0], "case": key[1], "arm": key[2], "repeat": key[3]
        }
        if result.get("identity") != expected_short_identity:
            failures.append(f"result/path identity mismatch: {result_path}")
        if any(identity.get(name) != value for name, value in expected_short_identity.items()):
            failures.append(f"provenance/path identity mismatch: {provenance_path}")
        if provenance.get("result_sha256") != sha256(result_path):
            failures.append(f"result SHA-256 mismatch: {result_path}")

        required_identity = {
            "experiment": "SMB_COMPONENT_ABLATION_V1",
            "Gamma": 2,
            "lambda_R": 0.05,
            "gap_tolerance": 1e-6,
            "cut_tolerance": 1e-7,
            "max_iterations": 500,
            "backend": "process",
            "gurobi_threads": 1,
            "selective_separation": False,
            "workers": 1 if key[2] == "ONE_WORKER" else 2,
        }
        if any(identity.get(name) != value for name, value in required_identity.items()):
            failures.append(f"frozen experiment identity mismatch: {provenance_path}")
        head = identity.get("git", {}).get("head")
        if not isinstance(head, str):
            failures.append(f"missing historical execution HEAD: {provenance_path}")
        else:
            execution_heads.add(head)
        source_map = identity.get("source_sha256")
        if not isinstance(source_map, dict):
            failures.append(f"missing source hash map: {provenance_path}")
        else:
            source_maps.add(json.dumps(source_map, sort_keys=True))

        objective_error = abs(float(result["objective"]) - float(result["reference_objective"]))
        strict_recomputed = (
            result.get("status") == "OPTIMAL"
            and result.get("exact_certification_pass") is True
            and result.get("global_risk_budget_coupling_pass") is True
            and float(result.get("final_relative_gap", math.inf)) <= 1e-6
            and objective_error <= 1e-4
        )
        if float(result.get("objective_abs_error", math.inf)) != objective_error:
            failures.append(f"objective error field mismatch: {result_path}")
        if result.get("strict_certification") is not strict_recomputed:
            failures.append(f"strict certification formula mismatch: {result_path}")
        expected_flags = {
            "model_reuse_off": key[2] == "NO_MODEL_REUSE",
            "structure_multicuts_off": key[2] == "NO_MULTICUT",
            "exact_cache_off": key[2] == "NO_CACHE",
            "dynamic_programming_off": key[2] == "NO_DP",
            "process_parallelism_off": key[2] == "ONE_WORKER",
        }
        if any(result.get(name) is not value for name, value in expected_flags.items()):
            failures.append(f"ablation flag mismatch: {result_path}")
        if result.get("cut_type") != (
            "aggregate_global" if key[2] == "NO_MULTICUT" else "product_local_budget"
        ):
            failures.append(f"cut-type mismatch: {result_path}")
        if result.get("source_code_comparison_valid") is True:
            hardcoded_source_valid_count += 1
        records.append(
            {
                "key": key,
                "result": result,
                "provenance": provenance,
                "result_path": result_path,
                "provenance_path": provenance_path,
            }
        )

    if seen != EXPECTED_KEYS:
        failures.append(
            f"experiment key set mismatch: missing={len(EXPECTED_KEYS - seen)}, unknown={len(seen - EXPECTED_KEYS)}"
        )
    if len(execution_heads) != 1:
        failures.append(f"expected one historical execution HEAD, found {sorted(execution_heads)}")
    if len(source_maps) != 1:
        failures.append(f"expected one source hash map, found {len(source_maps)}")

    archive_head = _git("rev-parse", "HEAD").stdout.strip()
    execution_head = next(iter(execution_heads), "")
    execution_head_exists = bool(execution_head) and _git(
        "cat-file", "-e", f"{execution_head}^{{commit}}", check=False
    ).returncode == 0
    execution_head_is_ancestor = execution_head_exists and _git(
        "merge-base", "--is-ancestor", execution_head, archive_head, check=False
    ).returncode == 0
    if not execution_head_exists:
        failures.append(f"historical execution HEAD is unavailable: {execution_head}")
    elif not execution_head_is_ancestor:
        failures.append(
            f"historical execution HEAD {execution_head} is not an ancestor of archive HEAD {archive_head}"
        )

    source_hashes = json.loads(next(iter(source_maps))) if len(source_maps) == 1 else {}
    source_checks: dict[str, bool] = {}
    for relative, expected in source_hashes.items():
        path = ROOT / relative
        source_checks[relative] = path.is_file() and sha256(path) == expected
        if not source_checks[relative]:
            failures.append(f"archived source SHA-256 mismatch: {relative}")

    if verify_inputs and records:
        experiments = ROOT / "experiments"
        if str(experiments) not in sys.path:
            sys.path.insert(0, str(experiments))
        from run_smb_component_ablation import load_problem

        input_cache: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}
        for dataset, case, _arm, _repeat in sorted(seen):
            if (dataset, case) not in input_cache:
                _instance, _x0, _budget, reference, input_identity = load_problem(dataset, case)
                input_cache[(dataset, case)] = (float(reference), input_identity)
        for record in records:
            dataset, case, _arm, _repeat = record["key"]
            expected_reference, expected_input = input_cache[(dataset, case)]
            identity = record["provenance"]["identity"]
            if float(identity.get("reference_objective", math.nan)) != expected_reference:
                failures.append(f"reference objective mismatch: {record['provenance_path']}")
            if identity.get("input_identity") != expected_input:
                failures.append(f"frozen input identity mismatch: {record['provenance_path']}")

    summary_rows = list(csv.DictReader(SUMMARY.open(encoding="utf-8-sig", newline="")))
    summary_by_key: dict[tuple[str, str, str, int], dict[str, str]] = {}
    for row in summary_rows:
        key = (row["dataset"], row["case"], row["arm"], int(row["repeat"]))
        if key in summary_by_key:
            failures.append(f"duplicate ablation_long row: {key}")
        summary_by_key[key] = row
    if set(summary_by_key) != EXPECTED_KEYS:
        failures.append("ablation_long.csv key set differs from the 228 results")
    csv_fields = (
        "dataset", "case", "arm", "repeat", "strict_certification",
        "objective_abs_error", "core_runtime_s", "iterations", "cuts",
        "cache_hits", "cache_misses", "product_state_solves",
        "estimated_product_model_builds", "workers",
    )
    for record in records:
        row = summary_by_key.get(record["key"])
        if row is None:
            continue
        result = record["result"]
        expected = {**result["identity"], **{name: result[name] for name in csv_fields[4:]}}
        if any(not _csv_value_equal(name, row[name], expected[name]) for name in csv_fields):
            failures.append(f"ablation_long/result mismatch: {record['result_path']}")

    report = {
        "status": "PASS" if not failures else "FAIL",
        "archive_head": archive_head,
        "historical_execution_head": execution_head,
        "historical_head_preserved": execution_head != archive_head,
        "historical_head_exists": execution_head_exists,
        "historical_head_is_archive_ancestor": execution_head_is_ancestor,
        "result_count": len(result_paths),
        "provenance_count": len(provenance_paths),
        "csv_row_count": len(summary_rows),
        "strict_certified_count": sum(
            record["result"]["strict_certification"] is True for record in records
        ),
        "uncertified_count": sum(
            record["result"]["strict_certification"] is False for record in records
        ),
        "source_sha256_checks": source_checks,
        "source_code_comparison_valid_true_count": hardcoded_source_valid_count,
        "source_code_comparison_valid_is_independent_evidence": False,
        "failures": failures,
    }
    return records, report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-input-reload", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    _records, report = load_validated_records(verify_inputs=not args.skip_input_reload)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))
    else:
        print(f"{report['status']}: SMB archive read-only verification")
        for name in (
            "result_count", "provenance_count", "csv_row_count",
            "strict_certified_count", "uncertified_count",
            "historical_execution_head", "archive_head",
        ):
            print(f"{name}={report[name]}")
        for failure in report["failures"]:
            print(f"FAIL: {failure}")
    raise SystemExit(0 if report["status"] == "PASS" else 1)


if __name__ == "__main__":
    main()
