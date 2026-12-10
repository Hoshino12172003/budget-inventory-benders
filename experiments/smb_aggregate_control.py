"""Aggregate-cut Benders control with SAME cached parallel exact oracle as SMB.

This is a new, independently implemented ablation control. Before any formal
paper claim it MUST pass Gurobi correctness checks against frozen objective
and the original structured master on small and pilot instances.

Mathematical cut: for a worst-case global local-budget allocation g* and an
optimal local dual supporting cut l_{j,g*j}, add
    theta >= sum_j l_{j,g*j}(x_j).
Because max_g sum_j V_{j,g_j}(x_j) >= sum_j l_{j,g*j}(x_j), this cut is valid;
it is tight at the generating inventory where all local duals are optimal.
"""
from __future__ import annotations

from dataclasses import replace
from time import perf_counter
from types import SimpleNamespace


def solve_exact_aggregate_control(
    instance, x0, budget, gamma: int, lambda_r: float,
    *, relative_gap_tolerance: float = 1e-6,
    cut_tolerance: float = 1e-7,
    max_iterations: int = 500,
    parallel_workers: int = 2,
):
    import gurobipy as gp
    from gurobipy import GRB
    from robust_inventory_reconfiguration.product_risk_budget_benders import (
        _build_master, _solution_from_master, PRBIteration,
    )
    from robust_inventory_reconfiguration import accelerated_product_risk_budget_benders as accel

    if gamma < 0 or gamma > instance.num_regions:
        raise ValueError("invalid gamma")
    if parallel_workers < 1:
        raise ValueError("invalid parallel worker count")
    started = perf_counter()
    master, variables = _build_master(instance, x0, budget, gamma, lambda_r)
    master.update()
    budget_constraints = [c for c in master.getConstrs() if c.ConstrName.startswith("risk_budget[")]
    if not budget_constraints:
        raise RuntimeError("STRUCTURE_ABLATION_FAILED: original risk-budget constraints not found")
    local_eta = list(variables["eta"].values())
    if len(local_eta) != instance.num_products * (gamma+1):
        raise RuntimeError("STRUCTURE_ABLATION_FAILED: missing structured proxy variables")
    master.remove(budget_constraints)
    master.remove(local_eta)
    master.update()
    if any(c.ConstrName.startswith("risk_budget[") for c in master.getConstrs()):
        raise RuntimeError("STRUCTURE_ABLATION_FAILED: risk-budget constraints remain")
    # Objective in _build_master is already C_first_stage + theta.
    # No local eta remains; every iter generates at most one global aggregate cut.
    oracle = accel._ExactParallelProductOracle(
        instance, gamma, parallel_workers, backend="process",
    )
    upper_bound = float("inf")
    best_solution = None
    master_runtime = 0.0
    separation_runtime = 0.0
    gamma_runtime = 0.0
    certification_runtime = 0.0
    iterations = []
    cut_signatures = set()
    generated_global_cuts = 0
    final_composition_value = float("nan")
    final_master_theta = float("nan")
    try:
        for iteration in range(1,max_iterations+1):
            t0=perf_counter()
            master.optimize()
            master_runtime += perf_counter()-t0
            if master.Status != GRB.OPTIMAL:
                raise RuntimeError(f"AGGREGATE_MASTER_NOT_OPTIMAL status={master.Status}")
            lower_bound = float(master.ObjVal)
            xbar = [
                [float(variables["x"][i,j].X) for j in range(instance.num_products)]
                for i in range(instance.num_depots)
            ]
            t0=perf_counter()
            results,_=oracle.evaluate(xbar,allow_cache=True)
            separation_runtime+=perf_counter()-t0
            local_values=[
                [float(w.value) for w in result.worst_cases]
                for result in results
            ]
            t0=perf_counter()
            composition=accel._compose_risk_budget_exact_dp(local_values,gamma)
            gamma_runtime+=perf_counter()-t0
            if len(composition.allocation)!=instance.num_products:
                raise RuntimeError("INVALID_GLOBAL_BUDGET_ALLOCATION")
            first_stage=float(variables["first_stage"].getValue())
            candidate=first_stage+float(composition.value)
            if candidate <= upper_bound+1e-8:
                upper_bound=min(upper_bound,candidate)
                best_solution=_solution_from_master(
                    instance,x0,lambda_r,master,variables,composition.value
                )
            current_theta=float(variables["theta"].X)
            violation=float(composition.value)-current_theta
            added=0
            if violation>cut_tolerance:
                chosen=[results[j].worst_cases[composition.allocation[j]].cut
                        for j in range(instance.num_products)]
                signature=tuple((j, composition.allocation[j],
                                 round(cut.alpha,10),
                                 tuple(round(float(v),10) for v in cut.beta))
                                for j,cut in enumerate(chosen))
                if signature in cut_signatures:
                    raise RuntimeError("DUPLICATE_GLOBAL_CUT_REMAINS_VIOLATED")
                master.addConstr(
                    variables["theta"] >= gp.quicksum(
                        cut.alpha + gp.quicksum(
                            cut.beta[i]*variables["x"][i,j]
                            for i in range(instance.num_depots))
                        for j,cut in enumerate(chosen)
                    ), name=f"aggregate_ablation_cut[{iteration}]",
                )
                cut_signatures.add(signature)
                generated_global_cuts+=1
                added=1
            gap=max(0.0,upper_bound-lower_bound)/max(1.0,abs(upper_bound))
            iterations.append(PRBIteration(
                iteration, lower_bound, upper_bound, gap,
                float(master.ObjVal),float(master.ObjBound),float(master.MIPGap),
                1,int(violation>cut_tolerance),added,
            ))
            final_composition_value=float(composition.value)
            final_master_theta=current_theta
            if gap<=relative_gap_tolerance and violation<=cut_tolerance:
                break
        else:
            raise RuntimeError("AGGREGATE_ABLATION_ITERATION_LIMIT")
        if best_solution is None:
            raise RuntimeError("AGGREGATE_ABLATION_NO_BEST_SOLUTION")
        started_cert=perf_counter()
        certified_results,_=oracle.evaluate(best_solution.x,allow_cache=True)
        local_values=[
            [float(w.value) for w in result.worst_cases]
            for result in certified_results
        ]
        t0=perf_counter()
        certified_composition=accel._compose_risk_budget_exact_dp(local_values,gamma)
        gamma_runtime+=perf_counter()-t0
        certification_runtime=perf_counter()-started_cert
        objective=float(best_solution.first_stage_expenditure)+float(certified_composition.value)
        exact_pass=abs(objective-upper_bound)<=1e-4
        coupling_error=abs(final_master_theta-final_composition_value)
        coupling_pass=coupling_error<=1e-6
        final_solution=replace(best_solution,objective=objective,
                               robust_recourse_cost=float(certified_composition.value))
        total_runtime=perf_counter()-started
        return SimpleNamespace(
            status="OPTIMAL" if exact_pass else "ERROR",
            solution=final_solution,
            final_relative_gap=iterations[-1].relative_gap,
            exact_certification_pass=exact_pass,
            global_risk_budget_coupling_pass=coupling_pass,
            global_risk_budget_coupling_error=coupling_error,
            total_runtime=total_runtime,
            master_runtime=master_runtime,
            separation_runtime=separation_runtime,
            gamma_combination_runtime=gamma_runtime,
            certification_runtime=certification_runtime,
            oracle_model_build_runtime=oracle.build_runtime,
            iterations=tuple(iterations),
            unique_product_cuts=generated_global_cuts, # this field is an AGGREGATE CUT count here
            cache_hits=oracle.cache_hits,
            cache_misses=oracle.cache_misses,
            product_solves_avoided=oracle.product_solves_avoided,
            product_subproblem_evaluations=oracle.product_state_solves,
            parallel_worker_count=oracle.workers,
            runtime_profile={"aggregate_control": {
                "total_seconds":total_runtime,
                "aggregate_cuts": generated_global_cuts,
                "master_solve_seconds":master_runtime,
                "oracle_wall_seconds":separation_runtime,
                "oracle_model_build_seconds":oracle.build_runtime,
                "certification_seconds":certification_runtime,
            }},
        )
    finally:
        oracle.close()
        try:
            master.dispose()
        except AttributeError:
            pass
