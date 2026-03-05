from __future__ import annotations

import csv
import gzip
import re
import zipfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .models import CheckConfig, CheckResult


@dataclass
class TabularData:
    header: list[str]
    rows: list[list[str]]


def _parse_csv(path: Path, delimiter: str = ",") -> TabularData:
    with path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh, delimiter=delimiter)
        all_rows = [list(r) for r in reader]
    if not all_rows:
        return TabularData(header=[], rows=[])
    return TabularData(
        header=[c.strip() for c in all_rows[0]],
        rows=[[c.strip() for c in r] for r in all_rows[1:]],
    )


def _field(row: list[str], idx: int) -> str:
    if idx < 0 or idx >= len(row):
        return ""
    return (row[idx] or "").strip()


def run_check(cfg: CheckConfig, path: Path, filename: str, delimiter: str = ",") -> CheckResult:
    check_type = cfg.type
    if check_type == "archive_validity":
        return _archive_validity(cfg, path, filename)

    data = _parse_csv(path, delimiter=delimiter)

    if check_type == "schema_validation":
        expected = [str(c) for c in cfg.params.get("columns", [])]
        allow_extra = bool(cfg.params.get("allowExtraColumns", False))
        passed = set(expected).issubset(set(data.header)) if allow_extra else data.header == expected
        return CheckResult(
            check_id=cfg.id,
            check_type=cfg.type,
            severity=cfg.severity,
            passed=passed,
            message="Schema matches" if passed else "Schema mismatch",
            expected={"expectedColumns": expected, "allowExtraColumns": allow_extra},
            observed={"actualColumns": data.header},
        )

    if check_type == "column_count":
        expected_count = int(cfg.params.get("expected", 0))
        observed = len(data.header)
        passed = observed == expected_count
        return CheckResult(
            check_id=cfg.id,
            check_type=cfg.type,
            severity=cfg.severity,
            passed=passed,
            message="Column count matches" if passed else "Column count mismatch",
            expected={"expected": expected_count},
            observed={"observed": observed},
        )

    if check_type == "row_count":
        min_rows = int(cfg.params.get("min", 0))
        max_rows = int(cfg.params.get("max", 2**63 - 1))
        observed = len(data.rows) + (1 if data.header else 0)
        passed = min_rows <= observed <= max_rows
        return CheckResult(
            check_id=cfg.id,
            check_type=cfg.type,
            severity=cfg.severity,
            passed=passed,
            message="Row count within range" if passed else "Row count outside range",
            expected={"min": min_rows, "max": max_rows},
            observed={"observed": observed},
        )

    if check_type == "not_null":
        columns = [str(c) for c in cfg.params.get("columns", [])]
        max_null_percent = float(cfg.params.get("maxNullPercent", 0))
        idx = {name: i for i, name in enumerate(data.header)}
        missing = [c for c in columns if c not in idx]
        if missing:
            return CheckResult(
                cfg.id,
                cfg.type,
                cfg.severity,
                False,
                "Missing required columns in header",
                {"requiredColumns": columns, "maxNullPercent": max_null_percent},
                {"missingColumns": missing, "observedColumns": data.header},
            )

        null_counts: dict[str, int] = {c: 0 for c in columns}
        for row in data.rows:
            for c in columns:
                if _field(row, idx[c]) == "":
                    null_counts[c] += 1

        rows_checked = len(data.rows)
        null_percents = {
            c: (100.0 if rows_checked == 0 else (null_counts[c] * 100.0 / rows_checked))
            for c in columns
        }
        passed = all(p <= max_null_percent for p in null_percents.values())
        return CheckResult(
            cfg.id,
            cfg.type,
            cfg.severity,
            passed,
            "Required fields meet null threshold" if passed else "Null threshold exceeded",
            {"columns": columns, "maxNullPercent": max_null_percent},
            {"rowsChecked": rows_checked, "nullCounts": null_counts, "nullPercents": null_percents},
        )

    if check_type == "regex":
        column = str(cfg.params.get("column", ""))
        pattern = str(cfg.params.get("pattern", ""))
        max_fail_percent = float(cfg.params.get("maxFailPercent", 0))
        idx = {name: i for i, name in enumerate(data.header)}
        if column not in idx:
            return CheckResult(
                cfg.id,
                cfg.type,
                cfg.severity,
                False,
                "Missing column in header",
                {"column": column, "pattern": pattern, "maxFailPercent": max_fail_percent},
                {"observedColumns": data.header},
            )

        rx = re.compile(pattern)
        fail_count = 0
        for row in data.rows:
            value = _field(row, idx[column])
            if value == "" or not rx.fullmatch(value):
                fail_count += 1

        rows_checked = len(data.rows)
        fail_percent = 0.0 if rows_checked == 0 else (fail_count * 100.0 / rows_checked)
        passed = fail_percent <= max_fail_percent
        return CheckResult(
            cfg.id,
            cfg.type,
            cfg.severity,
            passed,
            "Regex validation passed" if passed else "Regex validation failed",
            {"column": column, "pattern": pattern, "maxFailPercent": max_fail_percent},
            {"rowsChecked": rows_checked, "failCount": fail_count, "failPercent": fail_percent},
        )

    if check_type == "allowed_values":
        column = str(cfg.params.get("column", ""))
        values = [str(v) for v in cfg.params.get("values", [])]
        max_fail_percent = float(cfg.params.get("maxFailPercent", 0))
        idx = {name: i for i, name in enumerate(data.header)}
        if column not in idx:
            return CheckResult(
                cfg.id,
                cfg.type,
                cfg.severity,
                False,
                "Missing column in header",
                {"column": column, "values": values, "maxFailPercent": max_fail_percent},
                {"observedColumns": data.header},
            )

        allowed = set(values)
        bad_values: Counter[str] = Counter()
        fail_count = 0
        for row in data.rows:
            value = _field(row, idx[column])
            if value not in allowed:
                fail_count += 1
                bad_values[value] += 1

        rows_checked = len(data.rows)
        fail_percent = 0.0 if rows_checked == 0 else (fail_count * 100.0 / rows_checked)
        passed = fail_percent <= max_fail_percent
        return CheckResult(
            cfg.id,
            cfg.type,
            cfg.severity,
            passed,
            "Allowed values check passed" if passed else "Allowed values check failed",
            {"column": column, "values": values, "maxFailPercent": max_fail_percent},
            {
                "rowsChecked": rows_checked,
                "failCount": fail_count,
                "failPercent": fail_percent,
                "badValueCounts": dict(bad_values),
            },
        )

    if check_type == "unique":
        columns = _read_columns(cfg.params.get("columns"), cfg.params.get("column"))
        max_dup_percent = float(cfg.params.get("maxDuplicatePercent", 0))
        idx = {name: i for i, name in enumerate(data.header)}
        missing = [c for c in columns if c not in idx]
        if missing:
            return CheckResult(
                cfg.id,
                cfg.type,
                cfg.severity,
                False,
                "Missing column in header",
                {"columns": columns, "maxDuplicatePercent": max_dup_percent},
                {"missingColumns": missing, "observedColumns": data.header},
            )

        seen: set[str] = set()
        sample_dupes: Counter[str] = Counter()
        dup_count = 0
        for row in data.rows:
            key = "||".join(_field(row, idx[c]) for c in columns)
            if key in seen:
                dup_count += 1
                if len(sample_dupes) < 10:
                    sample_dupes[key] += 1
            else:
                seen.add(key)

        rows_checked = len(data.rows)
        dup_percent = 0.0 if rows_checked == 0 else (dup_count * 100.0 / rows_checked)
        passed = dup_percent <= max_dup_percent
        return CheckResult(
            cfg.id,
            cfg.type,
            cfg.severity,
            passed,
            "Uniqueness check passed" if passed else "Duplicates detected",
            {"columns": columns, "maxDuplicatePercent": max_dup_percent},
            {
                "rowsChecked": rows_checked,
                "duplicateCount": dup_count,
                "duplicatePercent": dup_percent,
                "sampleDuplicates": dict(sample_dupes),
            },
        )

    if check_type == "conditional_required":
        if_obj = dict(cfg.params.get("if", {}))
        if_col = str(if_obj.get("column", ""))
        if_equals = str(if_obj.get("equals", ""))
        required = [str(c) for c in cfg.params.get("thenRequired", [])]
        max_fail_percent = float(cfg.params.get("maxFailPercent", 0))

        idx = {name: i for i, name in enumerate(data.header)}
        missing = [c for c in [if_col, *required] if c not in idx]
        if missing:
            return CheckResult(
                cfg.id,
                cfg.type,
                cfg.severity,
                False,
                "Missing required columns in header",
                {"if": if_obj, "thenRequired": required, "maxFailPercent": max_fail_percent},
                {"missingColumns": missing, "observedColumns": data.header},
            )

        triggered = 0
        fail_count = 0
        for row in data.rows:
            if _field(row, idx[if_col]) == if_equals:
                triggered += 1
                ok = all(_field(row, idx[c]) != "" for c in required)
                if not ok:
                    fail_count += 1

        fail_percent = 0.0 if triggered == 0 else (fail_count * 100.0 / triggered)
        passed = fail_percent <= max_fail_percent
        return CheckResult(
            cfg.id,
            cfg.type,
            cfg.severity,
            passed,
            "Conditional requirement passed" if passed else "Conditional requirement failed",
            {"if": if_obj, "thenRequired": required, "maxFailPercent": max_fail_percent},
            {
                "rowsChecked": len(data.rows),
                "triggeredRows": triggered,
                "failCount": fail_count,
                "failPercent": fail_percent,
            },
        )

    return CheckResult(
        check_id=cfg.id,
        check_type=cfg.type,
        severity=cfg.severity,
        passed=False,
        message="No check implementation registered for type",
        expected={},
        observed={"type": cfg.type},
    )


def _archive_validity(cfg: CheckConfig, path: Path, filename: str) -> CheckResult:
    min_bytes = int(cfg.params.get("minBytes", 1))
    require_non_empty_zip = bool(cfg.params.get("requireNonEmptyZip", True))
    bytes_size = path.stat().st_size

    expected = {
        "minBytes": min_bytes,
        "requireNonEmptyZip": require_non_empty_zip,
        "types": ["zip", "gzip"],
    }
    if bytes_size < min_bytes:
        return CheckResult(
            cfg.id,
            cfg.type,
            cfg.severity,
            False,
            "Archive is below minimum size",
            expected,
            {"bytes": bytes_size},
        )

    lower = filename.lower()
    if lower.endswith(".zip"):
        try:
            with zipfile.ZipFile(path, "r") as zf:
                entries = len(zf.infolist())
            if require_non_empty_zip and entries == 0:
                return CheckResult(
                    cfg.id,
                    cfg.type,
                    cfg.severity,
                    False,
                    "ZIP contains no entries",
                    expected,
                    {"bytes": bytes_size, "detectedType": "zip", "zipEntries": entries},
                )
            return CheckResult(
                cfg.id,
                cfg.type,
                cfg.severity,
                True,
                "Archive is valid",
                expected,
                {"bytes": bytes_size, "detectedType": "zip", "zipEntries": entries},
            )
        except Exception as exc:  # noqa: BLE001
            return CheckResult(
                cfg.id,
                cfg.type,
                cfg.severity,
                False,
                "ZIP is corrupt or unreadable",
                expected,
                {
                    "bytes": bytes_size,
                    "detectedType": "zip",
                    "error": exc.__class__.__name__,
                    "message": str(exc),
                },
            )

    if lower.endswith(".gz") or lower.endswith(".gzip"):
        try:
            with gzip.open(path, "rb") as gf:
                first = gf.read(1024)
            if not first:
                return CheckResult(
                    cfg.id,
                    cfg.type,
                    cfg.severity,
                    False,
                    "GZIP contains no readable payload",
                    expected,
                    {"bytes": bytes_size, "detectedType": "gzip", "firstReadBytes": 0},
                )
            return CheckResult(
                cfg.id,
                cfg.type,
                cfg.severity,
                True,
                "Archive is valid",
                expected,
                {"bytes": bytes_size, "detectedType": "gzip", "firstReadBytes": len(first)},
            )
        except Exception as exc:  # noqa: BLE001
            return CheckResult(
                cfg.id,
                cfg.type,
                cfg.severity,
                False,
                "GZIP is corrupt or unreadable",
                expected,
                {
                    "bytes": bytes_size,
                    "detectedType": "gzip",
                    "error": exc.__class__.__name__,
                    "message": str(exc),
                },
            )

    return CheckResult(
        cfg.id,
        cfg.type,
        cfg.severity,
        False,
        "Unsupported archive type, expected .zip or .gz",
        expected,
        {"bytes": bytes_size, "detectedType": "unknown", "filename": filename},
    )


def _read_columns(columns_obj: object, column_obj: object) -> list[str]:
    out: list[str] = []
    if isinstance(columns_obj, Iterable) and not isinstance(columns_obj, (str, bytes, dict)):
        for item in columns_obj:
            s = str(item).strip()
            if s:
                out.append(s)
    if not out and column_obj is not None:
        s = str(column_obj).strip()
        if s:
            out.append(s)
    return out
