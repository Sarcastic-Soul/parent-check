"""Scratch copies of the store must not pile up in /tmp (they are 16 MB each)."""

import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

PREFIX = "parent-check-scratch-"


def _mine(pid: int) -> list[Path]:
    return list(Path(tempfile.gettempdir()).glob(f"{PREFIX}{pid}-*"))


def _start(store: Path) -> subprocess.Popen:
    p = subprocess.Popen([sys.executable, "-m", "parent_check.mcp_server", "--store", str(store)],
                         stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         env=os.environ | {"DO_NOT_TRACK": "1"})
    for _ in range(600):  # up to 60 s: `relate clone` is slow on a loaded machine
        if _mine(p.pid) and any(d.glob("scratch.rl") for d in _mine(p.pid)):
            return p
        time.sleep(0.1)
    p.kill()
    pytest.fail("server did not create its scratch copy")


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGHUP])
def test_scratch_removed_on_signal(fixture_store, sig):
    p = _start(fixture_store)
    p.send_signal(sig)
    p.wait(timeout=60)
    assert _mine(p.pid) == []


def test_stale_scratch_swept_after_kill(fixture_store):
    p = _start(fixture_store)
    p.kill()
    p.wait(timeout=60)
    assert _mine(p.pid)  # SIGKILL leaves it behind
    q = _start(fixture_store)  # next start sweeps copies of dead processes
    assert _mine(p.pid) == []
    q.send_signal(signal.SIGTERM)
    q.wait(timeout=60)
    assert _mine(q.pid) == []


def test_clone_in_unreadable_format_falls_back_to_plain_copy(fixture_store, monkeypatch, capsys):
    """A newer `relate` CLI can clone into a format the installed relate-db cannot read
    (seen when CI got CLI 1.6.0 with relate-db 1.5.0). The copy must still be usable."""
    from parent_check import audit

    def too_new(*a, **k):
        raise RuntimeError("storage error: unsupported snapshot version 9")

    monkeypatch.setattr(audit.relate, "connect", too_new)
    dest = audit.scratch_copy(fixture_store)
    assert dest.read_bytes() == Path(fixture_store).read_bytes()
    assert "plain copy" in capsys.readouterr().err


def test_other_open_errors_keep_the_clone(fixture_store, monkeypatch):
    from parent_check import audit

    def busy(*a, **k):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(audit.relate, "connect", busy)
    assert audit._opens(Path(fixture_store)) is True
