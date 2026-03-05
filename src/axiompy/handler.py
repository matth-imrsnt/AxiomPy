from __future__ import annotations

import datetime as dt
import json
import logging
import os
import tempfile
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import unquote_plus

import boto3

from .engine import ValidationEngine
from .file_utils import detect_delimiter
from .rules import RulesLoader

log = logging.getLogger()
log.setLevel(logging.INFO)

_s3 = boto3.client("s3")
_rules = RulesLoader()
_engine = ValidationEngine()


def lambda_handler(event: dict, context: object) -> dict:
    outcomes: list[dict] = []
    request_id = getattr(context, "aws_request_id", "")

    for sqs_record in event.get("Records", []):
        body = sqs_record.get("body", "{}")
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            log.warning("Skipping non-JSON SQS body")
            continue

        # S3 -> SQS notification puts the original S3 event under body.Records
        for s3_record in payload.get("Records", []):
            if not str(s3_record.get("eventName", "")).startswith("ObjectCreated"):
                continue

            bucket = s3_record.get("s3", {}).get("bucket", {}).get("name")
            key = unquote_plus(s3_record.get("s3", {}).get("object", {}).get("key", ""))
            if not bucket or not key:
                continue

            outcome = _process_object(bucket, key)
            outcomes.append(outcome)
            _write_dq_event(outcome, request_id=request_id, message_id=sqs_record.get("messageId", ""))

    return {"processed": len(outcomes), "outcomes": outcomes}


def _process_object(bucket: str, key: str) -> dict:
    if _is_ignored_key(key):
        return {"bucket": bucket, "key": key, "result": "SKIPPED", "reason": "ignored_prefix"}

    filename = Path(key).name
    if not filename:
        return {"bucket": bucket, "key": key, "result": "SKIPPED", "reason": "directory_marker"}

    allowed_extensions = _allowed_extensions()
    ext = _extension(filename)
    if allowed_extensions and ext and ext not in allowed_extensions:
        dest = _move_with_partition(bucket, key, _env("DQ_QUARANTINE_PREFIX", "failure/"))
        return {
            "bucket": bucket,
            "key": key,
            "result": "REJECT",
            "reason": "extension_filtered",
            "destination": dest,
        }

    config = _rules.load()
    route_ruleset_id = _engine.resolve_ruleset_id(filename, config.routing)
    if not route_ruleset_id:
        dest = _move_with_partition(bucket, key, _env("DQ_UNMATCHED_PREFIX", "unmatched/"))
        return {"bucket": bucket, "key": key, "result": "UNMATCHED", "destination": dest}

    ruleset = next((r for r in config.rulesets if r.id == route_ruleset_id), None)
    if not ruleset:
        dest = _move_with_partition(bucket, key, _env("DQ_UNMATCHED_PREFIX", "unmatched/"))
        return {
            "bucket": bucket,
            "key": key,
            "result": "UNMATCHED",
            "reason": "ruleset_not_found",
            "destination": dest,
        }

    if ruleset.transformation_required:
        dest = _move_preserve_path(bucket, key, _env("DQ_UNTRANSFORMED_PREFIX", "processing/untransformed/"))
        return {"bucket": bucket, "key": key, "result": "UNTRANSFORMED", "destination": dest}

    with tempfile.TemporaryDirectory() as tmp:
        staged_path = Path(tmp) / filename
        _s3.download_file(bucket, key, str(staged_path))
        delimiter = detect_delimiter(staged_path, filename)

        result = _engine.validate(
            route_id=route_ruleset_id,
            ruleset=ruleset,
            staged_path=staged_path,
            filename=filename,
            delimiter=delimiter,
        )

    if result.overall_result in {"PASSED", "ACCEPT_WITH_WARNINGS"}:
        dest = _move_with_partition(bucket, key, _env("DQ_PROCESSED_PREFIX", "processed/"))
    else:
        dest = _move_with_partition(bucket, key, _env("DQ_QUARANTINE_PREFIX", "failure/"))

    failed_checks = [cr.check_id for cr in result.check_results if not cr.passed]
    return {
        "bucket": bucket,
        "key": key,
        "ruleset": ruleset.id,
        "score": result.score,
        "result": result.overall_result,
        "failedChecks": failed_checks,
        "destination": dest,
    }


def _move_with_partition(bucket: str, key: str, base_prefix: str) -> str:
    relative = Path(key).name
    part = _partition(dt.date.today())
    destination = _join_prefix(base_prefix, f"{part}/{relative}")
    _copy_delete(bucket, key, bucket, destination)
    return f"s3://{bucket}/{destination}"


def _move_preserve_path(bucket: str, key: str, base_prefix: str) -> str:
    destination = _join_prefix(base_prefix, key)
    _copy_delete(bucket, key, bucket, destination)
    return f"s3://{bucket}/{destination}"


def _copy_delete(src_bucket: str, src_key: str, dst_bucket: str, dst_key: str) -> None:
    _s3.copy_object(Bucket=dst_bucket, Key=dst_key, CopySource={"Bucket": src_bucket, "Key": src_key})
    _s3.delete_object(Bucket=src_bucket, Key=src_key)


def _write_dq_event(outcome: dict[str, Any], request_id: str, message_id: str) -> None:
    if not _is_true(_env("DQ_RESULTS_ENABLED", "false")):
        return

    source_bucket = str(outcome.get("bucket", ""))
    source_key = str(outcome.get("key", ""))
    if not source_bucket or not source_key:
        return

    target_bucket = _env("DQ_RESULTS_BUCKET", "").strip() or source_bucket
    target_prefix = _env("DQ_RESULTS_PREFIX", "dq-results/")
    now = dt.datetime.now(dt.timezone.utc)
    date_part = _partition(now.date())
    hour_part = f"HH={now.hour:02d}"
    object_name = f"{now.strftime('%Y%m%dT%H%M%S%fZ')}-{uuid.uuid4().hex}.json"
    destination_key = _join_prefix(target_prefix, f"{date_part}/{hour_part}/{object_name}")

    payload = {
        "eventTs": now.isoformat(),
        "requestId": request_id,
        "messageId": message_id,
        "bucket": source_bucket,
        "key": source_key,
        "result": outcome.get("result"),
        "ruleset": outcome.get("ruleset"),
        "score": outcome.get("score"),
        "failedChecks": outcome.get("failedChecks", []),
        "destination": outcome.get("destination"),
        "reason": outcome.get("reason"),
    }

    try:
        _s3.put_object(
            Bucket=target_bucket,
            Key=destination_key,
            Body=(json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8"),
            ContentType="application/json",
        )
    except Exception:
        log.exception(
            "Failed to write DQ event to s3://%s/%s for source s3://%s/%s",
            target_bucket,
            destination_key,
            source_bucket,
            source_key,
        )


def _is_ignored_key(key: str) -> bool:
    clean = (key or "").lstrip("/")
    if not clean:
        return True

    prefixes = _env(
        "DQ_IGNORED_PREFIXES",
        "processed/,failure/,unmatched/,processing/untransformed/,dq-results/,rules/",
    )
    for raw in prefixes.split(","):
        prefix = raw.strip().lstrip("/")
        if not prefix:
            continue
        if clean.startswith(prefix):
            return True
    return False


def _partition(day: dt.date) -> str:
    template = _env("DQ_PARTITION_TEMPLATE", "yyyy={yyyy}/MM={MM}/dd={dd}")
    return (
        template.replace("{yyyy}", f"{day.year:04d}")
        .replace("{yy}", f"{day.year % 100:02d}")
        .replace("{MM}", f"{day.month:02d}")
        .replace("{M}", f"{day.month}")
        .replace("{dd}", f"{day.day:02d}")
        .replace("{d}", f"{day.day}")
    )


def _join_prefix(prefix: str, suffix: str) -> str:
    p = (prefix or "").strip("/")
    s = (suffix or "").strip("/")
    if not p:
        return s
    if not s:
        return p
    return f"{p}/{s}"


def _allowed_extensions() -> set[str]:
    raw = _env("DQ_ALLOWED_EXTENSIONS", "")
    if not raw.strip():
        return set()
    return {x.strip().lower() for x in raw.split(",") if x.strip()}


def _extension(filename: str) -> str:
    name = filename.rsplit("/", 1)[-1]
    if "." not in name:
        return ""
    return name.rsplit(".", 1)[-1].lower()


def _is_true(value: str) -> bool:
    return (value or "").strip().lower() in {"1", "true", "y", "yes", "on"}


def _env(name: str, default: str) -> str:
    return os.getenv(name, default)
