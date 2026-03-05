# AxiomPy Technical README

## Overview

AxiomPy is a SAM-deployed serverless data-quality service:

- Ingest: S3 `ObjectCreated:Put`
- Queueing: SQS
- Compute: Lambda (`python3.12`)
- Rules: JSON config in S3 rules bucket (`rules/dq-config.json`)
- Analytics: Optional DQ result JSON to S3 + Glue/Athena projection table

Primary template: [template.yaml](/c:/code/AxiomPy/template.yaml)  
Primary handler: [handler.py](/c:/code/AxiomPy/src/axiompy/handler.py)

## Runtime Execution Flow

1. S3 put event lands in `InboundQueue`.
2. Lambda `lambda_handler` parses each SQS body and nested S3 record.
3. `_process_object(bucket, key)` applies early guards:
- ignore internal prefixes
- skip directory markers
- extension filter
4. Rules are loaded via `RulesLoader`:
- prefers `RULES_BUCKET` + `RULES_KEY`
- falls back to local file path
- optional in-memory TTL cache (`RULES_REFRESH_INTERVAL_MS`)
5. Route resolution:
- `ValidationEngine.resolve_ruleset_id(filename, routing)` regex match
6. Validation:
- `ValidationEngine.validate(...)` runs checks in order
- supports `failFast` on CRITICAL failure
- supports `maxRuntimeSeconds`
7. Scoring and result:
- failed checks accumulate score from severity weights
- `scoreActions` map score to `overall_result` + action payloads
8. Object movement:
- pass/warn -> processed prefix
- reject -> quarantine prefix
- no route/ruleset -> unmatched prefix
- transformation-required -> untransformed prefix
9. Optional DQ event log:
- `_write_dq_event(...)` writes one JSON event to S3 partitioned path

## Code Structure

- [src/axiompy/handler.py](/c:/code/AxiomPy/src/axiompy/handler.py)
- Event loop, routing, object move/copy/delete, event logging
- [src/axiompy/rules.py](/c:/code/AxiomPy/src/axiompy/rules.py)
- Rules loading/parsing + cache
- [src/axiompy/engine.py](/c:/code/AxiomPy/src/axiompy/engine.py)
- Check orchestration, scoring, score action selection
- [src/axiompy/checks.py](/c:/code/AxiomPy/src/axiompy/checks.py)
- Check implementations
- [src/axiompy/models.py](/c:/code/AxiomPy/src/axiompy/models.py)
- Dataclasses for config and result contracts

## Supported Check Types

Implemented in `run_check(...)`:

- `schema_validation`
- `column_count`
- `row_count`
- `not_null`
- `regex`
- `allowed_values`
- `unique`
- `conditional_required`
- `archive_validity`

Unknown check types return failed `CheckResult` with message: no implementation registered.

## Rules Schema (Operational Semantics)

Top-level nodes:
- `routing[]`: filename regex -> `ruleset` id
- `rulesets[]`: ruleset definitions

Ruleset key fields:
- `execution.failFast`
- `execution.maxRuntimeSeconds`
- `checks[]`
- `scoring.weights` (severity integer weights)
- `scoreActions[]` (inclusive range mapping)
- `transformation-req` (skip checks and route to untransformed)

## Deployed AWS Resources

Defined in [template.yaml](/c:/code/AxiomPy/template.yaml):

- SQS DLQ: `InboundQueueDLQ`
- SQS queue: `InboundQueue`
- S3 inbound bucket: `InboundBucket`
- Queue policy allowing S3 send: `InboundQueuePolicy`
- S3 rules bucket: `DqRulesBucket`
- Lambda function: `DqProcessorFunction`
- S3 Athena result bucket: `AthenaQueryResultsBucket`
- Glue DB: `DqGlueDatabase`
- Glue table: `DqResultsGlueTable`
- Athena workgroup: `DqAthenaWorkGroup`

## Environment Variables Used by Lambda

- `RULES_LOCAL_PATH`
- `RULES_BUCKET`
- `RULES_KEY`
- `RULES_REFRESH_INTERVAL_MS`
- `DQ_RESULTS_ENABLED`
- `DQ_RESULTS_BUCKET`
- `DQ_RESULTS_PREFIX`
- `DQ_IGNORED_PREFIXES`
- `DQ_PROCESSED_PREFIX`
- `DQ_QUARANTINE_PREFIX`
- `DQ_UNMATCHED_PREFIX`
- `DQ_UNTRANSFORMED_PREFIX`
- `DQ_ALLOWED_EXTENSIONS`
- `DQ_PARTITION_TEMPLATE`

## S3 Object Lifecycle Behavior

For processed input objects:

- Service uses `copy_object` then `delete_object` (move semantics)
- Destination is same bucket by default
- Partitioned destinations use template expansion (date based)

Implication: with versioning enabled, deletes create markers; storage/retention should be managed explicitly.

## Athena/Glue Analytics Details

When result logging is enabled:

- Output path format:
- `s3://<bucket>/<prefix>yyyy=<yyyy>/MM=<mm>/dd=<dd>/HH=<hh>/<event>.json`
- Glue table is pre-created with partition projection:
- projection columns: `yyyy`, `mm`, `dd`, `hh`
- JSON serde: `org.openx.data.jsonserde.JsonSerDe`

Use partition predicates in queries to control scan cost.

## Error Handling and Failure Modes

- Non-JSON SQS bodies are skipped with warning.
- Missing/invalid rules in S3 raise errors at load time and fail invocation.
- Missing columns for checks produce explicit failed check results.
- Unsupported check type produces failed check result.
- DQ event logging failures are non-fatal to primary processing path (logged via exception handler).

## Scaling Notes

Current event mapping in template:
- `BatchSize: 1`
- `MaximumBatchingWindowInSeconds: 2`

Throughput scales via Lambda concurrency and SQS depth. For higher sustained rates, tune batch size/concurrency and monitor queue age, Lambda duration/errors, and DLQ depth.

## Extending with a New Check Type

1. Add branch in `run_check(...)` in [checks.py](/c:/code/AxiomPy/src/axiompy/checks.py).
2. Return a fully populated `CheckResult`.
3. Add tests in [tests/test_checks.py](/c:/code/AxiomPy/tests/test_checks.py).
4. Add check config in rules JSON.
5. Deploy code, then upload updated rules file to rules bucket.

## Test Entry Points

- [tests/test_checks.py](/c:/code/AxiomPy/tests/test_checks.py)
- [tests/test_rules.py](/c:/code/AxiomPy/tests/test_rules.py)

Run:

```powershell
pip install -r requirements-dev.txt
pytest -q
```

