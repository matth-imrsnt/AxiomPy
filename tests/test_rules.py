import json
from pathlib import Path

from src.axiompy.engine import ValidationEngine
from src.axiompy.rules import parse_dq_config


def test_ruleset_resolution_and_scoring() -> None:
    raw = json.loads(Path("rules/dq-config.json").read_text(encoding="utf-8"))
    cfg = parse_dq_config(raw)
    engine = ValidationEngine()

    rid = engine.resolve_ruleset_id("folder_categories_20260304.csv", cfg.routing)
    assert rid == "folder_categories_analyzed_v1"


def test_unmatched_filename_returns_none() -> None:
    raw = json.loads(Path("rules/dq-config.json").read_text(encoding="utf-8"))
    cfg = parse_dq_config(raw)
    engine = ValidationEngine()
    assert engine.resolve_ruleset_id("random_file.csv", cfg.routing) is None
