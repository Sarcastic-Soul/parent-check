"""MCP tools against the fixture store, called in-process."""

import pytest

from parent_check import mcp_server


@pytest.fixture()
def graph(fixture_store):
    g = mcp_server.Graph(fixture_store)
    mcp_server.G = g
    yield g
    g.run(lambda c: c.close())
    mcp_server.G = None


def test_tools_registered():
    import asyncio
    names = {t.name for t in asyncio.run(mcp_server.mcp.list_tools())}
    assert names == {"search_entity", "check_parent", "group_members", "what_if_remove",
                     "audit_summary", "run_cypher"}


def test_check_parent(graph):
    r = mcp_server.check_parent("f1")
    assert r["verdict"] == "LIVE_CONFLICT"
    assert mcp_server.check_parent("ZZ")["verdict"] == "NOT_IN_GRAPH"


def test_search_and_group(graph):
    assert mcp_server.search_entity("Alpha")[0]["lei"].startswith("A")
    assert mcp_server.group_members("A3")["chainCount"] == 2


def test_what_if_then_store_unchanged(graph):
    r = mcp_server.what_if_remove("A2")
    assert r["lose_direct_parent"] == 1
    assert mcp_server.audit_summary()["OK"] == 2


def test_run_cypher_read_only(graph):
    assert mcp_server.run_cypher("MATCH (e:Entity) RETURN count(e) AS n")[0]["n"] == 32
    assert "error" in mcp_server.run_cypher("MATCH (e:Entity) DETACH DELETE e")[0]
    assert "error" in mcp_server.run_cypher("MATCH (e:Entity RETURN e")[0]
