"""The architecture rules hold, and each rule can still catch a violation.

A canary is a file of deliberately bad code in ``canaries/``. Its header says which
module it pretends to be and which rule must reject it. If a rule is weakened or
deleted, its canary stops failing and this suite goes red.
"""

from pathlib import Path

import pytest
from check_architecture import RULES, check_source, check_tree, main

SRC_ROOT = Path(__file__).resolve().parents[2] / "src"
CANARIES = sorted((Path(__file__).parent / "canaries").glob("*.py"))


def _header(source: str) -> dict[str, str]:
    lines = [line for line in source.splitlines() if line.startswith("# canary-")]
    pairs = (line.removeprefix("# canary-").partition(":") for line in lines)
    return {key.strip(): value.strip() for key, _, value in pairs}


def test_the_codebase_has_no_violations(capsys: pytest.CaptureFixture[str]) -> None:
    assert check_tree(SRC_ROOT) == []
    assert main([str(SRC_ROOT)]) == 0
    assert "no violations" in capsys.readouterr().out


@pytest.mark.parametrize("canary", CANARIES, ids=lambda path: path.stem)
def test_each_canary_is_rejected_by_its_rule(canary: Path) -> None:
    source = canary.read_text(encoding="utf-8")
    header = _header(source)

    assert header["rule"] in {found.rule for found in check_source(header["module"], source)}


def test_every_rule_has_a_canary() -> None:
    assert {_header(path.read_text(encoding="utf-8"))["rule"] for path in CANARIES} == RULES


def test_the_command_line_check_fails_on_a_bad_tree(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    package = tmp_path / "switchboard"
    package.mkdir()
    (package / "bad.py").write_text("import os\nKEY = os.environ['KEY']\n", encoding="utf-8")

    assert main([str(tmp_path)]) == 1
    assert "switchboard.bad:2: [env-only-in-settings]" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("module", "source"),
    [
        ("switchboard.core.settings", "import os\nHOME = os.environ['HOME']\n"),
        ("switchboard.core.clock", "from datetime import UTC, datetime\nN = datetime.now(UTC)\n"),
        ("switchboard.scheduling.repository", "SQL = 'UPDATE appointments SET status = 1'\n"),
        ("switchboard.scheduling.search", "SQL = 'SELECT * FROM appointments'\n"),
        ("switchboard.scheduling.slots", "from switchboard.scheduling.intervals import Interval\n"),
        ("switchboard.scheduling.booking", "clock = object()\nNOW = clock.now(1)\n"),
    ],
)
def test_allowed_code_is_not_flagged(module: str, source: str) -> None:
    assert check_source(module, source) == []
