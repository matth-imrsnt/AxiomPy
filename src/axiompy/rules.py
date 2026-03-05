from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import boto3

from .models import (
    ActionConfig,
    CheckConfig,
    DqConfig,
    ExecutionConfig,
    MatchRule,
    RouteRule,
    Ruleset,
    ScoreActionConfig,
    ScoreRange,
)


@dataclass
class _CachedRules:
    loaded_at_epoch_ms: int
    config: DqConfig


class RulesLoader:
    def __init__(self) -> None:
        self._cache: _CachedRules | None = None
        self._refresh_ms = int(os.getenv("RULES_REFRESH_INTERVAL_MS", "0") or "0")
        self._rules_bucket = os.getenv("RULES_BUCKET", "").strip()
        self._rules_key = os.getenv("RULES_KEY", "").strip()
        self._local_path = os.getenv("RULES_LOCAL_PATH", "rules/dq-config.json")
        self._s3 = boto3.client("s3")

    def load(self) -> DqConfig:
        now = int(time.time() * 1000)
        if self._cache and self._refresh_ms > 0 and (now - self._cache.loaded_at_epoch_ms) < self._refresh_ms:
            return self._cache.config

        raw = self._load_raw_json()
        parsed = parse_dq_config(raw)
        self._cache = _CachedRules(loaded_at_epoch_ms=now, config=parsed)
        return parsed

    def _load_raw_json(self) -> dict[str, Any]:
        if self._rules_bucket and self._rules_key:
            body = self._s3.get_object(Bucket=self._rules_bucket, Key=self._rules_key)["Body"].read()
            return json.loads(body)

        p = Path(self._local_path)
        if not p.exists():
            raise FileNotFoundError(f"Rules file not found: {p}")
        return json.loads(p.read_text(encoding="utf-8"))


def parse_dq_config(raw: dict[str, Any]) -> DqConfig:
    routing: list[RouteRule] = []
    for r in raw.get("routing", []):
        match = r.get("match", {})
        routing.append(
            RouteRule(
                id=str(r.get("id", "")),
                match=MatchRule(type=str(match.get("type", "regex")), pattern=str(match.get("pattern", ""))),
                ruleset=str(r.get("ruleset", "")),
            )
        )

    rulesets: list[Ruleset] = []
    for rs in raw.get("rulesets", []):
        checks = [
            CheckConfig(
                id=str(c.get("id", "")),
                type=str(c.get("type", "")),
                severity=str(c.get("severity", "LOW")),
                enabled=bool(c.get("enabled", True)),
                params=dict(c.get("params", {})),
            )
            for c in rs.get("checks", [])
        ]

        score_actions: list[ScoreActionConfig] = []
        for sa in rs.get("scoreActions", []):
            actions = [
                ActionConfig(type=str(a.get("type", "")), params=dict(a.get("params", {})))
                for a in sa.get("actions", [])
            ]
            rr = sa.get("range", {})
            score_actions.append(
                ScoreActionConfig(
                    range=ScoreRange(min=int(rr.get("min", 0)), max=int(rr.get("max", 0))),
                    result=str(sa.get("result", "REJECT")),
                    actions=actions,
                )
            )

        ex = rs.get("execution", {})
        scoring = rs.get("scoring", {}).get("weights", {})
        rulesets.append(
            Ruleset(
                id=str(rs.get("id", "")),
                file_type=str(rs.get("fileType", "delimited_text")),
                execution=ExecutionConfig(
                    fail_fast=bool(ex.get("failFast", False)),
                    max_runtime_seconds=(
                        int(ex["maxRuntimeSeconds"])
                        if ex.get("maxRuntimeSeconds") is not None
                        else None
                    ),
                ),
                checks=checks,
                scoring_weights={str(k): int(v) for k, v in scoring.items()},
                score_actions=score_actions,
                transformation_required=bool(rs.get("transformation-req", False)),
            )
        )

    return DqConfig(routing=routing, rulesets=rulesets)
