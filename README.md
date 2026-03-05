# AxiomPy

A serverless data-quality pipeline on AWS.

## What It Does

1. A file is uploaded to the inbound S3 bucket (`ObjectCreated:Put`).
2. S3 sends an event to SQS.
3. Lambda reads the SQS message, downloads the file, and resolves the matching ruleset from `dq-config.json`.
4. The engine runs configured checks and calculates a score/result.
5. The file is moved inside the inbound bucket to one of these prefixes:
- `processed/` for pass/accept-with-warnings
- `failure/` for reject
- `unmatched/` if no route/ruleset match
- `processing/untransformed/` if ruleset requires transformation
6. Optional: Lambda writes one JSON DQ event per processed file to `dq-results/...` (for Athena analytics).

The processor ignores objects already under internal prefixes (`processed/`, `failure/`, `unmatched/`, `processing/untransformed/`, `dq-results/`, `rules/`) to prevent loops.

## Deployed Resources (SAM)

- S3 inbound bucket (`InboundBucket`)
- SQS queue + DLQ (`InboundQueue`, `InboundQueueDLQ`)
- Lambda function (`DqProcessorFunction`)
- Managed rules bucket (`DqRulesBucket`)
- Athena query results bucket (`AthenaQueryResultsBucket`)
- Glue database/table for DQ result JSON (`DqGlueDatabase`, `DqResultsGlueTable`)
- Athena workgroup (`DqAthenaWorkGroup`)

## Rules

- Rules are loaded from the managed rules bucket:
- Bucket: stack output `RulesBucketName`
- Key: parameter `RulesKey` (default `rules/dq-config.json`)

Supported check types are implemented in `src/axiompy/checks.py` (for example: `schema_validation`, `column_count`, `row_count`, `not_null`, `regex`, `allowed_values`, `unique`, `conditional_required`, `archive_validity`).

## Check JSON Examples

Each check entry belongs inside a ruleset `checks` array.

### 1) `schema_validation`

Required params:
- `columns`

Optional params:
- `allowExtraColumns` (default `false`)

```json
{
  "id": "schema_validation_check",
  "type": "schema_validation",
  "severity": "CRITICAL",
  "enabled": true,
  "params": {
    "columns": ["id", "name", "email"],
    "allowExtraColumns": false
  }
}
```

### 2) `column_count`

Required params:
- `expected`

Optional params:
- none

```json
{
  "id": "column_count_check",
  "type": "column_count",
  "severity": "HIGH",
  "enabled": true,
  "params": {
    "expected": 3
  }
}
```

### 3) `row_count`

Required params:
- none

Optional params:
- `min` (default `0`)
- `max` (default very large integer)

```json
{
  "id": "row_count_check",
  "type": "row_count",
  "severity": "MEDIUM",
  "enabled": true,
  "params": {
    "min": 1,
    "max": 1000000
  }
}
```

### 4) `not_null`

Required params:
- `columns`

Optional params:
- `maxNullPercent` (default `0`)

```json
{
  "id": "not_null_check",
  "type": "not_null",
  "severity": "MEDIUM",
  "enabled": true,
  "params": {
    "columns": ["id", "email"],
    "maxNullPercent": 0
  }
}
```

### 5) `regex`

Required params:
- `column`
- `pattern`

Optional params:
- `maxFailPercent` (default `0`)

```json
{
  "id": "regex_check",
  "type": "regex",
  "severity": "MEDIUM",
  "enabled": true,
  "params": {
    "column": "email",
    "pattern": "^[^@]+@[^@]+\\.[^@]+$",
    "maxFailPercent": 0
  }
}
```

### 6) `allowed_values`

Required params:
- `column`
- `values`

Optional params:
- `maxFailPercent` (default `0`)

```json
{
  "id": "allowed_values_check",
  "type": "allowed_values",
  "severity": "MEDIUM",
  "enabled": true,
  "params": {
    "column": "status",
    "values": ["NEW", "OPEN", "CLOSED"],
    "maxFailPercent": 0
  }
}
```

### 7) `unique`

Required params:
- at least one of: `column` or `columns`

Optional params:
- `maxDuplicatePercent` (default `0`)

```json
{
  "id": "unique_check",
  "type": "unique",
  "severity": "HIGH",
  "enabled": true,
  "params": {
    "columns": ["id", "source_system"],
    "maxDuplicatePercent": 0
  }
}
```

### 8) `conditional_required`

Required params:
- `if.column`
- `if.equals`
- `thenRequired`

Optional params:
- `maxFailPercent` (default `0`)

```json
{
  "id": "conditional_required_check",
  "type": "conditional_required",
  "severity": "MEDIUM",
  "enabled": true,
  "params": {
    "if": {
      "column": "record_type",
      "equals": "BUSINESS"
    },
    "thenRequired": ["company_name", "registration_number"],
    "maxFailPercent": 0
  }
}
```

### 9) `archive_validity`

Required params:
- none

Optional params:
- `minBytes` (default `1`)
- `requireNonEmptyZip` (default `true`)

```json
{
  "id": "archive_validity_check",
  "type": "archive_validity",
  "severity": "HIGH",
  "enabled": true,
  "params": {
    "minBytes": 1,
    "requireNonEmptyZip": true
  }
}
```

## `dq-config.json` Structure

This file has two top-level nodes:

- `routing`: maps an incoming filename to a `ruleset` id
- `rulesets`: defines validation behavior for each ruleset id

### Top-level

```json
{
  "routing": [],
  "rulesets": []
}
```

### `routing` node

`routing` is an array of route objects. Each route has:

- `id`: unique route identifier
- `match.type`: currently `regex`
- `match.pattern`: regex pattern matched against the filename only (not full S3 path)
- `ruleset`: id of the target ruleset in `rulesets`

Example:

```json
{
  "id": "file_inventory_route",
  "match": {
    "type": "regex",
    "pattern": "(?i:^file_inventory(?:_.*)?(?:\\.[^.]+)?$)"
  },
  "ruleset": "file_inventory_v1"
}
```

### `rulesets` node

`rulesets` is an array of ruleset objects. Each ruleset has:

- `id`: ruleset id referenced by `routing.ruleset`
- `fileType`: informational label (`delimited_text`, etc.)
- `execution`:
- `failFast`: stop early on first failed `CRITICAL` check
- `maxRuntimeSeconds`: optional max check runtime
- `checks`: array of check objects (see check examples above)
- `scoring.weights`: severity-to-score mapping used when checks fail
- `scoreActions`: maps score ranges to overall result and actions
- `transformation-req`: if `true`, file is moved to untransformed prefix and checks are skipped

### `scoreActions` node

Each score action contains:

- `range.min` / `range.max`: inclusive score range
- `result`: overall result label (for example `PASSED`, `REJECT`)
- `actions`: optional action list consumed by engine output

Common pattern:

- score `0` -> `PASSED`
- score `>=1` -> `REJECT`

## How It Hangs Together

1. Lambda receives S3 event via SQS.
2. Filename is matched against `routing[*].match.pattern`.
3. Matched route points to a ruleset id.
4. Ruleset checks run in order.
5. Failed checks add score based on `scoring.weights`.
6. `scoreActions` maps final score to overall result.
7. File is moved:
- `PASSED`/`ACCEPT_WITH_WARNINGS` -> `processed/`
- otherwise -> `failure/`
- unmatched route/ruleset -> `unmatched/`
- `transformation-req=true` -> `processing/untransformed/`

## Full Structural Example

```json
{
  "routing": [
    {
      "id": "customers_route",
      "match": {
        "type": "regex",
        "pattern": "(?i:^customers(?:_.*)?(?:\\.[^.]+)?$)"
      },
      "ruleset": "customers_v1"
    }
  ],
  "rulesets": [
    {
      "id": "customers_v1",
      "fileType": "delimited_text",
      "execution": {
        "failFast": true,
        "maxRuntimeSeconds": 120
      },
      "checks": [
        {
          "id": "schema_check",
          "type": "schema_validation",
          "severity": "CRITICAL",
          "enabled": true,
          "params": {
            "columns": ["id", "email", "status"],
            "allowExtraColumns": false
          }
        },
        {
          "id": "status_allowed_values",
          "type": "allowed_values",
          "severity": "MEDIUM",
          "enabled": true,
          "params": {
            "column": "status",
            "values": ["ACTIVE", "INACTIVE"],
            "maxFailPercent": 0
          }
        },
        {
          "id": "id_unique",
          "type": "unique",
          "severity": "HIGH",
          "enabled": true,
          "params": {
            "column": "id",
            "maxDuplicatePercent": 0
          }
        }
      ],
      "scoring": {
        "weights": {
          "CRITICAL": 100,
          "HIGH": 50,
          "MEDIUM": 10,
          "LOW": 1
        }
      },
      "scoreActions": [
        {
          "range": { "min": 0, "max": 0 },
          "result": "PASSED",
          "actions": [
            {
              "type": "tag",
              "params": { "dqStatus": "passed", "ruleset": "customers_v1" }
            }
          ]
        },
        {
          "range": { "min": 1, "max": 1000000 },
          "result": "REJECT",
          "actions": [
            {
              "type": "quarantine",
              "params": { "location": "s3://example-quarantine/customers/" }
            }
          ]
        }
      ],
      "transformation-req": false
    }
  ]
}
```

## Analytics (Athena)

When `DqResultsEnabled=true`, Lambda writes JSON events to:

- `s3://<DqResultsBucket or InboundBucket>/<DqResultsPrefix>yyyy=.../MM=.../dd=.../HH=.../*.json`

Glue/Athena table is provisioned with partition projection so you can query immediately without crawler runs.

## Deploy

```powershell
cd c:\code\AxiomPy
sam build
sam deploy --guided --profile personal --region af-south-1
```

After deploy, upload rules file:

```powershell
$RulesBucket = aws cloudformation describe-stacks --stack-name Axiom --region af-south-1 --profile personal --query "Stacks[0].Outputs[?OutputKey=='RulesBucketName'].OutputValue" --output text
aws s3 cp .\rules\dq-config.json "s3://$RulesBucket/rules/dq-config.json" --region af-south-1 --profile personal
```

## Update Rules (No Code Deploy)

```powershell
$RulesBucket = aws cloudformation describe-stacks --stack-name Axiom --region af-south-1 --profile personal --query "Stacks[0].Outputs[?OutputKey=='RulesBucketName'].OutputValue" --output text
aws s3 cp .\rules\dq-config.json "s3://$RulesBucket/rules/dq-config.json" --region af-south-1 --profile personal
```

## Update Code

```powershell
sam build
sam deploy --profile personal --region af-south-1
```

## Local Tests

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
pytest -q
```

## Main Parameters

- `InboundBucketName` (default `axiompy-inbound`)
- `RulesKey` (default `rules/dq-config.json`)
- `RulesRefreshIntervalMs` (default `0`)
- `DqResultsEnabled` (`true`/`false`)
- `DqResultsBucket` (optional, defaults to inbound bucket when empty)
- `DqResultsPrefix` (default `dq-results/`)
- `DqIgnoredPrefixes` (default includes internal routing/logging prefixes)
- `AthenaDatabaseName` (default `axiompy_dq`)
- `AthenaTableName` (default `dq_results_json`)
