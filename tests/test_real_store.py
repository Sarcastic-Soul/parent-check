"""Checks on the committed store (store/gleif.rl). Skipped if the store is absent.

The parity test also needs the CSVs it was built from (data/csv/<stamp>/), which
`python -m parent_check.fetch && python -m parent_check.build` recreates.
"""

import json
from collections import Counter
from pathlib import Path

import pytest

from parent_check import audit, reference

STORE = Path("store/gleif.rl")
INFO = STORE.with_suffix(".json")
pytestmark = pytest.mark.skipif(not STORE.exists(), reason="store/gleif.rl not built")


@pytest.fixture(scope="module")
def real_conn():
    c = audit.connect(STORE)
    yield c
    c.close()


@pytest.fixture(scope="module")
def cypher_verdicts(real_conn):
    return audit.verdicts(real_conn)


def test_counts_match_build_report(real_conn):
    stats = json.loads(INFO.read_text())["stats"]
    n = next(iter(real_conn.execute("MATCH (e:Entity) RETURN count(e) AS n")))["n"]
    d = next(iter(real_conn.execute("MATCH ()-[r:DIRECT_PARENT]->() RETURN count(r) AS n")))["n"]
    u = next(iter(real_conn.execute("MATCH ()-[r:ULTIMATE_PARENT]->() RETURN count(r) AS n")))["n"]
    assert (n, d, u) == (stats["entities"], stats["direct"], stats["ultimate"])


def test_parity_with_reference(cypher_verdicts):
    stamp = json.loads(INFO.read_text())["source"].get("publish_date", "")
    dirs = sorted(Path("data/csv").glob("*")) if Path("data/csv").exists() else []
    if not dirs:
        pytest.skip("data/csv not present; run fetch + build to enable the parity test")
    ref = reference.audit(dirs[-1])
    assert len(ref) == len(cypher_verdicts)
    diff = {k: (ref[k], cypher_verdicts.get(k)) for k in ref if ref[k] != cypher_verdicts.get(k)}
    assert not diff, f"{len(diff)} mismatches, e.g. {list(diff.items())[:5]} (store from {stamp})"


def test_every_flag_has_a_verdict(cypher_verdicts):
    cnt = Counter(cypher_verdicts.values())
    assert set(cnt) <= {"OK", "OVERSHOOT", "CYCLE", "BENIGN_GAP", "BRANCH_GAP", "STALE", "LIVE_CONFLICT"}
    assert cnt["OK"] > 0.9 * len(cypher_verdicts)
