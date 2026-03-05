from __future__ import annotations

import re
import time
from pathlib import Path

from .checks import run_check
from .models import ActionConfig, CheckResult, Ruleset, ValidationResult


class ValidationEngine:
    def validate(
        self, route_id: str, ruleset: Ruleset, staged_path: Path, filename: str, delimiter: str = ","
    ) -> ValidationResult:
        start = time.monotonic()
        results: list[CheckResult] = []

        for cfg in ruleset.checks:
            if not cfg.enabled:
                continue

            result = run_check(cfg, staged_path, filename, delimiter=delimiter)
            results.append(result)

            if ruleset.execution.fail_fast and (not result.passed) and result.severity.upper() == "CRITICAL":
                break

            if ruleset.execution.max_runtime_seconds is not None:
                elapsed = time.monotonic() - start
                if elapsed > ruleset.execution.max_runtime_seconds:
                    break

        score = self._score(ruleset.scoring_weights, results)
        overall, actions = self._route_score(score, ruleset.score_actions)
        return ValidationResult(
            route_id=route_id,
            ruleset_id=ruleset.id,
            score=score,
            overall_result=overall,
            check_results=results,
            actions=actions,
        )

    @staticmethod
    def resolve_ruleset_id(filename: str, routing: list) -> str | None:
        for route in routing:
            if route.match.type == "regex" and route.match.pattern:
                try:
                    if re.fullmatch(route.match.pattern, filename):
                        return route.ruleset
                except re.error:
                    continue
        return None

    @staticmethod
    def _score(weights: dict[str, int], results: list[CheckResult]) -> int:
        score = 0
        for r in results:
            if not r.passed:
                score += int(weights.get(r.severity.upper(), 0))
        return score

    @staticmethod
    def _route_score(score: int, score_actions: list) -> tuple[str, list[ActionConfig]]:
        for action in score_actions:
            if action.range.min <= score <= action.range.max:
                return action.result, action.actions
        return "REJECT", []
