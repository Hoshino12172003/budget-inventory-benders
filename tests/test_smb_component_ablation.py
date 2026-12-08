"""Pure Python tests; do not require Gurobi or executing any optimization."""
from __future__ import annotations
import importlib
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'experiments'))
from smb_ablation_oracle import FreshProductRiskSubproblem, no_cache_oracle_class
from run_smb_component_ablation import ARMS, list_conditions
from summarize_smb_ablation import analyze


def test_no_cache_oracle_reads_and_returns_without_retaining_results():
    class FakeOracle:
        def __init__(self):
            self.cache = {'old': 'old'}
            self.cache_hits=0
        def evaluate(self, x, *, allow_cache, selected_products=None):
            assert allow_cache is False
            self.cache['new'] = x
            return [x], 0.1
    oracle = no_cache_oracle_class(FakeOracle)()
    results = oracle.evaluate([1], allow_cache=True)
    assert results == ([[1]], 0.1)
    assert oracle.cache == {}


def test_no_model_reuse_constructs_and_closes_per_solve(monkeypatch):
    mod = ModuleType('robust_inventory_reconfiguration.accelerated_product_risk_subproblem')
    events = []
    class FakeModel:
        def __init__(self, *args, **kwargs):
            events.append(('new', args))
        def solve(self, x):
            events.append(('solve', tuple(x)))
            return tuple(x)
        def close(self):
            events.append(('close', None))
    mod.AcceleratedProductRiskSubproblem = FakeModel
    pkg=ModuleType('robust_inventory_reconfiguration')
    monkeypatch.setitem(sys.modules, 'robust_inventory_reconfiguration', pkg)
    monkeypatch.setitem(sys.modules, 'robust_inventory_reconfiguration.accelerated_product_risk_subproblem', mod)
    w=FreshProductRiskSubproblem('instance',0,2)
    assert w.solve([1]) == (1,)
    assert w.solve([2]) == (2,)
    assert [n for n,_ in events].count('new') == 2
    assert [n for n,_ in events].count('close') == 2
    assert w.model_builds == 2


def test_variant_count_and_order():
    class Args:
        dataset='SCALING';size='L10';seed=20260921;case='ALL';arm='ALL';repeats=2
    c=list(list_conditions(Args()))
    assert len(c)==2*len(ARMS)
    assert {t[2] for t in c}==set(ARMS)
    assert all(t[1]=='L10_20260921' for t in c)
    assert c[0][2]=='FULL'
    assert c[len(ARMS)][2]=='NO_MULTICUT'


def test_analysis_excludes_uncertified_and_pools_repeats():
    rows=[]
    for case in ('a','b'):
        for rep in (1,2):
            for arm in ('FULL','NO_CACHE'):
                rows.append(dict(dataset='SCALING',case=case,repeat=rep,arm=arm,
                    strict_certification=True,core_runtime_s=10 if arm=='FULL' else 20))
    rows[-1]['strict_certification']=False
    o=analyze(rows)
    group=[r for r in o if r['dataset']=='SCALING' and r['disabled_component']=='NO_CACHE'][0]
    assert group['strict_paired_cases']==2
    assert group['strict_pairs_excluded']==1
    assert abs(group['geomean_ablated_over_full']-2)<1e-12
