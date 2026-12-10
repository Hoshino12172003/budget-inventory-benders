"""Auditable component-wise ablation of the frozen accelerated SMB/PRB V2.

Copy both smb_ablation_*.py files to this repository's experiments/ directory.
Requires checkout of the frozen experiment branch containing the V2 solver,
Renault and Scaling30 frozen instance loaders. Never mutates historical outputs.

The ablation arms isolate these execution components while keeping *all*
product-risk-budget optimality cuts, risk-set definitions and full exact
separation the same:
  FULL          : cache, model reuse, 2 process workers, DP all enabled
  NO_CACHE      : disable exact-state result reuse; leave other components on
  NO_MODEL_REUSE: rebuild each product LP on each cache-missed evaluation
  ONE_WORKER    : only 1 process worker, same process IPC backend
  NO_DP         : exhaustive exact budget composition instead of exact DP
  NO_MULTICUT   : exact aggregate Benders master with the SAME cached/process
                  product oracle; one global aggregate cut per iteration.

The NO_MULTICUT implementation is new and must pass independent tiny-instance
and frozen-archive correctness validation before any journal claim.

Use --dry-run to inspect inputs without solving, then --run explicitly.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from time import perf_counter, sleep
from datetime import datetime, timezone
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
for d in (ROOT / "src", ROOT / "experiments"):
    if str(d) not in sys.path:
        sys.path.insert(0, str(d))

from smb_ablation_oracle import FreshProductRiskSubproblem, no_cache_oracle_class
from smb_aggregate_control import solve_exact_aggregate_control

EXPERIMENT = "SMB_COMPONENT_ABLATION_V1"
ARMS = ("FULL", "NO_MULTICUT", "NO_CACHE", "NO_MODEL_REUSE", "ONE_WORKER", "NO_DP")
SIZES = ("L10", "XL10", "XXL10")
SEEDS = tuple(range(20260921, 20260931))
RENAULT = ("210129", "210202", "210310", "210323", "210330", "210428", "210611", "210628")
OUT = ROOT / "experiments" / "results" / "smb_component_ablation_v1"
GAMMA = 2
LAMBDA_R = 0.05
GAP = 1e-6
CUT_TOL = 1e-7
MAX_ITER = 500
REF_TOL = 1e-4

# Git blob SHA-1 (not SHA256); frozen V2 files on the Renault8/Scaling30 branches.
EXPECTED_BLOBS = {
    "src/robust_inventory_reconfiguration/accelerated_product_risk_budget_benders.py": "550f984f59a76a4c6cd67a2be5acf3c7d7cbab7e",
    "src/robust_inventory_reconfiguration/accelerated_product_risk_subproblem.py": "89d3d8554a840ae75db36ba047b4c0d2ca6039f6",
    "src/robust_inventory_reconfiguration/risk_budget_composition.py": "cc570ce3c2e869fdcb4719f3162647f202080cf6",
    "src/robust_inventory_reconfiguration/product_risk_budget_benders.py": "518831b85c62d8871db75cbce191833f49570105",
}
SOURCES = tuple(EXPECTED_BLOBS) + (
    "src/robust_inventory_reconfiguration/reconfiguration_model.py",
    "src/robust_inventory_reconfiguration/instance.py",
    "src/robust_inventory_reconfiguration/solver_profile.py",
    "experiments/run_accelerated_prb_v2_scaling30.py",
    "experiments/run_renault8_prb_v2_paired_v1.py",
    "experiments/run_smb_component_ablation.py",
    "experiments/smb_ablation_oracle.py",
    "experiments/smb_aggregate_control.py",
)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    temp.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    os.replace(temp, path)


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def source_fingerprint() -> dict:
    for f in SOURCES:
        if not (ROOT / f).is_file():
            raise FileNotFoundError(f"Ablation source file unavailable: {f}")
    result = {f: sha256(ROOT / f) for f in SOURCES}
    for f, expected in EXPECTED_BLOBS.items():
        got = subprocess.check_output(["git", "hash-object", f], cwd=ROOT, text=True).strip()
        if got != expected:
            raise RuntimeError(f"FROZEN_V2_SOURCE_MISMATCH {f}: expected blob {expected}, got {got}")
    return result


def git_identity():
    """Identity uses the immutable commit ID; tracked source bytes have SHA256s.

    Do not put whole-repository dirty status into the experiment identity: newly
    saved experiment results may otherwise invalidate earlier runs on resume.
    """
    try:
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                          text=True, stderr=subprocess.DEVNULL).strip()
    except (FileNotFoundError, subprocess.CalledProcessError):
        return {"head": None}
    return {"head": commit}


def load_problem(dataset: str, case: str):
    """Load the *original frozen* data and reference objectives, never regenerate."""
    if dataset == "SCALING":
        from run_accelerated_prb_v2_scaling30 import fetch_inputs
        size, seed_str = case.split("_")
        seed = int(seed_str)
        instance, prep, historical, input_hashes = fetch_inputs(size, seed)
        return instance, instance.initial_inventory, float(prep["budget"]), float(historical["final_objective"]), input_hashes
    if dataset == "RENAULT":
        from run_renault8_prb_v2_paired_v1 import load_frozen_renault_case, direct_reference
        loaded = load_frozen_renault_case(case)
        reference = direct_reference(case, loaded)
        return loaded["instance"], loaded["x0"], float(loaded["budget"]), float(reference["objective"]), {
            "frozen_input_identity": loaded["identity"],
            "direct_reference_sha256": reference["source_sha256"],
        }
    raise ValueError(dataset)


def execute_arm(dataset: str, case: str, arm: str, repeat: int) -> None:
    if arm not in ARMS:
        raise ValueError(f"Unsupported arm: {arm}")
    import gurobipy as gp
    from robust_inventory_reconfiguration import accelerated_product_risk_budget_benders as mod
    from robust_inventory_reconfiguration import risk_budget_composition as budget_composition

    fingerprint = source_fingerprint()
    instance, x0, budget, reference_obj, input_id = load_problem(dataset, case)
    gp.setParam("Threads", 1)
    workers = 1 if arm == "ONE_WORKER" else 2
    original_oracle = mod._ExactParallelProductOracle
    original_dp = mod._compose_risk_budget_exact_dp
    target = OUT / dataset / case / arm / f"repeat_{repeat:02d}"
    identity = {
        "experiment": EXPERIMENT, "dataset": dataset, "case": case, "arm": arm,
        "repeat": repeat, "Gamma": GAMMA, "lambda_R": LAMBDA_R,
        "gap_tolerance": GAP, "cut_tolerance": CUT_TOL, "max_iterations": MAX_ITER,
        "workers": workers, "backend": "process", "gurobi_threads": 1,
        "selective_separation": False,
        "reference_objective": reference_obj, "input_identity": input_id,
        "source_sha256": fingerprint, "git": git_identity(),
        "python": platform.python_version(), "gurobi": list(gp.gurobi.version()),
    }
    if target.exists():
        result_file, provenance_file = target / "result.json", target / "provenance.json"
        if not (result_file.is_file() and provenance_file.is_file()):
            raise RuntimeError(f"REFUSE_PARTIAL_OUTPUT {target}")
        previous = load_json(provenance_file)
        if previous.get("identity") != identity or previous.get("result_sha256") != sha256(result_file):
            raise RuntimeError(f"REFUSE_INCOMPATIBLE_OUTPUT {target}")
        print(f"[VERIFIED OUTPUT SKIP] {dataset}/{case}/{arm}/repeat{repeat}", flush=True)
        return

    if arm == "NO_CACHE":
        mod._ExactParallelProductOracle = no_cache_oracle_class(original_oracle)
    if arm == "NO_DP":
        mod._compose_risk_budget_exact_dp = budget_composition.compose_risk_budget
    try:
        started = perf_counter()
        if arm == "NO_MULTICUT":
            solved = solve_exact_aggregate_control(
                instance, x0, budget, GAMMA, LAMBDA_R,
                relative_gap_tolerance=GAP,
                cut_tolerance=CUT_TOL,
                max_iterations=MAX_ITER,
                parallel_workers=workers,
            )
        else:
            solved = mod.solve_accelerated_prb_benders(
                instance, x0, budget, GAMMA, LAMBDA_R,
                relative_gap_tolerance=GAP,
                cut_tolerance=CUT_TOL,
                max_iterations=MAX_ITER,
                parallel_workers=workers,
                _oracle_backend="process",
                _selective_separation=False,
                **({"_subproblem_class": FreshProductRiskSubproblem} if arm == "NO_MODEL_REUSE" else {}),
            )
        solve_wall = perf_counter() - started
    finally:
        mod._ExactParallelProductOracle = original_oracle
        mod._compose_risk_budget_exact_dp = original_dp

    objective_error = abs(float(solved.solution.objective) - reference_obj)
    strict_certified = (
        solved.status == "OPTIMAL"
        and bool(solved.exact_certification_pass)
        and bool(solved.global_risk_budget_coupling_pass)
        and solved.final_relative_gap <= GAP
        and objective_error <= REF_TOL
    )
    if arm == "NO_CACHE" and solved.cache_hits != 0:
        raise RuntimeError("CACHE_ABLATION_INVALID: cache hits should be zero")
    if arm == "ONE_WORKER" and solved.parallel_worker_count != 1:
        raise RuntimeError("PARALLELISM_ABLATION_INVALID: unexpected worker count")
    result = {
        "identity": {"dataset": dataset, "case": case, "arm": arm, "repeat": repeat},
        "status": solved.status,
        "strict_certification": strict_certified,
        "exact_certification_pass": bool(solved.exact_certification_pass),
        "global_risk_budget_coupling_pass": bool(solved.global_risk_budget_coupling_pass),
        "global_risk_budget_coupling_error": float(solved.global_risk_budget_coupling_error),
        "final_relative_gap": float(solved.final_relative_gap),
        "objective": float(solved.solution.objective),
        "reference_objective": reference_obj,
        "objective_abs_error": objective_error,
        "core_runtime_s": float(solved.total_runtime),
        "child_wall_runtime_s": solve_wall,
        "master_runtime_s": float(solved.master_runtime),
        "separation_runtime_s": float(solved.separation_runtime),
        "risk_budget_runtime_s": float(solved.gamma_combination_runtime),
        "iterations": len(solved.iterations),
        "cuts": int(solved.unique_product_cuts),
        "cache_hits": int(solved.cache_hits),
        "cache_misses": int(solved.cache_misses),
        "product_solves_avoided": int(solved.product_solves_avoided),
        "product_state_solves": int(solved.product_subproblem_evaluations),
        "workers": int(solved.parallel_worker_count),
        "estimated_product_model_builds": int(solved.cache_misses if arm == "NO_MODEL_REUSE" else instance.num_products),
        "model_reuse_off": arm == "NO_MODEL_REUSE",
        "structure_multicuts_off": arm == "NO_MULTICUT",
        "cut_type": "aggregate_global" if arm == "NO_MULTICUT" else "product_local_budget",
        "exact_cache_off": arm == "NO_CACHE",
        "dynamic_programming_off": arm == "NO_DP",
        "process_parallelism_off": arm == "ONE_WORKER",
        "source_code_comparison_valid": True,
        "runtime_profile": solved.runtime_profile,
    }
    # No run may silently acquire a stronger certification from independent checks.
    # Known historical exceptions will be retained as non-strict results.
    tmp = target.parent / f".{target.name}.{uuid4().hex}.tmp"
    tmp.mkdir(parents=True, exist_ok=False)
    try:
        write_json(tmp / "result.json", result)
        write_json(tmp / "provenance.json", {
            "identity": identity, "result_sha256": sha256(tmp / "result.json"),
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
        })
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            raise FileExistsError(f"REFUSE_OVERWRITE {target}")
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
    print(f"[{'STRICT' if strict_certified else 'UNVERIFIED'}] {dataset}/{case}/{arm}/{repeat} "
          f"runtime={solved.total_runtime:.4f}s iter={len(solved.iterations)} "
          f"objerror={objective_error:.3g}", flush=True)
    # Preserve known archived strict-gate exceptions without converting them
    # into an OPTIMAL claim. Any new exception aborts the batch after writing
    # independent diagnostics.
    previously_documented = (dataset == "RENAULT" and case == "210330") or (
        dataset == "SCALING" and case == "L10_20260925"
    )
    if not strict_certified and not previously_documented:
        raise RuntimeError(f"NEW_CERTIFICATION_FAILURE {dataset}/{case}/{arm}/{repeat}")


def monitored_run(dataset: str, case: str, arm: str, repeat: int, *, timeout: float, max_tree_gib: float, min_free_gib: float) -> None:
    try:
        import psutil
    except ImportError as exc:
        raise RuntimeError("Resource guard requires psutil") from exc
    if psutil.virtual_memory().available < min_free_gib * 2**30:
        raise RuntimeError("SYSTEM_MEMORY_GUARD: insufficient free memory")
    cmd = [sys.executable, str(Path(__file__).resolve()), "--child", dataset, case, arm, str(repeat)]
    result_dir = OUT / dataset / case / arm / f"repeat_{repeat:02d}"
    if result_dir.exists():
        result_path, provenance_path = result_dir / "result.json", result_dir / "provenance.json"
        if not (result_path.is_file() and provenance_path.is_file()):
            raise RuntimeError(f"REFUSE_PARTIAL_OUTPUT {result_dir}")
        provenance = load_json(provenance_path)
        stored_identity = provenance.get("identity", {})
        _instance, _x0, expected_budget, expected_ref, expected_input_id = load_problem(dataset, case)
        if (provenance.get("result_sha256") != sha256(result_path)
                or stored_identity.get("input_identity") != expected_input_id
                or stored_identity.get("reference_objective") != expected_ref
                or stored_identity.get("source_sha256") != source_fingerprint()
                or stored_identity.get("git") != git_identity()
                or stored_identity.get("dataset") != dataset
                or stored_identity.get("case") != case
                or stored_identity.get("arm") != arm
                or stored_identity.get("repeat") != repeat):
            raise RuntimeError(f"REFUSE_STALE_OR_INVALID_EXISTING_RESULT {result_dir}")
        print(f"[IDENTITY-VERIFIED OUTPUT SKIP] {dataset}/{case}/{arm}/{repeat}")
        return
    log_dir = OUT / "worker_logs" / dataset / case / arm / f"repeat_{repeat:02d}"
    if log_dir.exists():
        raise RuntimeError(f"REFUSE_EXISTING_LOGS {log_dir}")
    log_dir.mkdir(parents=True, exist_ok=False)
    with (log_dir / "stdout.log").open("w", encoding="utf-8") as stdout, (log_dir / "stderr.log").open("w", encoding="utf-8") as stderr:
        proc = subprocess.Popen(cmd, cwd=ROOT, stdout=stdout, stderr=stderr)
        started = perf_counter()
        peak = 0.0
        reason = None
        while proc.poll() is None:
            try:
                p = psutil.Process(proc.pid)
                group = [p] + p.children(recursive=True)
                peak = max(peak, sum(q.memory_info().rss for q in group if q.is_running()) / 2**30)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
            if peak >= max_tree_gib:
                reason = f"PROCESS_TREE_MEMORY_LIMIT peak={peak:.3f} GiB"
            elif perf_counter() - started >= timeout:
                reason = f"TIME_LIMIT {timeout:.0f}s"
            elif psutil.virtual_memory().available < 2**30:
                reason = "SYSTEM_MEMORY_FLOOR 1GiB"
            if reason is not None:
                try:
                    p = psutil.Process(proc.pid)
                    children = p.children(recursive=True)
                    for c in children:
                        c.terminate()
                    p.terminate()
                    _, alive = psutil.wait_procs(children+[p], timeout=3)
                    for c in alive:
                        c.kill()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
                break
            sleep(0.25)
        code = proc.wait(timeout=10)
    write_json(log_dir / "monitor.json", {"exit_code": code, "peak_tree_rss_gib": peak,
        "elapsed_s": perf_counter() - started, "reason": reason})
    if reason is not None or code != 0:
        raise RuntimeError(f"ABLATION_CHILD_FAILED {dataset}/{case}/{arm}/{repeat}: reason={reason} code={code}; logs: {log_dir}")


def list_conditions(args):
    if args.dataset == "SCALING":
        sizes = SIZES if args.size == "ALL" else (args.size,)
        seeds = SEEDS if args.seed is None else (args.seed,)
        cases = [f"{size}_{seed}" for size in sizes for seed in seeds]
    else:
        cases = list(RENAULT if args.case == "ALL" else (args.case,))
    arms = list(ARMS if args.arm == "ALL" else (args.arm,))
    # Rotate independent-arm order by seed/case index to reduce ordering bias.
    for i, case in enumerate(cases):
        for repeat in range(1, args.repeats + 1):
            shift = (i + repeat - 1) % len(arms)
            for arm in arms[shift:] + arms[:shift]:
                yield args.dataset, case, arm, repeat


def summarize() -> Path:
    rows = []
    for result_file in sorted((OUT / "SCALING").glob("*/*/repeat_*/result.json")) + sorted((OUT / "RENAULT").glob("*/*/repeat_*/result.json")):
        item = load_json(result_file)
        row = {**item["identity"]}
        for field in ("strict_certification", "objective_abs_error", "core_runtime_s", "iterations", "cuts",
                      "cache_hits", "cache_misses", "product_state_solves", "estimated_product_model_builds", "workers"):
            row[field] = item[field]
        rows.append(row)
    path = OUT / "ablation_long.csv"
    if rows:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".csv.tmp")
        with temp.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        os.replace(temp, path)
    return path


def main():
    p = argparse.ArgumentParser(description=EXPERIMENT)
    p.add_argument("--dataset", choices=("SCALING", "RENAULT"), default="SCALING")
    p.add_argument("--size", choices=(*SIZES, "ALL"), default="L10")
    p.add_argument("--seed", type=int)
    p.add_argument("--case", choices=(*RENAULT, "ALL"), default="ALL")
    p.add_argument("--arm", choices=(*ARMS, "ALL"), default="ALL")
    p.add_argument("--repeats", type=int, default=1)
    p.add_argument("--timeout", type=float, default=900)
    p.add_argument("--max-tree-gib", type=float, default=4.0)
    p.add_argument("--min-free-gib", type=float, default=6.0)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--run", action="store_true")
    p.add_argument("--child", nargs=4, metavar=("DATASET", "CASE", "ARM", "REPEAT"), help=argparse.SUPPRESS)
    args = p.parse_args()
    if args.child:
        dataset, case, arm, repeat = args.child
        execute_arm(dataset, case, arm, int(repeat))
        return
    if args.repeats < 1 or args.repeats > 20:
        p.error("--repeats must be 1..20")
    if args.seed is not None and args.seed not in SEEDS:
        p.error("seed must be one of 20260921..20260930")
    if args.run == args.dry_run:
        p.error("choose exactly one of --dry-run or --run")
    conditions = list(list_conditions(args))
    fingerprint = source_fingerprint()
    print(f"EXPERIMENT={EXPERIMENT}; conditions={len(conditions)}; source files={len(fingerprint)}; output={OUT}")
    checked_inputs = set()
    for dataset, case, arm, repeat in conditions:
        if args.dry_run:
            if (dataset,case) not in checked_inputs:
                instance, x0, budget, ref, hashes = load_problem(dataset,case)
                assert len(x0) == instance.num_depots
                print(f"FROZEN INPUT OK {dataset}/{case}: budget={budget:.4f}, "
                      f"reference_obj={ref:.4f}, source={str(hashes)[:120]}")
                checked_inputs.add((dataset,case))
            print(f"READY {dataset} {case} {arm} repeat={repeat}")
            continue
        monitored_run(dataset, case, arm, repeat, timeout=args.timeout,
                     max_tree_gib=args.max_tree_gib, min_free_gib=args.min_free_gib)
        summarize()
    if args.run:
        print(f"COMPLETE; long summary: {summarize()}")


if __name__ == "__main__":
    main()
