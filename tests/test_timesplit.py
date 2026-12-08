"""Time-split evaluation: outcomes(), stats helpers and the frozen-flag recheck. No network."""

import importlib.util
import sys
from collections import Counter
from pathlib import Path

import pytest

TS = Path(__file__).resolve().parent.parent / "eval" / "timesplit"


def _load(name: str, file: str):
    # unique module names: eval/agent has its own run.py
    spec = importlib.util.spec_from_file_location(name, TS / file)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


run = _load("timesplit_run", "run.py")
recheck = _load("timesplit_recheck", "recheck.py")

OLD = {
    ("c1", "u1"): "LIVE_CONFLICT",  # now OK -> fixed
    ("c2", "u2"): "LIVE_CONFLICT",  # still LIVE_CONFLICT -> same
    ("c3", "u3"): "STALE",          # child gone -> dropped
    ("c4", "u4"): "STALE",          # child now reports u5 -> reparented
    ("c5", "u5"): "STALE",          # now LIVE_CONFLICT -> same (still flagged)
    ("c6", "u6"): "OK",             # unchanged -> same
    ("c7", "u7"): "OK",             # now STALE -> broke
    ("c8", "u8"): "OK",             # dropped
    ("c9", "u9"): "BENIGN_GAP",     # now OVERSHOOT -> fixed
    ("ca", "ua"): "OVERSHOOT",      # now OK -> same (both agree)
}
NEW = {
    ("c1", "u1"): "OK",
    ("c2", "u2"): "LIVE_CONFLICT",
    ("c4", "u5"): "OK",
    ("c5", "u5"): "LIVE_CONFLICT",
    ("c6", "u6"): "OK",
    ("c7", "u7"): "STALE",
    ("c9", "u9"): "OVERSHOOT",
    ("ca", "ua"): "OK",
    ("cz", "uz"): "LIVE_CONFLICT",  # new at T_new; ignored
}


def test_outcomes_counts():
    res = run.outcomes(OLD, NEW)
    assert dict(res["LIVE_CONFLICT"]) == {"fixed": 1, "same": 1}
    assert dict(res["STALE"]) == {"dropped": 1, "reparented": 1, "same": 1}
    assert dict(res["OK"]) == {"same": 1, "broke": 1, "dropped": 1}
    assert dict(res["BENIGN_GAP"]) == {"fixed": 1}
    assert dict(res["OVERSHOOT"]) == {"same": 1}


def test_outcomes_empty_and_identical():
    assert run.outcomes({}, NEW) == {}
    res = run.outcomes(NEW, NEW)
    assert all(set(c) == {"same"} for c in res.values())
    assert sum(sum(c.values()) for c in res.values()) == len(NEW)


def test_every_old_pair_counted_once():
    res = run.outcomes(OLD, NEW)
    assert sum(sum(c.values()) for c in res.values()) == len(OLD)


def test_child_with_other_ultimate_is_reparented_not_dropped():
    # c4 still reports both parents, just a different ultimate
    assert run.outcome_of("STALE", "c4", "u4", run._by_child(NEW)) == "reparented"


def test_now_verdicts():
    nv = run.now_verdicts(OLD, NEW)
    assert dict(nv["LIVE_CONFLICT"]) == {"OK": 1, "LIVE_CONFLICT": 1}
    assert dict(nv["STALE"]) == {"dropped": 1, "reparented": 1, "LIVE_CONFLICT": 1}
    assert dict(nv["OK"]) == {"OK": 1, "STALE": 1, "dropped": 1}


def test_summarize_skips_comparison_for_tiny_classes():
    table = run.summarize(OLD, NEW)
    assert "vs_control_changed" not in table["STALE"]  # 3 pairs < MIN_N


def test_summarize_has_control_comparison(monkeypatch):
    monkeypatch.setattr(run, "MIN_N", 1)
    table = run.summarize(OLD, NEW)
    assert table["LIVE_CONFLICT"]["changed"] == 1
    assert table["STALE"]["changed"] == 2
    assert table["STALE"]["changed_not_dropped"] == 1
    assert table["OK"]["changed"] == 2
    assert "vs_control_changed" in table["STALE"]
    assert "vs_control_changed" not in table["OK"]


def test_wilson_bounds():
    lo, hi = run.wilson(0, 100)
    assert lo == 0.0 and 0 < hi < 0.05
    lo, hi = run.wilson(50, 100)
    assert lo < 0.5 < hi
    assert run.wilson(0, 0) == (0.0, 0.0)


def test_compare_equal_rates_not_significant():
    s = run.compare(10, 100, 100, 1000)
    assert s["diff"] == pytest.approx(0)
    assert s["p"] == pytest.approx(1.0)
    assert s["ratio"] == pytest.approx(1.0)
    assert s["ratio_lo"] < 1 < s["ratio_hi"]


def test_compare_clear_difference():
    s = run.compare(300, 1000, 100, 1000)
    assert s["diff"] == pytest.approx(0.2)
    assert s["p"] < 1e-10
    assert s["ratio"] == pytest.approx(3.0)
    assert s["ratio_lo"] > 1
    assert s["diff_lo"] < s["diff"] < s["diff_hi"]


def test_compare_zero_cells_does_not_crash():
    s = run.compare(0, 50, 5, 500)
    assert s["ratio"] > 0 and s["ratio_hi"] > s["ratio_lo"]
    s = run.compare(0, 50, 0, 500)
    assert s["p"] == 1.0


# ---- recheck ----

AUDIT_T0 = {
    ("c1", "u1"): "LIVE_CONFLICT",
    ("c2", "u2"): "STALE",
    ("c3", "u3"): "STALE",
    ("c4", "u4"): "STALE",
    ("c5", "u5"): "LIVE_CONFLICT",
    ("c6", "u6"): "BENIGN_GAP",
    ("c7", "u7"): "OK",
    ("c8", "u8"): "OK",
}


def test_frozen_rows_sorted_and_filtered():
    rows = recheck.frozen_rows(AUDIT_T0)
    assert rows == sorted(rows)
    assert {r[2] for r in rows} == {"LIVE_CONFLICT", "STALE"}
    assert len(rows) == 5


def test_freeze_roundtrip_and_hash(tmp_path):
    rows = recheck.frozen_rows(AUDIT_T0)
    dest = tmp_path / "frozen.csv"
    digest = recheck.write_frozen(rows, dest)
    assert (tmp_path / "frozen.sha256").read_text().split()[0] == digest
    assert recheck.read_frozen(dest) == rows
    dest.write_text(dest.read_text() + "x,y,STALE\n")
    with pytest.raises(SystemExit, match="changed"):
        recheck.read_frozen(dest)
    assert recheck.read_frozen(dest, check_hash=False)[-1] == ("x", "y", "STALE")


def test_classify_outcomes():
    rows = recheck.frozen_rows(AUDIT_T0)
    new = {
        ("c1", "u1"): "LIVE_CONFLICT",  # same
        ("c2", "u2"): "OVERSHOOT",      # fixed
        # c3 gone                       # dropped
        ("c4", "u9"): "OK",             # reparented
        ("c5", "u5"): "STALE",          # moved (still flagged, other class)
    }
    res = recheck.classify(rows, new)
    assert dict(res["LIVE_CONFLICT"]) == {"same": 1, "moved": 1}
    assert dict(res["STALE"]) == {"fixed": 1, "dropped": 1, "reparented": 1}


def test_recheck_unchanged_has_zero_changes():
    rows = recheck.frozen_rows(AUDIT_T0)
    out = recheck.recheck(rows, dict(AUDIT_T0), dict(AUDIT_T0))
    assert out["frozen"] == 5
    assert out["total"]["changed"] == 0
    assert out["total"]["same"] == 5
    assert out["control_ok"]["changed"] == 0
    assert out["vs_control"]["p"] == pytest.approx(1.0)


def test_recheck_counts_changes_and_control():
    rows = recheck.frozen_rows(AUDIT_T0)
    new = {k: v for k, v in AUDIT_T0.items() if k not in {("c3", "u3"), ("c8", "u8")}}
    new[("c1", "u1")] = "OK"
    out = recheck.recheck(rows, new, AUDIT_T0)
    assert out["total"]["changed"] == 2  # c1 fixed, c3 dropped
    assert out["by_verdict"]["LIVE_CONFLICT"]["fixed"] == 1
    assert out["by_verdict"]["STALE"]["dropped"] == 1
    assert out["control_ok"] == {"n": 2, "same": 1, "dropped": 1, "changed": 1, "changed_pct": 50.0}


def test_shipped_frozen_file_matches_its_hash():
    frozen = TS / "frozen-20261208.csv"
    if not frozen.exists():
        pytest.skip("frozen file not present")
    rows = recheck.read_frozen(frozen)
    assert rows == sorted(rows)
    assert Counter(v for _, _, v in rows) == {"LIVE_CONFLICT": 110, "STALE": 2055}
