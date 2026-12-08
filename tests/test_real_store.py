"""Checks on the committed store (store/gleif.rl). Skipped if the store is absent.

The parity test needs nothing but the store: it dumps entities and edges from it into
the CSV shape reference.py reads, so it runs on a fresh clone. (If data/csv is present
a second test also checks the store against the CSVs it was built from.)
"""

import csv
import json
import time
from collections import Counter
from pathlib import Path

import pytest

from parent_check import audit, mcp_server, reference

ROOT = Path(__file__).resolve().parent.parent
STORE = ROOT / "store" / "gleif.rl"
INFO = STORE.with_suffix(".json")
TATA_SONS = "335800YLT7FVL71YN622"
pytestmark = pytest.mark.skipif(not STORE.exists(), reason="store/gleif.rl not built")


@pytest.fixture(scope="module")
def real_conn():
    c = audit.connect(STORE)
    yield c
    c.close()


@pytest.fixture(scope="module")
def cypher_verdicts(real_conn):
    return audit.verdicts(real_conn)


def dump_csvs(conn, d: Path) -> Path:
    """Write the store back out as entities/direct/ultimate/branch CSVs (reference.load's input)."""
    def write(name, head, rows):
        with open(d / name, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(head)
            w.writerows(rows)

    q = conn.execute
    write("entities.csv", ["lei:ID(Entity)", "regStatus:string", "directException:string"],
          ((r["lei"], r["reg"] or "", r["exc"] or "") for r in q(
              "MATCH (e:Entity) RETURN e.lei AS lei, e.regStatus AS reg, e.directException AS exc")))
    for name, rel in (("direct", "DIRECT_PARENT"), ("ultimate", "ULTIMATE_PARENT"), ("branch", "BRANCH_OF")):
        write(f"{name}.csv", [":START_ID(Entity)", ":END_ID(Entity)"],
              ((r["a"], r["b"]) for r in q(f"MATCH (a:Entity)-[:{rel}]->(b:Entity) RETURN a.lei AS a, b.lei AS b")))
    return d


def test_counts_match_build_report(real_conn):
    stats = json.loads(INFO.read_text())["stats"]
    n = next(iter(real_conn.execute("MATCH (e:Entity) RETURN count(e) AS n")))["n"]
    d = next(iter(real_conn.execute("MATCH ()-[r:DIRECT_PARENT]->() RETURN count(r) AS n")))["n"]
    u = next(iter(real_conn.execute("MATCH ()-[r:ULTIMATE_PARENT]->() RETURN count(r) AS n")))["n"]
    assert (n, d, u) == (stats["entities"], stats["direct"], stats["ultimate"])


def test_parity_with_reference_offline(real_conn, cypher_verdicts, tmp_path):
    """Cypher vs the pure-Python oracle on every pair, using only the committed store."""
    t = time.time()
    ref = reference.audit(dump_csvs(real_conn, tmp_path))
    took = time.time() - t
    assert len(ref) == len(cypher_verdicts) > 100_000
    diff = {k: (ref[k], cypher_verdicts.get(k)) for k in ref if ref[k] != cypher_verdicts.get(k)}
    assert not diff, f"{len(diff)} mismatches, e.g. {list(diff.items())[:5]}"
    assert took < 60, f"offline parity took {took:.0f} s"


def test_parity_with_source_csv(cypher_verdicts):
    dirs = sorted((ROOT / "data" / "csv").glob("*")) if (ROOT / "data" / "csv").exists() else []
    if not dirs:
        pytest.skip("data/csv not present (only needed to check the store against its source)")
    ref = reference.audit(dirs[-1])
    assert ref == cypher_verdicts


def test_every_flag_has_a_verdict(cypher_verdicts):
    cnt = Counter(cypher_verdicts.values())
    assert set(cnt) <= {"OK", "OVERSHOOT", "CYCLE", "BENIGN_GAP", "BRANCH_GAP", "STALE", "LIVE_CONFLICT"}
    assert cnt["OK"] > 0.9 * len(cypher_verdicts)


def test_verdict_counts_are_the_published_ones(cypher_verdicts):
    assert dict(Counter(cypher_verdicts.values())) == {
        "OK": 115351, "OVERSHOOT": 257, "BENIGN_GAP": 2589, "BRANCH_GAP": 16,
        "STALE": 2051, "LIVE_CONFLICT": 98, "CYCLE": 4}


def test_name_index_folds_accents_and_constraint_exists(real_conn):
    names = {h["name"] for h in audit.search(real_conn, "osterreich siemens", 10)}
    assert "Siemens Aktiengesellschaft Österreich" in names
    assert any("GLENKERIE" in h["name"].upper() for h in audit.search(real_conn, "glenkeri wnd"))
    idx = {r["name"]: r for r in real_conn.execute("SHOW INDEXES")}
    assert idx["entity_lei"]["owningConstraint"] == "entity_lei"


def test_connect_siblings_under_tata_sons(real_conn):
    r = audit.connect_path(real_conn, "3358002W3OFYH6ZY5F54", "33580031MFB4V8WOMG30")
    assert r["hops"] == 2 and r["common_owner"]["lei"] == TATA_SONS
    r = audit.connect_path(real_conn, "3358002W3OFYH6ZY5F54", "21380018R31CY58TNW27")  # Glenkerie
    assert r["connected"] is False


def test_whatif_on_an_ultimate_parent():
    """Removing Tata Sons used to print `verdicts after: {}` and null changes."""
    from parent_check import whatif

    conn = audit.connect(audit.scratch_copy(STORE), read_only=False)
    try:
        r = whatif.remove_parent_conn(conn, TATA_SONS)
    finally:
        conn.close()
    assert r["verdicts_after"] == {whatif.REMOVED: sum(r["verdicts_before"].values())}
    assert r["affected"] == r["entities_below"] + r["field_only_children"] > r["entities_below"]
    assert all(v[1] == whatif.REMOVED for v in r["changed"].values())
    assert not any(v[1] is None for v in r["changed"].values())


def test_mcp_graph_on_real_store_blocks_writes():
    g = mcp_server.Graph(STORE)
    mcp_server.G = g
    try:
        assert "read-only" in mcp_server.run_cypher("INSERT (:X {a: 1})")[0]["error"]
        n = mcp_server.run_cypher(f"MATCH (e:Entity {{lei: '{TATA_SONS}'}}) RETURN e")[0]["e"]
        assert n["properties"]["name"] == "TATA SONS PRIVATE LIMITED"
    finally:
        g.close()
        mcp_server.G = None
