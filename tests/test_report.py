"""pc report: the analyst export of LIVE_CONFLICT records."""

import csv
import json
import tempfile
from pathlib import Path

import pytest

from parent_check import audit, cli, report

ROOT = Path(__file__).resolve().parents[1]
REAL_STORE = ROOT / "store" / "gleif.rl"


def scratch_dirs() -> set[Path]:
    return set(Path(tempfile.gettempdir()).glob(f"{audit.SCRATCH_PREFIX}*"))


@pytest.fixture()
def evidence(tmp_path) -> Path:
    p = tmp_path / "evidence.csv"
    p.write_text("lei,ultimate,child_name,ultimate_name,label,reason,sources,api_changed\n"
                 "F1,F9,Phi Sub,Phi Elsewhere,MISSING_LINK,Owner link missing,https://a.example https://b.example,no\n",
                 encoding="utf-8")
    return p


def test_build_on_fixture(fixture_store, evidence):
    conn = audit.connect(fixture_store)
    scratch_path = audit.scratch_copy(fixture_store)
    scratch = audit.connect(scratch_path, read_only=False)
    try:
        rows = report.build(conn, scratch, evidence)
    finally:
        scratch.close()
        conn.close()
    assert [r["lei"] for r in rows] == ["F1", "H1"]  # the two LIVE_CONFLICT cases, nothing else
    f1, h1 = rows
    assert (f1["ultimate_lei"], f1["chain_top_lei"], f1["stops_at"]["lei"]) == ("F9", "F2", "F2")
    assert [n["lei"] for n in f1["chain"]] == ["F1", "F2"]
    assert f1["link"]["lei"] == "F9" and f1["link"]["resolves_this_row"] and f1["link"]["resolves_total"] == 1
    assert f1["link"]["new_conflicts"] == 0
    assert f1["evidence"] == {"label": "MISSING_LINK", "reason": "Owner link missing",
                              "sources": ["https://a.example", "https://b.example"]}
    assert h1["evidence"] is None and h1["stops_at"]["directException"] == "NON_PUBLIC"
    assert {r["group"] for r in rows} == {1, 2}


def test_run_writes_both_files(fixture_store, evidence, tmp_path):
    before = scratch_dirs()
    out = tmp_path / "out"
    res = report.run(fixture_store, out, evidence_csv=evidence)
    assert (res["rows"], res["groups"], res["with_evidence"]) == (2, 2, 1)
    md = (out / "live-conflicts-unknown.md").read_text(encoding="utf-8")
    assert "LIVE_CONFLICT" in md and "not proof" in md and "Phi Sub [F1]" in md
    assert "Owner link missing" in md and "https://a.example" in md
    with open(out / "live-conflicts-unknown.csv", newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert [r["lei"] for r in rows] == ["F1", "H1"]
    assert list(rows[0]) == report.CSV_COLUMNS
    assert rows[0]["suggested_link_lei"] == "F9" and rows[0]["link_resolves_this_row"] == "yes"
    assert rows[0]["stops_at_lei"] == "F2" and rows[1]["stops_at_exception"] == "NON_PUBLIC"
    assert rows[0]["source_urls"] == "https://a.example https://b.example" and rows[1]["source_label"] == ""
    assert scratch_dirs() <= before  # the scratch copy is gone


def test_cli_report_format_and_errors(fixture_store, tmp_path, capsys):
    out = tmp_path / "r"
    cli.main(["--store", str(fixture_store), "report", "--out", str(out), "--format", "csv"])
    assert [p.suffix for p in out.iterdir()] == [".csv"]
    assert "2 unexplained conflicts in 2 groups" in capsys.readouterr().out
    cli.main(["report", "--store", str(fixture_store), "--out", str(out), "--json"])
    assert json.loads(capsys.readouterr().out)["rows"] == 2
    with pytest.raises(SystemExit) as e:
        cli.main(["--store", str(fixture_store), "report", "--out", str(out), "--format", "pdf"])
    assert "--format" in e.value.code


def test_store_is_not_modified(fixture_store, tmp_path):
    before = fixture_store.read_bytes()
    report.run(fixture_store, tmp_path / "o", formats=["md"], evidence_csv=None)
    assert fixture_store.read_bytes() == before


@pytest.mark.slow
@pytest.mark.skipif(not REAL_STORE.exists(), reason="store/gleif.rl not present")
def test_real_report_has_98_rows(tmp_path):
    res = report.run(REAL_STORE, tmp_path)
    assert res["rows"] == 98 and res["with_evidence"] == 40
    with open(tmp_path / "live-conflicts-20261208.csv", newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 98 and len({r["lei"] + r["reported_ultimate_lei"] for r in rows}) == 98
    assert sum(1 for r in rows if r["suggested_link_lei"]) >= 97
    assert (tmp_path / "live-conflicts-20261208.md").read_text(encoding="utf-8").count("\n### ") == 98
