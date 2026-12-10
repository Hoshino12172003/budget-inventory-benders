"""Read-only archive and statistical regression tests; no optimization."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
EXPERIMENTS = ROOT / "experiments"
if str(EXPERIMENTS) not in sys.path:
    sys.path.insert(0, str(EXPERIMENTS))

import analyze_smb_component_ablation_archive as analysis
from verify_smb_component_ablation_archive import load_validated_records


def test_archive_verifies_under_post_execution_git_head() -> None:
    records, report = load_validated_records(verify_inputs=False)
    assert report["status"] == "PASS"
    assert len(records) == 228
    assert report["result_count"] == report["provenance_count"] == 228
    assert report["strict_certified_count"] == 217
    assert report["uncertified_count"] == 11
    assert report["historical_head_preserved"] is True
    assert report["historical_head_is_archive_ancestor"] is True
    assert all(report["source_sha256_checks"].values())
    assert report["source_code_comparison_valid_is_independent_evidence"] is False


def test_strict_pair_reconstruction_and_shared_seed_dependency(monkeypatch) -> None:
    records, report = load_validated_records(verify_inputs=False)
    assert report["status"] == "PASS"
    pairs = analysis.strict_pairs(records)
    assert len(pairs) == 179
    monkeypatch.setattr(analysis, "BOOTSTRAP_REPLICATES", 200)
    summary, dependency = analysis.analyze(pairs)
    assert len(summary) == 15
    assert all(row["unique_seed_clusters"] == 10 for row in dependency)
    assert all(row["shared_seed_dependency_detected"] is True for row in dependency)
    scaling_multicut = next(
        row for row in summary
        if row["scope"] == "SCALING" and row["arm"] == "NO_MULTICUT"
    )
    assert scaling_multicut["n_strict_pairs"] == 29
    assert scaling_multicut["n_independent_clusters"] == 10
    assert scaling_multicut["cluster_wilcoxon_p_two_sided"] == pytest.approx(0.001953125)


def test_holm_is_monotone_in_sorted_p_values() -> None:
    adjusted = analysis.holm({"a": 0.01, "b": 0.02, "c": 0.5})
    assert adjusted == {"a": 0.03, "b": 0.04, "c": 0.5}
