"""Registry -> offline analyst -> push back, end to end against `relate serve --http`.

The registry is a clone of the small fixture store served on a free port (a stand-in
for Neo4j/Aura: same HTTP Query API v2). Skipped when the `relate` CLI is missing.
"""

import json
import shutil
import socket
import subprocess
import time
import urllib.request

import pytest

from parent_check import audit, sync

pytestmark = pytest.mark.skipif(shutil.which("relate") is None, reason="relate CLI not installed")

USER, PW = "demo", "demopw"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _relate(*args):
    subprocess.run(["relate", *args], check=True, capture_output=True, env={**__import__("os").environ, "DO_NOT_TRACK": "1"})


@pytest.fixture(scope="module")
def full_copy(fixture_store, tmp_path_factory):
    """Private copy of the 'full register' for parity checks (the served copy is locked)."""
    p = tmp_path_factory.mktemp("full") / "full.rl"
    _relate("clone", str(fixture_store), str(p))
    c = audit.connect(p)
    yield c
    c.close()


@pytest.fixture(scope="module")
def registry(fixture_store, tmp_path_factory):
    d = tmp_path_factory.mktemp("registry")
    store = d / "registry.rl"
    _relate("clone", str(fixture_store), str(store))
    _relate("-d", str(store), "CREATE CONSTRAINT entity_lei IF NOT EXISTS FOR (e:Entity) REQUIRE e.lei IS UNIQUE")
    _relate("-d", str(store), "CREATE CONSTRAINT finding_id IF NOT EXISTS FOR (f:Finding) REQUIRE f.id IS UNIQUE")
    port = _free_port()
    proc = subprocess.Popen(["relate", "serve", "-d", str(store), "--http", str(port), "--auth", f"{USER}:{PW}"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            env={**__import__("os").environ, "DO_NOT_TRACK": "1"})
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(url + "/", timeout=1).read()
                break
            except OSError:
                if proc.poll() is not None:
                    pytest.fail("relate serve exited")
                time.sleep(0.1)
        else:
            pytest.fail("relate serve did not start")
        yield {"NEO4J_URI": url, "NEO4J_USERNAME": USER, "NEO4J_PASSWORD": PW, "NEO4J_DATABASE": "neo4j"}
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_pull_query_is_bounded():
    q = sync.pull_query(7)
    assert "*1..7" in q and "*0..7" in q and q.count("RETURN x, r, p") == 2
    with pytest.raises(ValueError):
        sync.pull_query(0)
    with pytest.raises(ValueError):
        sync.pull_query("50; MATCH (n) DETACH DELETE n")  # int() refuses it


def test_missing_credentials(tmp_path, monkeypatch):
    for k in ("NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(sync.SyncError, match="credentials missing"):
        sync.pull_group("B2", tmp_path / "x.rl")


@pytest.mark.parametrize("head", ["A3", "B2", "C9", "D9", "E9", "F9", "G2", "H9"])
def test_pulled_group_equals_full_store(head, registry, full_copy, tmp_path):
    dest = tmp_path / f"{head}.rl"
    res = sync.pull_group(head, dest, env=registry)
    assert res["nodes"] > 0 and res["rels"] > 0
    pulled = audit.connect(dest)
    try:
        assert sync.group_leis(pulled, head) == sync.group_leis(full_copy, head)
        assert sync.group_verdicts(pulled, head) == sync.group_verdicts(full_copy, head)
        assert sync.group_verdicts(pulled, head)  # not vacuous
    finally:
        pulled.close()


def test_pull_is_a_slice_not_the_whole_register(registry, full_copy, tmp_path):
    total = next(iter(full_copy.execute("MATCH (e:Entity) RETURN count(e) AS n")))["n"]
    res = sync.pull_group("B2", tmp_path / "b2.rl", env=registry)
    assert 0 < res["nodes"] < total


def test_empty_pull_is_an_error(registry, tmp_path):
    dest = tmp_path / "none.rl"
    with pytest.raises(sync.SyncError, match="empty pull"):
        sync.pull_group("ZZ999", dest, env=registry)
    assert not dest.exists()


def test_pull_needs_new_destination(registry, tmp_path):
    dest = tmp_path / "again.rl"
    sync.pull_group("B2", dest, env=registry)
    with pytest.raises(sync.SyncError, match="exists"):
        sync.pull_group("B2", dest, env=registry)


def test_check_offline_writes_findings_only_for_non_ok(registry, tmp_path):
    ok = tmp_path / "a3.rl"
    sync.pull_group("A3", ok, env=registry)
    out = sync.check_offline(ok)
    assert out["verdicts"] == {"OK": 2} and out["findings"] == 0

    bad = tmp_path / "f9.rl"
    sync.pull_group("F9", bad, env=registry)
    out = sync.check_offline(bad)
    assert out["verdicts"] == {"LIVE_CONFLICT": 1} and out["findings"] == 1
    c = audit.connect(bad)
    try:
        f = list(c.execute("MATCH (f:Finding)-[:ABOUT]->(e:Entity) RETURN f, e.lei AS lei"))
    finally:
        c.close()
    assert len(f) == 1 and f[0]["lei"] == "F1"
    assert f[0]["f"]["verdict"] == "LIVE_CONFLICT" and f[0]["f"]["tool"] == "parent-check"
    assert f[0]["f"]["reason"] and f[0]["f"]["checkedAt"].endswith("Z")
    # re-run replaces, does not duplicate
    assert sync.check_offline(bad)["findings"] == 1


def test_end_to_end_pull_check_push(registry, tmp_path, full_copy):
    dest = tmp_path / "b2.rl"
    sync.pull_group("B2", dest, env=registry)
    chk = sync.check_offline(dest)
    assert chk["verdicts"] == {"OVERSHOOT": 1} and chk["findings"] == 1

    # an offline edit to an Entity must not leak into the registry
    import relate
    c = relate.connect(str(dest))
    c.execute("MATCH (e:Entity {lei: 'B1'}) SET e.name = 'EDITED OFFLINE'")
    c.close()

    # dry run: plan only, registry unchanged
    plan = sync.push_findings(dest, dry_run=True, env=registry)
    assert plan["dryRun"] is True and plan["rowsSent"] == 0
    assert {e["entity"] for e in plan["entities"]} >= {"Finding", "(Finding)-[:ABOUT]->(Entity)"}
    assert sync.findings_in_registry(env=registry) == []

    # real push
    rep = sync.push_findings(dest, dry_run=False, env=registry)
    assert rep["dryRun"] is False and rep["rowsSent"] >= 2
    seen = sync.findings_in_registry(env=registry)
    assert [(s["lei"], s["verdict"]) for s in seen] == [("B1", "OVERSHOOT")]
    assert seen[0]["reason"] and seen[0]["checkedAt"]

    # idempotent: pushing again does not duplicate
    sync.push_findings(dest, dry_run=False, env=registry)
    assert len(sync.findings_in_registry(env=registry)) == 1

    # registry Entity untouched by the offline edit (Entity=skip), no extra nodes made
    def remote(stmt):
        req = urllib.request.Request(
            registry["NEO4J_URI"] + "/db/neo4j/query/v2", json.dumps({"statement": stmt}).encode(),
            {"Content-Type": "application/json",
             "Authorization": "Basic " + __import__("base64").b64encode(f"{USER}:{PW}".encode()).decode()})
        return json.load(urllib.request.urlopen(req))["data"]["values"]

    assert remote("MATCH (e:Entity {lei:'B1'}) RETURN e.name") == [["Beta Sub"]]
    total = next(iter(full_copy.execute("MATCH (e:Entity) RETURN count(e) AS n")))["n"]
    assert remote("MATCH (e:Entity) RETURN count(e)") == [[total]]


def test_cli_run(registry, tmp_path, capsys, monkeypatch):
    for k, v in registry.items():
        monkeypatch.setenv(k, v)
    assert sync.main(["run", "D9", "--dest", str(tmp_path / "d9.rl")]) == 0
    capsys.readouterr()
    assert sync.main(["pull", "ZZ999", "--dest", str(tmp_path / "z.rl")]) == 1
    assert "empty pull" in capsys.readouterr().err
