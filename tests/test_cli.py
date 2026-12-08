"""pc command line: error paths, flags after the subcommand, and the new connect command."""

import json
from pathlib import Path

import pytest

from parent_check import audit, cli

NOT_FOUND = "ZZZZZZZZZZZZZZZZZZ00"  # shaped like a LEI, in no graph


def run(store, *argv):
    cli.main(["--store", str(store), *argv])


def fails(store, capsys, *argv) -> str:
    with pytest.raises(SystemExit) as e:
        run(store, *argv)
    assert isinstance(e.value.code, str), "must exit with a one-line message, not a traceback"
    return e.value.code


def test_json_flag_after_subcommand(fixture_store, capsys):
    cli.main(["check", "F1", "--json", "--store", str(fixture_store)])
    out = json.loads(capsys.readouterr().out)
    assert out["verdict"] == "LIVE_CONFLICT"
    cli.main(["--json", "--store", str(fixture_store), "check", "F1"])  # before still works
    assert json.loads(capsys.readouterr().out)["verdict"] == "LIVE_CONFLICT"
    cli.main(["audit", "--store", str(fixture_store), "--json"])
    assert json.loads(capsys.readouterr().out)["checked"] == 11


def test_group_unknown_lei(fixture_store, capsys):
    assert "not in the ownership graph" in fails(fixture_store, capsys, "group", NOT_FOUND)


def test_check_unknown_lei(fixture_store, capsys):
    assert "not in the ownership graph" in fails(fixture_store, capsys, "check", NOT_FOUND)


def test_whatif_unknown_lei(fixture_store, capsys):
    msg = fails(fixture_store, capsys, "whatif", NOT_FOUND)
    assert "not in the ownership graph" in msg


def test_name_with_no_match(fixture_store, capsys):
    assert "no entity matches" in fails(fixture_store, capsys, "check", "qqqqqqqq")


@pytest.mark.parametrize("text", ["Alpha (", "+alpha", "alpha: sub", "[x]", "alpha AND"])
def test_search_odd_input_does_not_crash(fixture_store, capsys, text):
    run(fixture_store, "search", text)  # no ProgrammingError
    capsys.readouterr()


@pytest.mark.parametrize("text", ["", "AND", "()", "OR"])
def test_search_empty_is_a_clear_error(fixture_store, capsys, text):
    assert "empty search" in fails(fixture_store, capsys, "search", text)


def test_search_negative_limit_and_words_without_quotes(fixture_store, capsys):
    run(fixture_store, "--json", "search", "alpha", "--limit", "-1")
    assert len(json.loads(capsys.readouterr().out)) == 1
    run(fixture_store, "--json", "search", "gamma", "osterreich")  # several words, no quotes needed
    assert any(h["lei"] == "C9" for h in json.loads(capsys.readouterr().out))


def test_search_typo(fixture_store, capsys):
    run(fixture_store, "--json", "search", "Alpah")
    assert json.loads(capsys.readouterr().out)[0]["lei"].startswith("A")


def test_search_typo_with_no_close_word_finds_nothing(fixture_store, capsys):
    run(fixture_store, "--json", "search", "Alpah", "zzqx")  # one close word is enough
    assert json.loads(capsys.readouterr().out)[0]["lei"].startswith("A")
    run(fixture_store, "--json", "search", "Qwerty", "zzqx")  # no word is close to any name: no junk list
    assert json.loads(capsys.readouterr().out) == []


def test_connect(fixture_store, capsys):
    run(fixture_store, "--json", "connect", "A1", "A3")
    r = json.loads(capsys.readouterr().out)
    assert r["hops"] == 2 and r["common_owner"]["lei"] == "A3"
    run(fixture_store, "connect", "A1", "F1")
    assert "not connected" in capsys.readouterr().out
    assert "not in the ownership graph" in fails(fixture_store, capsys, "connect", "A1", NOT_FOUND)


def test_whatif_ultimate_parent_label(fixture_store, capsys):
    run(fixture_store, "whatif", "C9")
    out = capsys.readouterr().out
    assert "no longer audited (parent record removed)" in out
    assert "not on its chain: 2" in out


def test_missing_store_is_one_line(tmp_path, capsys):
    assert "store not found" in fails(tmp_path / "nope.rl", capsys, "audit")
    assert "store not found" in fails(tmp_path / "nope.rl", capsys, "whatif", "A1")


def test_missing_relate_cli_is_one_line(fixture_store, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(audit.shutil, "which", lambda name: None)
    monkeypatch.setattr(audit.Path, "home", lambda: tmp_path)
    assert "`relate` CLI not found" in fails(fixture_store, capsys, "whatif", "A2")


def test_relate_cli_falls_back_to_local_bin(tmp_path, monkeypatch):
    (tmp_path / ".local" / "bin").mkdir(parents=True)
    exe = tmp_path / ".local" / "bin" / "relate"
    exe.write_text("")
    monkeypatch.setattr(audit.shutil, "which", lambda name: None)
    monkeypatch.setattr(audit.Path, "home", lambda: tmp_path)
    assert audit.relate_cli() == str(exe)


def test_default_store_resolves_against_repo_root(tmp_path, monkeypatch):
    monkeypatch.delenv("PARENT_CHECK_STORE", raising=False)
    monkeypatch.chdir(tmp_path)  # no store/gleif.rl here
    assert audit._default_store() == Path(audit.__file__).resolve().parents[2] / "store" / "gleif.rl"
    monkeypatch.setenv("PARENT_CHECK_STORE", "/x/y.rl")
    assert audit._default_store() == Path("/x/y.rl")


def test_failed_clone_is_one_line_and_leaves_no_dir(fixture_store, tmp_path, monkeypatch):
    import tempfile

    fake = tmp_path / "relate"
    fake.write_text("#!/bin/sh\necho 'boom' >&2\nexit 3\n")
    fake.chmod(0o755)
    monkeypatch.setattr(audit, "relate_cli", lambda: str(fake))
    import os

    pattern = f"{audit.SCRATCH_PREFIX}{os.getpid()}-*"
    before = set(Path(tempfile.gettempdir()).glob(pattern))
    with pytest.raises(audit.PCError, match="relate clone failed.*boom"):
        audit.scratch_copy(fixture_store)
    assert set(Path(tempfile.gettempdir()).glob(pattern)) <= before


def test_suggest_and_add_link(fixture_store, capsys):
    run(fixture_store, "suggest", "F1")
    out = capsys.readouterr().out
    assert "link to Phi Elsewhere [F9]" in out and "pc whatif --add-link F2 F9" in out
    run(fixture_store, "--json", "whatif", "--add-link", "F2", "F9")
    r = json.loads(capsys.readouterr().out)
    assert r["conflicts_resolved"] >= 1 and r["rolled_back"]


def test_whatif_needs_target(fixture_store, capsys):
    assert "--add-link" in fails(fixture_store, capsys, "whatif")
    assert fails(fixture_store, capsys, "whatif", "--add-link", "F2", "F2")


def test_history_subcommand_errors_cleanly(tmp_path, capsys):
    assert cli.main.__module__  # pc history dispatches to history.main
    with pytest.raises(SystemExit) as e:
        cli.main(["history", "--store", str(tmp_path / "missing.rl"), "snapshots"])
    assert e.value.code == 1
