"""Re-run the `pc` commands listed in the README under "First results".

Install lines, the `pytest` line and anything that is not a `.venv/bin/pc ...` line are skipped.
Each command must exit 0 and print something. Needs the committed store/gleif.rl and store/history.rl.
"""

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
SLOW = {"audit", "whatif", "suggest", "history"}  # whole-register or what-if runs, several seconds each
PC_PREFIX = ".venv/bin/pc "


def readme_commands() -> list[list[str]]:
    text = README.read_text(encoding="utf-8")
    m = re.search(r"^First results.*?$", text, re.M)
    assert m, "README has no 'First results' section"
    rest = text[m.end():]
    block = re.search(r"```bash\n(.*?)```", rest, re.S)
    assert block, "no bash block after 'First results'"
    cmds = []
    for line in block.group(1).splitlines():
        if not line.startswith(PC_PREFIX):
            continue  # indented comment lines, pytest, install lines
        argv = shlex.split(line, comments=True)
        cmds.append(argv[1:])
    return cmds


def _pc() -> list[str]:
    exe = Path(sys.executable).parent / "pc"  # the pc script next to the running Python (the repo's .venv)
    return [str(exe)] if exe.exists() else [sys.executable, "-m", "parent_check.cli"]


COMMANDS = readme_commands()


def test_readme_lists_the_expected_commands():
    names = [c[0] for c in COMMANDS]
    assert len(COMMANDS) >= 7
    assert {"check", "audit", "group", "whatif", "suggest", "history", "connect"} <= set(names)
    assert not any("pytest" in " ".join(c) or "install" in " ".join(c) for c in COMMANDS)


@pytest.mark.parametrize(
    "argv",
    [pytest.param(c, id=" ".join(c)[:60], marks=[pytest.mark.slow] if c[0] in SLOW else []) for c in COMMANDS],
)
def test_readme_command_runs(argv):
    res = subprocess.run([*_pc(), *argv], cwd=ROOT, capture_output=True, text=True, timeout=300,
                         env=os.environ | {"DO_NOT_TRACK": "1"})
    assert res.returncode == 0, f"pc {' '.join(argv)} failed:\n{res.stdout}\n{res.stderr}"
    assert res.stdout.strip(), f"pc {' '.join(argv)} printed nothing"
