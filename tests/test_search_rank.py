"""Search ranking (search.cypher) and the fuzzy-hit rule (audit.fuzzy_closeness)."""

import pytest

from conftest import write_fixture_csvs
from parent_check import audit
from parent_check.build import import_store

ENTS = {
    # group head listed last by LEI order on purpose: it must win on group size, not on LEI
    "Z9": ("Acme Holdings plc", "ISSUED", ""),
    "A1": ("Acme Banking plc", "ISSUED", ""), "A2": ("Acme Funding plc", "ISSUED", ""),
    "A3": ("Acme Trading plc", "ISSUED", ""), "A4": ("Acme Leasing plc", "ISSUED", ""),
    "B1": ("Acme", "ISSUED", ""),  # name equals the query: beats the bigger group
    "M1": ("Myro AS", "ISSUED", ""),
    "Q1": ("Qux Holdings Limited", "ISSUED", ""),
}
DIRECT = [("A1", "Z9"), ("A2", "Z9"), ("A3", "A1"), ("A4", "A1")]
ULTIMATE = [("A1", "Z9"), ("A2", "Z9"), ("A3", "Z9"), ("A4", "Z9")]


@pytest.fixture(scope="module")
def rconn(tmp_path_factory):
    d = write_fixture_csvs(tmp_path_factory.mktemp("csv"), ENTS, DIRECT, ULTIMATE, [("A4", "A2")])
    store = tmp_path_factory.mktemp("store") / "rank.rl"
    import_store(d, store)
    c = audit.connect(store)
    yield c
    c.close()


def names(conn, text, n=10):
    return [h["name"] for h in audit.search(conn, text, n)]


def test_group_head_beats_its_subsidiaries(rconn):
    # equal text score; Acme Holdings has 4 ultimate + 2 direct children + 2 grandchildren
    rest = [n for n in names(rconn, "plc") if n != "Acme"]
    assert rest[0] == "Acme Holdings plc"
    assert rest.index("Acme Banking plc") < rest.index("Acme Funding plc")  # 2 children beats 0


def test_name_equal_to_query_comes_first(rconn):
    got = names(rconn, "Acme")
    assert got[0] == "Acme"
    assert got[1] == "Acme Holdings plc"  # then the group head, not the LEI order


def test_ranking_is_stable_and_limit_cuts_the_ranked_list(rconn):
    assert names(rconn, "plc", 1) == names(rconn, "plc", 10)[:1] == ["Acme Holdings plc"]


def test_fuzzy_drops_hits_with_no_close_word(rconn):
    # "hsbcc" is one typo from nothing here, "typo" is two edits from "myro": no hit, not MYRO AS
    hits, fuzzy = audit.search_ex(rconn, "Hsbcc typo", 10)
    assert fuzzy and hits == []
    hits, fuzzy = audit.search_ex(rconn, "Mnop typo", 10)
    assert fuzzy and hits == []


def test_fuzzy_keeps_close_hits_and_ranks_by_matched_letters(rconn):
    hits, fuzzy = audit.search_ex(rconn, "Acmee holdingz", 10)
    assert fuzzy and hits[0]["name"] == "Acme Holdings plc"  # both words close
    hits, fuzzy = audit.search_ex(rconn, "Acmee", 10)
    assert fuzzy and hits[0]["name"] == "Acme Holdings plc"  # same closeness: the group head wins
    assert "Myro AS" not in {h["name"] for h in hits}


@pytest.mark.parametrize("a,b,d", [("hsbcc", "hsbc", 1), ("alpah", "alpha", 1), ("typo", "myro", 2),
                                   ("wnd", "wind", 1), ("", "abc", 3), ("same", "same", 0),
                                   ("glenkeri", "glenkerie", 1)])
def test_edit_distance(a, b, d):
    assert audit.edit_distance(a, b) == d


@pytest.mark.parametrize("word,n", [("ab", 0), ("wnd", 0), ("typo", 1), ("hsbcc", 1), ("siemens", 1),
                                    ("glenkeri", 2), ("osterich", 2)])
def test_max_edits(word, n):
    assert audit.max_edits(word) == n


@pytest.mark.parametrize("tokens,name,want", [
    (["hsbcc"], "HSBC HOLDINGS PLC", (5, 1)),
    (["hsbcc", "typo"], "HSBC HOLDINGS PLC", (5, 1)),
    (["hsbcc", "typo"], "MYRO AS", None),
    (["hsbcc"], "HUBCO", None),
    (["glenkeri", "wnd"], "GLENKERIE WIND FARM LIMITED", (8, 1)),  # wnd is too short to fix: only glenkeri counts
    (["osterich"], "Siemens Aktiengesellschaft Österreich", (8, 2)),  # accents folded
    (["wnd"], "AIR PRODUCTS AND CHEMICALS", None),
])
def test_fuzzy_closeness_rule(tokens, name, want):
    assert audit.fuzzy_closeness(tokens, name) == want
