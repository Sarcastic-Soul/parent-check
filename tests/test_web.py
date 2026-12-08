"""Browser demo (web/): the slice, the copied queries, and WASM-vs-native verdict parity.

The parity test runs tests/web_parity.mjs in Node. Skipped when node or web/node_modules is missing
(`cd web && npm install && npm run vendor`), or when the slice has not been exported
(`python -m parent_check.export_web`).
"""

import gzip
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
SLICE = WEB / "data" / "slice.json"
PARITY = WEB / "data" / "parity.json"
NEEDS_SLICE = pytest.mark.skipif(not SLICE.exists(), reason="web/data/slice.json not exported")


@pytest.fixture(scope="module")
def slice_data():
    return json.loads(SLICE.read_text(encoding="utf-8"))


@NEEDS_SLICE
def test_page_queries_are_the_product_queries():
    """The page must run the very same .cypher files as the CLI: no fork."""
    src = ROOT / "src" / "parent_check" / "queries"
    for f in src.glob("*.cypher"):
        assert (WEB / "queries" / f.name).read_text() == f.read_text(), f"{f.name} differs; re-run export_web"


@NEEDS_SLICE
def test_slice_is_small_and_closed(slice_data):
    assert len(gzip.compress(SLICE.read_bytes())) < 5_000_000
    leis = {n[0] for n in slice_data["nodes"]}
    assert len(leis) == len(slice_data["nodes"])
    assert all(c in leis and p in leis for c, p in slice_data["direct"] + slice_data["ultimate"])
    assert all(c in leis and h in leis for c, h in slice_data["branch"])
    parents = {c for c, _ in slice_data["direct"]}
    # closed upward: every parent that has parents of its own has them all in the slice (checked by export)
    assert parents <= leis
    assert slice_data["publishDate"]
    assert set(slice_data["register"]["verdicts"]) == {"OK", "OVERSHOOT", "BENIGN_GAP", "BRANCH_GAP", "STALE", "LIVE_CONFLICT", "CYCLE"}
    assert {c["verdict"] for c in slice_data["chips"]} >= {"LIVE_CONFLICT", "BENIGN_GAP", "BRANCH_GAP", "STALE", "OVERSHOOT"}


@NEEDS_SLICE
def test_slice_native_counts_match_parity_file(slice_data):
    parity = json.loads(PARITY.read_text())
    names = parity["verdicts"]
    counts = {v: 0 for v in names}
    for _, _, v in parity["rows"]:
        counts[names[v]] += 1
    assert counts == slice_data["sliceNative"]


@NEEDS_SLICE
@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.skipif(not (WEB / "vendor" / "relate_bg.wasm").exists(), reason="run `npm install && npm run vendor` in web/")
def test_wasm_verdicts_equal_native():
    res = subprocess.run(["node", str(ROOT / "tests" / "web_parity.mjs")], capture_output=True, text=True,
                         cwd=ROOT, timeout=300, env={"DO_NOT_TRACK": "1", "PATH": __import__("os").environ["PATH"]})
    assert res.returncode == 0, res.stdout + res.stderr
    out = json.loads(res.stdout)
    assert out["mismatches"] == 0 and out["extraChildrenInWasm"] == 0 and out["children"] > 1000
    assert out["edgesRestored"] and out["verdictsChangedAfterWhatIf"] == 0
    assert out["whatIfExample"]["ok"] and out["whatIfExample"]["changed"] >= 3


@NEEDS_SLICE
def test_whatif_example_is_in_the_slice(slice_data):
    """The page's what-if demo needs both owners in the slice (the parity script checks it changes verdicts)."""
    leis = {n[0] for n in slice_data["nodes"]}
    ex = slice_data["whatIf"]
    assert ex["lei"] in leis and ex["removed"] in leis


@NEEDS_SLICE
def test_fix_and_history_examples(slice_data):
    """"One missing link": the numbers the page must reproduce (checked in WASM by tests/web_parity.mjs), and the history file."""
    fx = slice_data["fixExample"]
    leis = {n[0] for n in slice_data["nodes"]}
    assert {fx["lei"], fx["top"], fx["parent"]} <= leis
    assert fx["resolved"] == 16 and fx["before"] == 25 and fx["after"] == 9 and fx["new"] == 0
    assert fx["parent"] in fx["candidates"] and len(fx["candidates"]) <= 10
    hist = WEB / "data" / "history.json"
    if hist.exists():
        h = json.loads(hist.read_text(encoding="utf-8"))
        assert [s["date"] for s in h["snapshots"]] == sorted(s["date"] for s in h["snapshots"])
        g = h["groups"]["JHE42UYNWWTJB8YTTU19"]
        assert g["diff"]["members_from"] == 17 and g["diff"]["members_to"] == 13
        assert len(g["diff"]["links_removed"]) == 1
