"""Checks on the hand-labelled sample in eval/adjudication/ (see results.md there)."""

import csv
import importlib.util
from collections import Counter
from pathlib import Path

import pytest

from parent_check import audit

ADJ = Path("eval/adjudication")
STORE = Path("store/gleif.rl")

_spec = importlib.util.spec_from_file_location("adjudication_rebuild", ADJ / "rebuild.py")
rebuild = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rebuild)

pytestmark = pytest.mark.skipif(not (ADJ / "sample.csv").exists(), reason="sample.csv not built")


@pytest.fixture(scope="module")
def sample():
    return rebuild.read_sample(ADJ / "sample.csv")


def test_columns_and_size(sample):
    with open(ADJ / "sample.csv", newline="", encoding="utf-8") as f:
        assert next(csv.reader(f)) == rebuild.SAMPLE_COLUMNS
    assert len(sample) == 40
    assert len({(r["lei"], r["ultimate"]) for r in sample}) == 40


def test_labels_and_evidence(sample):
    for r in sample:
        assert r["label"] in rebuild.LABELS, r
        assert r["api_changed"] in rebuild.API_CHANGED_VALUES, r
        assert r["reason"].strip(), r
        if r["label"] != "UNCLEAR":
            assert r["sources"].strip().startswith("http"), f"labelled without a source: {r['lei']}"


def test_sample_is_the_seeded_draw(sample):
    pairs = rebuild.read_pairs(ADJ / "pairs.csv")
    drawn = rebuild.select(pairs)
    assert {(r["lei"], r["ultimate"]) for r in sample} == {(r["child"], r["ultimate"]) for r in drawn}
    assert max(Counter(r["chain_top"] for r in drawn).values()) <= rebuild.CAP
    assert {r["top_exception"] for r in drawn} == {r["top_exception"] for r in pairs}


def test_wilson_interval():
    lo, hi = rebuild.wilson(0, 40)
    assert lo == 0.0 and 0.08 < hi < 0.10
    lo, hi = rebuild.wilson(20, 40)
    assert lo < 0.5 < hi


@pytest.mark.skipif(not STORE.exists(), reason="store/gleif.rl not built")
def test_all_pairs_are_live_conflicts_in_the_store(sample):
    conn = audit.connect(STORE)
    try:
        v = audit.verdicts(conn)
    finally:
        conn.close()
    for r in sample:
        assert v.get((r["lei"], r["ultimate"])) == "LIVE_CONFLICT", r["lei"]
    all_conflicts = {k for k, x in v.items() if x == "LIVE_CONFLICT"}
    pairs = rebuild.read_pairs(ADJ / "pairs.csv")
    assert all_conflicts == {(p["child"], p["ultimate"]) for p in pairs}
