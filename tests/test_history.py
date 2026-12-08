"""Time travel (history.py): synthetic three-publish store checked against reference.py,
plus counts per date on the committed store/history.rl (skipped if absent)."""

import json
from collections import Counter
from pathlib import Path

import pytest
from history_fixtures import DATES, EXPECTED, KEYS, write_history_fixture

from parent_check import audit, history, reference

STORE = Path("store/history.rl")
CSV_ROOT = Path("data/csv")


# ---------------------------------------------------------------- synthetic

@pytest.fixture(scope="module")
def fixture_dirs(tmp_path_factory) -> list[Path]:
    return write_history_fixture(tmp_path_factory.mktemp("hcsv"))


@pytest.fixture(scope="module")
def hconn(fixture_dirs, tmp_path_factory):
    store = tmp_path_factory.mktemp("hstore") / "history.rl"
    info = history.build(fixture_dirs, store)
    assert [s["key"] for s in info["snapshots"]] == KEYS
    c = audit.connect(store)
    yield c
    c.close()


@pytest.mark.parametrize("i", range(3))
def test_parity_with_reference_per_snapshot(hconn, fixture_dirs, i):
    ref = reference.audit(fixture_dirs[i])
    assert history.verdicts(hconn, KEYS[i]) == ref


@pytest.mark.parametrize("i", range(3))
def test_expected_verdicts(hconn, i):
    got = history.verdicts(hconn, KEYS[i])
    want = {pair: v[i] for pair, v in EXPECTED.items() if v[i] is not None}
    assert got == want


def test_branch_gap_only_when_branch_data(hconn):
    # J2 is a branch of J9 only in the newest publish
    assert history.verdicts(hconn, KEYS[1])[("J1", "J9")] == "LIVE_CONFLICT"
    assert history.verdicts(hconn, KEYS[2])[("J1", "J9")] == "BRANCH_GAP"
    flags = {s["key"]: s["hasBranch"] for s in history.snapshots(hconn)}
    assert flags == {KEYS[0]: False, KEYS[1]: False, KEYS[2]: True}


def test_status_lapse_judged_on_that_date(hconn):
    # S2 is LAPSED from date 2 on: STALE then, LIVE_CONFLICT before
    assert [history.verdicts(hconn, k)[("S1", "S9")] for k in KEYS] == ["LIVE_CONFLICT", "STALE", "STALE"]


def test_exception_judged_on_that_date(hconn):
    assert [history.verdicts(hconn, k)[("C1", "C9")] for k in KEYS] == ["LIVE_CONFLICT", "BENIGN_GAP", "LIVE_CONFLICT"]


def test_summary_counts(hconn):
    s = history.summary(hconn, KEYS[0])
    assert s["checked"] == 8 and s["OK"] == 4 and s["LIVE_CONFLICT"] == 4
    assert s["as_of"] == DATES[0]


def test_resolve_snap(hconn):
    assert history.resolve_snap(hconn, "2026-02-01") == KEYS[1]
    assert history.resolve_snap(hconn, "20260301") == KEYS[2]
    assert history.resolve_snap(hconn, None) == KEYS[2]
    assert history.resolve_snap(hconn, "first") == KEYS[0]
    with pytest.raises(audit.PCError):
        history.resolve_snap(hconn, "2025-01-01")


def test_group_diff_removed_link_makes_live_conflict(hconn):
    d = history.group_diff(hconn, "L3", KEYS[0], KEYS[2])
    assert (d["members_from"], d["members_to"]) == (2, 0)
    assert {x["lei"] for x in d["removed"]} == {"L1", "L2"} and d["added"] == []
    assert [(x["child"], x["parent"]) for x in d["links_removed"]] == [("L2", "L3")]
    assert [(x["child"], x["parent"]) for x in d["links_added"]] == [("L2", "L4")]
    assert {(c["child"], c["from"], c["to"]) for c in d["verdict_changes"]} == {
        ("L1", "OK", "LIVE_CONFLICT"), ("L2", "OK", "LIVE_CONFLICT")}
    # both still name L3 as ultimate parent
    assert d["claimants_from"] == d["claimants_to"] == 2
    assert d["verdict_counts_to"] == {"LIVE_CONFLICT": 2}


def test_group_diff_added_link(hconn):
    d = history.group_diff(hconn, "M9", KEYS[0], KEYS[1])
    assert {x["lei"] for x in d["added"]} == {"M1", "M2"} and d["removed"] == []
    assert [(x["child"], x["parent"]) for x in d["links_added"]] == [("M2", "M9")]
    assert d["verdict_changes"] == [{"child": "M1", "ultimate": "M9", "from": "LIVE_CONFLICT", "to": "OK",
                                     "name": "Mike Sub", "ultimate_name": "Mike Group"}]


def test_group_diff_unchanged_group_is_empty(hconn):
    d = history.group_diff(hconn, "A3", KEYS[0], KEYS[2])
    assert d["added"] == d["removed"] == d["links_added"] == d["links_removed"] == d["verdict_changes"] == []
    assert d["members_from"] == d["members_to"] == 2


def test_entity_history(hconn):
    h = history.entity_history(hconn, "S1")
    assert [s["verdicts"] for s in h["snapshots"]] == [{"S9": "LIVE_CONFLICT"}, {"S9": "STALE"}, {"S9": "STALE"}]
    assert h["snapshots"][1]["directParents"][0]["regStatus"] == "LAPSED"
    n = history.entity_history(hconn, "N1")
    assert [s["present"] for s in n["snapshots"]] == [False, False, True]
    assert n["changes"][-1]["presence"] == "appeared"
    lima = history.entity_history(hconn, "L2")
    ch = lima["changes"][0]
    assert ch["direct_parents"] == {"added": ["L4"], "removed": ["L3"]}
    assert ch["verdicts"] == [{"L3": "OK"}, {"L3": "LIVE_CONFLICT"}]
    assert history.format_entity(lima)


def test_cli_json(hconn, fixture_dirs, tmp_path, capsys):
    store = tmp_path / "h.rl"
    assert history.main(["build", "--csv", *map(str, fixture_dirs), "--store", str(store), "--json"]) == 0
    capsys.readouterr()
    assert history.main(["--store", str(store), "audit", "--as-of", "2026-03-01", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["BRANCH_GAP"] == 1 and out["OK"] == 4
    assert history.main(["diff", "Lima Group", "--from", "2026-01-01", "--to", "2026-03-01",
                         "--store", str(store), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["members_to"] == 0
    assert history.main(["entity", "Lima Funds", "--store", str(store)]) == 0
    assert "Lima Funds" in capsys.readouterr().out


def test_build_refuses_overwrite(fixture_dirs, tmp_path):
    store = tmp_path / "h.rl"
    history.build(fixture_dirs, store)
    with pytest.raises(SystemExit):
        history.build(fixture_dirs, store)
    history.build(fixture_dirs, store, force=True)


# --------------------------------------------------------------- real store

real = pytest.mark.skipif(not STORE.exists(), reason="store/history.rl not built")

# main store counts at the newest publish (README) and the dates it holds
LATEST = {"OK": 115351, "OVERSHOOT": 257, "BENIGN_GAP": 2589, "BRANCH_GAP": 16,
          "STALE": 2051, "LIVE_CONFLICT": 98, "CYCLE": 4}


@pytest.fixture(scope="module")
def real_conn():
    c = audit.connect(STORE)
    yield c
    c.close()


@real
def test_real_snapshots(real_conn):
    snaps = history.snapshots(real_conn)
    assert [s["date"] for s in snaps] == ["2026-09-09", "2026-11-08", "2026-12-08"]
    assert [s["hasBranch"] for s in snaps] == [False, False, True]


@real
@pytest.mark.parametrize("which", [0, 1, 2])
def test_real_counts_match_reference(real_conn, which):
    snaps = history.snapshots(real_conn)
    d = CSV_ROOT / snaps[which]["stamp"]
    if not d.exists():
        pytest.skip(f"{d} not present")
    got = history.verdicts(real_conn, snaps[which]["key"])
    ref = reference.audit(d)
    assert len(got) == len(ref)
    bad = {k: (ref[k], got.get(k)) for k in ref if ref[k] != got.get(k)}
    assert not bad, f"{len(bad)} mismatches, e.g. {list(bad.items())[:5]}"
    if which == 2:
        assert dict(Counter(got.values())) == LATEST
