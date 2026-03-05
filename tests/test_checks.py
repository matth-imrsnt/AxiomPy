from pathlib import Path

from src.axiompy.checks import run_check
from src.axiompy.models import CheckConfig


def _write(tmp_path: Path, name: str, content: str) -> Path:
    p = tmp_path / name
    p.write_text(content, encoding="utf-8")
    return p


def test_not_null_and_unique_pass(tmp_path: Path) -> None:
    p = _write(
        tmp_path,
        "ok.csv",
        "id,name\n1,A\n2,B\n",
    )
    nn = CheckConfig("c1", "not_null", "MEDIUM", True, {"columns": ["id", "name"]})
    uq = CheckConfig("c2", "unique", "HIGH", True, {"column": "id"})
    assert run_check(nn, p, "ok.csv").passed is True
    assert run_check(uq, p, "ok.csv").passed is True


def test_regex_fails_for_bad_value(tmp_path: Path) -> None:
    p = _write(
        tmp_path,
        "bad.csv",
        "size\n10\nabc\n",
    )
    rx = CheckConfig("r1", "regex", "MEDIUM", True, {"column": "size", "pattern": r"^\d+$"})
    assert run_check(rx, p, "bad.csv").passed is False
