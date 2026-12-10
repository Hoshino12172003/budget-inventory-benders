"""Opt-in Gurobi correctness diagnostic for the NO_MULTICUT control.

Run explicitly with RUN_SMB_NO_MULTICUT_GUROBI=1.  It is intentionally skipped
by the ordinary non-optimization archive test suite.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
EXPERIMENTS = ROOT / "experiments"
if str(EXPERIMENTS) not in sys.path:
    sys.path.insert(0, str(EXPERIMENTS))


@pytest.mark.skipif(
    os.environ.get("RUN_SMB_NO_MULTICUT_GUROBI") != "1",
    reason="explicit opt-in required for the Gurobi NO_MULTICUT diagnostic",
)
def test_no_multicut_cut_validity_objective_and_certification(tiny_instance) -> None:
    from robust_inventory_reconfiguration import accelerated_product_risk_budget_benders as accel
    from smb_aggregate_control import solve_exact_aggregate_control

    gamma = 2
    generating_x = [[2.0, 1.0]]
    probe_x = [[3.0, 2.0]]
    oracle = accel._ExactParallelProductOracle(
        tiny_instance, gamma, workers=1, backend="thread"
    )
    try:
        generating, _ = oracle.evaluate(generating_x, allow_cache=False)
        probe, _ = oracle.evaluate(probe_x, allow_cache=False)
    finally:
        oracle.close()
    generating_values = [[float(w.value) for w in result.worst_cases] for result in generating]
    probe_values = [[float(w.value) for w in result.worst_cases] for result in probe]
    allocation = accel._compose_risk_budget_exact_dp(generating_values, gamma).allocation
    chosen = [generating[j].worst_cases[allocation[j]].cut for j in range(tiny_instance.num_products)]
    aggregate_at_generation = sum(
        cut.value_at([generating_x[i][j] for i in range(tiny_instance.num_depots)])
        for j, cut in enumerate(chosen)
    )
    aggregate_at_probe = sum(
        cut.value_at([probe_x[i][j] for i in range(tiny_instance.num_depots)])
        for j, cut in enumerate(chosen)
    )
    exact_generation = accel._compose_risk_budget_exact_dp(generating_values, gamma).value
    exact_probe = accel._compose_risk_budget_exact_dp(probe_values, gamma).value
    assert aggregate_at_generation == pytest.approx(exact_generation, abs=1e-6)
    assert aggregate_at_probe <= exact_probe + 1e-6
    assert all(cut.dual_feasible and cut.strong_duality_error <= 1e-6 for cut in chosen)

    aggregate = solve_exact_aggregate_control(
        tiny_instance,
        generating_x,
        18.0,
        gamma,
        0.05,
        parallel_workers=1,
    )
    structured = accel.solve_accelerated_prb_benders(
        tiny_instance,
        generating_x,
        18.0,
        gamma,
        0.05,
        parallel_workers=1,
        _oracle_backend="thread",
        _selective_separation=False,
    )
    assert aggregate.status == "OPTIMAL"
    assert aggregate.solution.objective == pytest.approx(
        structured.solution.objective, abs=1e-6
    )
    assert aggregate.exact_certification_pass is True
    assert aggregate.global_risk_budget_coupling_pass is True
    assert aggregate.final_relative_gap <= 1e-6
