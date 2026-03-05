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
