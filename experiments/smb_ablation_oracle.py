"""Ablation-only oracle variants for the frozen accelerated PRB/SMB V2 solver.

No changes to the mathematical recourse model, shock patterns, cut coefficients,
solver tolerances, or original accelerated solver source.
"""
from __future__ import annotations


class FreshProductRiskSubproblem:
    """Reconstruct the exact product LP on *every* cache-missed solve.

    The wrapper itself is constructed once per worker, but does not own an LP.
    This isolates repeated LP construction from exact-state result caching.
    Total run time includes model construction; legacy sub-timer fields may not.
    """

    def __init__(self, instance, product_index: int, gamma: int, **options):
        self.instance = instance
        self.product_index = product_index
        self.gamma = gamma
        self.options = dict(options)
        self.model_builds = 0

    def solve(self, x):
        from robust_inventory_reconfiguration.accelerated_product_risk_subproblem import (
            AcceleratedProductRiskSubproblem,
        )

        fresh = AcceleratedProductRiskSubproblem(
            self.instance, self.product_index, self.gamma, **self.options
        )
        self.model_builds += 1
        try:
            return fresh.solve(x)
        finally:
            fresh.close()

    def close(self):
        """Each temporary Gurobi model is already closed after its solve."""
        return None


def no_cache_oracle_class(original_oracle):
    """Construct no-result-cache oracle without touching the solver's source file.

    Exact cached states never satisfy an evaluation. Internal results are still
    returned to the solver; the transient cache is cleared after each call.
    ONLY valid for the frozen V2 with selective separation switched off.
    """

    class NoCacheOracle(original_oracle):
        def evaluate(self, x, *, allow_cache, selected_products=None):
            result = super().evaluate(
                x, allow_cache=False, selected_products=selected_products
            )
            self.cache.clear()
            return result

    return NoCacheOracle
