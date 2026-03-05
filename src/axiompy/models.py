from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CheckConfig:
    id: str
    type: str
    severity: str
    enabled: bool
    params: dict[str, Any]


@dataclass(frozen=True)
class ExecutionConfig:
    fail_fast: bool
    max_runtime_seconds: int | None


@dataclass(frozen=True)
class ScoreRange:
    min: int
    max: int


@dataclass(frozen=True)
class ActionConfig:
    type: str
    params: dict[str, Any]


@dataclass(frozen=True)
class ScoreActionConfig:
    range: ScoreRange
    result: str
    actions: list[ActionConfig]


@dataclass(frozen=True)
class Ruleset:
    id: str
    file_type: str
    execution: ExecutionConfig
    checks: list[CheckConfig]
    scoring_weights: dict[str, int]
    score_actions: list[ScoreActionConfig]
    transformation_required: bool


@dataclass(frozen=True)
class MatchRule:
    type: str
    pattern: str


@dataclass(frozen=True)
class RouteRule:
    id: str
    match: MatchRule
    ruleset: str


@dataclass(frozen=True)
class DqConfig:
    routing: list[RouteRule]
    rulesets: list[Ruleset]


@dataclass(frozen=True)
class CheckResult:
    check_id: str
    check_type: str
    severity: str
    passed: bool
    message: str
    expected: dict[str, Any]
    observed: dict[str, Any]


@dataclass(frozen=True)
class ValidationResult:
    route_id: str
    ruleset_id: str
    score: int
    overall_result: str
    check_results: list[CheckResult]
    actions: list[ActionConfig]
