"""Unit tests for pre-cutoff PubMed bibliometric continuous novelty (`hyparena/novelty/bibliometric.py`)."""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from hyparena.novelty.bibliometric import (
    clean_concept_term,
    compute_bibliometric_novelty,
    score_bibliometric_counts,
)


def test_clean_concept_term_strips_delivery_and_dosage_noise():
    assert clean_concept_term("Semaglutide Pen Injector") == "Semaglutide"
    assert clean_concept_term("low-protein diet + Ketosteril") == "Ketosteril"
    assert clean_concept_term("Cannabidiol (CBD) 25 mg oral capsule") == "Cannabidiol"
    assert clean_concept_term("CaroRite™") == "CaroRite"


def test_score_bibliometric_counts_monotonicity_and_bridge():
    # Unexplored pair scores 1.0
    s0 = score_bibliometric_counts(n_x=500, n_y=2000, n_xy=0, n_xy_rct=0)
    assert s0["biblio_novelty"] == 1.0
    assert s0["swanson_bridge"] == 1.0  # established X & Y, 0 joint papers -> classic Swanson bridge

    # Growing publication count strictly reduces biblio_novelty (time monotonicity)
    s1 = score_bibliometric_counts(n_x=500, n_y=2000, n_xy=5, n_xy_rct=1)
    s2 = score_bibliometric_counts(n_x=500, n_y=2000, n_xy=50, n_xy_rct=10)
    s3 = score_bibliometric_counts(n_x=500, n_y=2000, n_xy=500, n_xy_rct=100)
    assert s0["biblio_novelty"] > s1["biblio_novelty"] > s2["biblio_novelty"] > s3["biblio_novelty"] > 0.0
    assert s0["swanson_bridge"] > s1["swanson_bridge"] > s2["swanson_bridge"] > s3["swanson_bridge"]


def test_compute_bibliometric_novelty_fixed_queries_temporal_pair():
    fake_counts = {
        ("2010-01-01", "Resveratrol[tiab]"): 1500,
        ("2010-01-01", "Aging[tiab]"): 80000,
        ("2010-01-01", "(Resveratrol[tiab]) AND (Aging[tiab])"): 20,
        ("2010-01-01", "(Resveratrol[tiab]) AND (Aging[tiab]) AND (Randomized Controlled Trial[pt] OR Clinical Trial[pt])"): 0,
        ("2026-11-01", "Resveratrol[tiab]"): 18000,
        ("2026-11-01", "Aging[tiab]"): 250000,
        ("2026-11-01", "(Resveratrol[tiab]) AND (Aging[tiab])"): 900,
        ("2026-11-01", "(Resveratrol[tiab]) AND (Aging[tiab]) AND (Randomized Controlled Trial[pt] OR Clinical Trial[pt])"): 45,
    }

    def fake_count(q: str, as_of: str | None) -> int:
        return fake_counts.get((as_of, q), 0)

    r_early = compute_bibliometric_novelty(
        "Resveratrol", "Aging", as_of="2010-01-01", count_fn=fake_count, fixed_queries=("Resveratrol[tiab]", "Aging[tiab]")
    )
    r_late = compute_bibliometric_novelty(
        "Resveratrol", "Aging", as_of="2026-11-01", count_fn=fake_count, fixed_queries=("Resveratrol[tiab]", "Aging[tiab]")
    )
    assert r_early["biblio_novelty"] > r_late["biblio_novelty"]
    assert r_early["n_xy"] < r_late["n_xy"]
    assert r_early["n_xy_rct"] < r_late["n_xy_rct"]
