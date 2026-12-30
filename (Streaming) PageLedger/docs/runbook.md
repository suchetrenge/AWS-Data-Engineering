# PageLedger — Console Setup & Operating Runbook

Companion to [plan.md](plan.md) and [architecture.png](architecture.png). Use
this runbook while resources are created manually in the AWS Console. Phase 4
replaces the console steps with CloudFormation templates; keep this document
for verification, recovery and troubleshooting.

## 0. Placeholders and conventions

Work in one AWS account and one Region (default `us-east-1`). Record:

| Placeholder | Example / source |
|---|---|
| `ENV` | `dev` (later `qa`, `prod`) |
| `REGION` | `us-east-1` |
| `ACCOUNT_ID` | 12-digit account ID |
| `BUCKET` | `pl-<env>-data-<account-id>` |
| `API_ID` | REST API ID created in Phase 2 |
| `WORKGROUP_ID` | Redshift Serverless workgroup **ID** (not name) |
| `PRODUCER_VERSION` | Published Lambda version number (e.g. `1`) |

- Resource names: `pl-<env>-<name>` as listed in `plan.md` §2.
- Service-managed encryption everywhere: S3 SSE-S3, DynamoDB default,
  Kinesis `alias/aws/kinesis`, SQS SSE-SQS, Redshift default. Customer-managed
  KMS keys need extra key-policy work later.
- Never store credentials or `.env` files in the repository.
- Reference items (contracts, rates) are immutable. A price or budget change
  is always a new version.
- Keep `raw/`, completed `staged/` files/manifests, `checkpoints/` and the
  warehouse ledger for the recovery horizon. Do not auto-expire them.

## 1. Phase 1 — IAM, S3, Kinesis, Firehose, producer, Glue streaming

Create resources in this order.

### 1.1 IAM execution roles

Author the policies in `infra/iam/*.json` as you create each role, then paste
the trust policy and inline permissions into the IAM console (custom trust
policy flow; do not attach broad managed policies such as AdministratorAccess).
Replace placeholders with real values.

| Role | Trusted principal | Inline permissions summary |
|---|---|---|
| `pl-<env>-producer-role` | `lambda.amazonaws.com` | `kinesis:PutRecords` on `pl-<env>-usage-stream`; `logs:CreateLogStream`/`PutLogEvents` on `/aws/lambda/pl-<env>-producer` (plus `CreateLogGroup` before first run or let Lambda create it); Phase 2 adds `dynamodb:GetItem` on `pl-<env>-contracts` and `pl-<env>-rates` |
| `pl-<env>-producer-workflow-role` | `states.amazonaws.com` | `lambda:InvokeFunction` on `arn:aws:lambda:REGION:ACCOUNT_ID:function:pl-<env>-producer:*`; CloudWatch Logs delivery actions for workflow logging |
| `pl-<env>-firehose-role` | `firehose.amazonaws.com` | Kinesis read (`DescribeStream`, `DescribeStreamSummary`, `ListShards`, `GetShardIterator`, `GetRecords`) on the stream; `s3:PutObject`, `s3:GetObject`, `s3:AbortMultipartUpload` on `raw/*` and `firehose-errors/*`; `s3:ListBucket` + `GetBucketLocation` on the bucket; `logs:PutLogEvents` on `/aws/kinesisfirehose/pl-<env>-raw-archive` |
| `pl-<env>-glue-role` | `glue.amazonaws.com` | Kinesis read on the stream; S3 read `raw/*`, `scripts/*`; read/write `staged/*`, `quarantine/*`, `checkpoints/*`, `spark-logs/*`; `logs:CreateLogGroup`/`CreateLogStream`/`PutLogEvents` on `/aws-glue/*`; `cloudwatch:PutMetricData` (namespace `Glue`); Phase 2 adds API invoke + Redshift Data API permissions below |

Producer Lambda environment: `PL_ENV=dev`, `PL_STREAM_NAME=pl-<env>-usage-stream`
(Phase 2 adds `PL_CONTRACTS_TABLE` and `PL_RATES_TABLE` plus the
sustained-mode reference preflight; count mode skips preflight). Producer
workflow is needed only for sustained (multi-segment) runs; count-mode tests
invoke the Lambda directly.

### 1.2 S3 data bucket

1. Create bucket `pl-<env>-data-<account-id>` in `REGION`; ACLs disabled;
   Block Public Access all enabled; Bucket Versioning enabled; default
   SSE-S3 encryption.
2. Create prefixes: `raw/`, `firehose-errors/`, `staged/`, `quarantine/`,
   `checkpoints/`, `spark-logs/`, `scripts/`.
3. Add bucket policy denying non-TLS requests:

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Sid": "DenyInsecureTransport",
    "Effect": "Deny",
    "Principal": "*",
    "Action": "s3:*",
    "Resource": [
      "arn:aws:s3:::pl-<env>-data-<account-id>",
      "arn:aws:s3:::pl-<env>-data-<account-id>/*"
    ],
    "Condition": {"Bool": {"aws:SecureTransport": "false"}}
  }]
}
```

### 1.3 Kinesis Data Stream

- Name `pl-<env>-usage-stream`, Provisioned, 1 shard, 72 h retention,
  SSE with `alias/aws/kinesis`. Wait for **Active**.
- Producer partitions by `tenant_id`. Increase shards only after observing
  throughput and `WriteProvisionedThroughputExceeded`.

### 1.4 Firehose delivery stream

- Name `pl-<env>-raw-archive`; source = **Amazon Kinesis Data Streams**,
  select `pl-<env>-usage-stream`.
- Destination: Amazon S3, bucket `BUCKET`.
  - S3 prefix: `raw/!{timestamp:yyyy/MM/dd/HH}/`
  - Error prefix: `firehose-errors/!{firehose:error-output-type}/!{timestamp:yyyy/MM/dd/HH}/`
  - Buffering hints: 1 MiB, 60 seconds; compression GZIP.
  - No Lambda transformation, no dynamic partitioning, no record format
    conversion (the producer emits NDJSON envelopes).
- IAM role: `pl-<env>-firehose-role`. Enable error logging to a CloudWatch
  log group/stream with 14-day retention. Wait for **Active** before producing.

### 1.5 Producer Lambda

1. Create function `pl-<env>-producer`: Author from scratch, Python 3.12,
   x86_64, existing role `pl-<env>-producer-role`, 512 MB, timeout 600 s.
   Reserved concurrency 1 if the account quota allows.
2. Package `src/pageledger` (handler e.g. `pageledger.producer.handler.lambda_handler`)
   and upload. Environment: `PL_ENV`, `PL_STREAM_NAME`.
3. Publish version `1`; record `PRODUCER_VERSION`. For sustained runs, pin
   this version in `pl-<env>-producer-workflow`.

Test input (count mode, see `plan.md` §10):

```json
{"run_id":"baseline-001","count":100,"duplicate_every":10,"start_time":"2026-10-18T10:00:00Z","tenant_id":"meridian-legal","contract_version":"v1"}
```

Expected return: `unique_operations=100`, `delivered_records=110`,
`expected_pages=2000`. From Phase 2, seed the reference tables first if you
run sustained mode (count mode leaves reference validation to Glue).

### 1.6 Producer workflow (sustained runs)

Standard state machine `pl-<env>-producer-workflow`, role
`pl-<env>-producer-workflow-role`, definition
`infra/stepfunctions/producer-workflow.asl.json`. Invokes a pinned producer
version in sequential five-minute segments, passing `next_input` until
`complete=true`. Task timeout 660 s, state-machine timeout 14,400 s. Usage in
`plan.md` §10 (`producer_sustained`).

### 1.7 Glue streaming job

> **Local alternative (no Glue DPU cost):** while developing, skip creating and
> running the AWS Glue job and run the same script locally with the official
> AWS Glue 5.0 Docker image against the real Kinesis stream and S3 bucket.
> Use your host AWS profile (permissions mirroring `pl-<env>-glue-role`) and a
> `local-*` generation. See [local-glue.md](local-glue.md) for setup,
> commands, expected S3 outputs, costs and parity limits.

1. Upload `glue/usage_stream.py` to `s3://BUCKET/scripts/usage_stream.py`.
2. Create Glue job `pl-<env>-usage-stream`: Spark Streaming, Glue 5.0,
   Python, G.1X × 2 workers, role `pl-<env>-glue-role`, max concurrent runs 1,
   retries 0, job bookmarks disabled. Spark UI logs → `s3://BUCKET/spark-logs/`;
   temp dir → `s3://BUCKET/staged/glue-temp/`.
3. Arguments (Phase 1 subset):

```text
--REGION=REGION
--BUCKET=BUCKET
--STREAM_ARN=arn:aws:kinesis:REGION:ACCOUNT_ID:stream/pl-<env>-usage-stream
--GENERATION=live-001
--PROCESSING_VERSION=v1
--RUN_MODE=live
--REPLAY_PREFIX=unused
--REPLAY_FROM=unused
--REPLAY_TO=unused
--FAIL_AFTER_COMMIT_BATCH=-1
--conf=spark.speculation=false
--additional-python-modules=boto3==1.40.0,botocore==1.40.0,s3transfer==0.13.1
```

### 1.8 Phase 1 verification

1. Start `pl-<env>-usage-stream` (or the local Glue container from
   `local-glue.md`) and wait for the streaming query to initialize (several
   minutes on first run; local container can be faster).
2. Invoke `pl-<env>-producer` with the baseline input above.
3. Check S3:
   - `raw/yyyy/MM/dd/HH/*.gz` contains NDJSON envelopes
     `{"payload": "<event json>"}` (Firehose flush may lag up to 60 s).
   - `staged/live-001/0/ready.json` (or first batch id) exists with
     `input_count` equal to delivered records for that batch,
     `rejected_count=0`.
   - `checkpoints/live-001/` exists and grows after commits.
4. Re-run the same baseline input; staged batch files may be reused, and no
   extra unique outputs appear.
5. Optional replay check: stop streaming, create/run a batch job
   `pl-<env>-usage-replay` with `RUN_MODE=replay`, fixed `REPLAY_PREFIX`,
   `REPLAY_FROM=2026-10-18T00:00:00Z`, `REPLAY_TO=2026-10-19T00:00:00Z`,
   `GENERATION=replay-001`.

## 2. Phase 2 — DynamoDB, lookup API, Redshift warehouse

### 2.1 DynamoDB

- Create on-demand tables:
  - `pl-<env>-rates`: partition key `rate_id` (String)
  - `pl-<env>-contracts`: partition key `tenant_id` (String), sort key
    `contract_version` (String)
- Enable PITR; no TTL, no GSIs, no streams.
- Seed the items from `infra/seed/reference-items.json` (DynamoDB JSON view
  in console or seed script/Lambda). Seed values are defined in `plan.md` §3.
- Create `pl-<env>-cases` (partition key `case_id`, String) now or in Phase 3.

### 2.2 Lookup API

1. Create REST API `pl-<env>-api` (Regional), record `API_ID`.
2. Lambda `pl-<env>-context`: Python 3.12, 256 MB, 30 s, role
   `pl-<env>-context-role` (DynamoDB `BatchGetItem`/`GetItem` on contracts and
   rates, own logs), env `PL_CONTRACTS_TABLE=pl-<env>-contracts`,
   `PL_RATES_TABLE=pl-<env>-rates`, reserved concurrency 4 if quota permits.
3. Resource `/billing-context` → child `/batch` → method `POST` → Lambda proxy
   integration `pl-<env>-context`; **Method request → Authorization: AWS_IAM**;
   API key not required.
4. Deploy API to stage `v1`; set throttle 20 rps / burst 40. Record base URL:
   `https://API_ID.execute-api.REGION.amazonaws.com/v1`.
5. Update `pl-<env>-glue-role` with:
   - `execute-api:Invoke` on
     `arn:aws:execute-api:REGION:ACCOUNT_ID:API_ID/v1/POST/billing-context/batch`
   - `redshift-data:ExecuteStatement`, `DescribeStatement`, `CancelStatement`
     (regional wildcard resource + region condition)
   - `redshift-serverless:GetCredentials` on
     `arn:aws:redshift-serverless:REGION:ACCOUNT_ID:workgroup/WORKGROUP_ID`
6. Optional client request: `POST <base>/billing-context/batch` with
   `{"keys":[{"tenant_id":"meridian-legal","contract_version":"v1"}]}` signed
   with SigV4 (`execute-api`). Response returns the rate snapshot or
   `CONTRACT_NOT_FOUND` / `RATE_NOT_FOUND` per key.

### 2.3 Redshift Serverless

1. Create role `pl-<env>-copy-role`: trust `redshift.amazonaws.com` and
   `redshift-serverless.amazonaws.com`; allow `s3:GetObject` on
   `arn:aws:s3:::BUCKET/staged/*`, `s3:ListBucket` + `s3:GetBucketLocation`
   on the bucket.
2. Create namespace `pl-<env>-namespace` and workgroup `pl-<env>-workgroup`
   (base capacity smallest available, e.g. 8 RPU; default VPC; publicly
   accessible off; enhanced VPC routing off). Associate the copy role with
   the namespace as default. Record `WORKGROUP_ID`.
3. Open Query Editor v2 → workgroup `pl-<env>-workgroup`, database
   `pageledger`, as admin. Run in order:
   1. `infra/sql/schema.sql`
   2. `infra/sql/commit_batch.sql`
   3. Verify tables `pl.usage_fact`, `pl.batch_commits`, `pl.alert_outbox`,
      `pl.writer_lock` and views `pl.tenant_usage`, `pl.daily_usage`.
   4. Run `infra/sql/reports.sql` queries as smoke checks.
4. Add to the Glue job args: `--CONTEXT_URL=https://API_ID.execute-api.REGION.amazonaws.com/v1/billing-context/batch`,
   `--WORKGROUP_NAME=pl-<env>-workgroup`, `--DATABASE=pageledger`,
   `--COPY_ROLE_ARN=arn:aws:iam::ACCOUNT_ID:role/pl-<env>-copy-role`.
5. Re-upload the Phase 2 `glue/usage_stream.py` to S3 and restart the job
   with the same `GENERATION` only if its configuration is unchanged;
   otherwise allocate a new generation (e.g. `live-002`).

### 2.4 Phase 2 verification

Run the acceptance table in `plan.md` §7 (baseline, duplicate retry, rate
change, missing reference, conflict, commit-before-checkpoint recovery, API
outage, replay). Use Query Editor v2 for checks:

```sql
SELECT * FROM pl.tenant_usage
WHERE tenant_id = 'meridian-legal'
  AND billing_period = DATE '2026-10-01'
  AND processing_version = 'v1';
-- baseline: operations=100, billable_pages=2000, estimated_total=800.000000

SELECT generation, batch_id, input_count, valid_count, rejected_count,
       inserted_count, publish_alerts, manifest_uri
FROM pl.batch_commits
ORDER BY generation, batch_id;

SELECT case_id, tenant_id, billing_period, estimated_total, budget_amount,
       created_at, sent_at
FROM pl.alert_outbox
ORDER BY created_at;
```

## 3. Phase 3 — Budget alerts

1. **DynamoDB**: `pl-<env>-cases` (PK `case_id`) if not created yet.
2. **SNS**: Standard topic `pl-<env>-budget-alerts`, email subscription
   (confirm it). Record `TOPIC_ARN`.
3. **SQS**: Standard `pl-<env>-alert-dlq` (14-day retention) and
   `pl-<env>-alert-queue` (4-day retention, 180 s visibility, 20 s
   long-poll, SSE-SQS); DLQ redrive policy max receives 5 on the main queue.
   Copy queue URL to dispatcher env.
4. **Lambdas** (all role-scoped per `plan.md` §2):
   - `pl-<env>-dispatcher`: 256 MB, 240 s, reserved concurrency 1,
     `PL_WORKGROUP_NAME`, `PL_DATABASE=pageledger`, `PL_ALERT_QUEUE_URL`.
   - `pl-<env>-starter`: 256 MB, 30 s, `PL_STATE_MACHINE_ARN`; SQS trigger on
     `pl-<env>-alert-queue`, batch size 1, `ReportBatchItemFailures` enabled,
     max concurrency 2.
   - `pl-<env>-cases`: 256 MB, 15 s, `PL_CASES_TABLE=pl-<env>-cases`.
5. **Budget workflow**: Standard state machine `pl-<env>-budget-workflow`,
   role `pl-<env>-workflow-role`, definition
   `infra/stepfunctions/budget-workflow.asl.json`; add its ARN to starter env.
   Steps: open case → publish opened notification → wait 120 s → escalate if
   still open → publish escalation. Timeout 1,800 s.
6. **API route**: on `pl-<env>-api`, add `/cases` → `{case_id}` → `/ack`,
   `POST`, Lambda proxy to `pl-<env>-cases`, **AWS_IAM**. Redeploy to stage
   `v1`.
7. **Schedule**: EventBridge rule `pl-<env>-dispatch-outbox`, schedule
   `rate(1 minute)`, target `pl-<env>-dispatcher` with constant input `{}`.
8. **Monitoring** (recommended before heavy tests):
   - CloudWatch alarms for Lambda errors/throttles (producer, dispatcher,
     starter, context), API Gateway 5XX, SQS oldest message age and DLQ
     depth, Step Functions failed/timed out, Firehose S3 freshness. Send
     alarm actions to `pl-<env>-budget-alerts` (allow
     `cloudwatch.amazonaws.com` to publish via topic policy).
   - EventBridge rule for Glue job state `FAILED`/`TIMEOUT` on
     `pl-<env>-usage-stream` and `pl-<env>-usage-replay` → SNS topic.
   - Set 14-day retention on all project log groups.

### Phase 3 verification

- After a batch crosses a budget, `pl.alert_outbox` has one row with
  `sent_at` null; within ~1 minute `sent_at` is set, an execution named
  after `case_id` starts, `pl-<env>-cases` has the item, and the email
  arrives.
- Acknowledge within 120 s via `POST <base>/cases/<case_id>/ack` signed with
  SigV4 (client identity needs `execute-api:Invoke` on that route):
  status `ACKNOWLEDGED`, no escalation email; repeated ack preserves the
  first `acknowledged_at`.
- No ack before 120 s → status `ESCALATED` and second email.
- Duplicate SQS delivery / retried workflow does not create a second case.

## 4. Phase 4 — CI/CD

Follow `plan.md` §9. Commands CodeBuild runs:

```bash
uv sync --frozen
uv run ruff check .
uv run pytest
```

Stack deploy order per environment: `foundation` → `compute` → `streaming`
→ `warehouse`. Pipeline: Source → Build & Test → Deploy dev → (smoke) →
Approve → Deploy qa → Approve → Deploy prod.

## 5. Operating and recovery notes

- **Stop / pause:** stop producer workflow executions and let any active
  Lambda segment finish; let Glue drain; stop the live Glue job; disable the
  dispatcher schedule. Keep reference data, staged output, checkpoints and
  warehouse tables for recovery. Kinesis retention keeps advancing.
- **Producer retry:** repeat the exact input with the same `run_id` and same
  pinned Lambda version. Use a fresh `run_id` for new workloads.
- **Context API outage:** Glue retries transient failures and fails the
  batch; it must not mark records as `CONTRACT_NOT_FOUND`. Restore the API
  and restart the same generation. Firehose archive continues independently.
- **Crash after warehouse commit, before checkpoint:** restart the same
  generation; `pl.commit_batch` finds the matching ledger row and returns
  without re-inserting facts.
- **Changed processing logic:** new `GENERATION` + new `PROCESSING_VERSION`
  and bump `CODE_VERSION`; never overwrite historical reference items.
- **Replay:** stop live job; freeze a delivered `raw/` prefix; run
  `pl-<env>-usage-replay` with a new `replay-*` generation and event-time
  bounds. Replay never inserts outbox rows (`publish_alerts=false`).
- **Full cleanup order:** stop workflows/Glue → disable schedules and SQS
  trigger → delete Firehose then Kinesis → delete rules/workflows/Lambdas/API
  → delete SQS/SNS → delete Redshift workgroup/namespace → delete DynamoDB
  tables → empty and delete S3 bucket (all versions) → delete alarms/log
  groups/IAM roles.

## 6. Troubleshooting quick table

| Symptom | First checks |
|---|---|
| API returns 403 | URL includes `API_ID`, stage `v1`, correct path; `AWS_IAM`; SigV4 service `execute-api` and Region; role `execute-api:Invoke` ARN matches stage/verb/path; redeploy API after method changes |
| `CONTRACT_NOT_FOUND` / `RATE_NOT_FOUND` | Exact DynamoDB key strings and seeded items; validity window against `event_time`; missing versions go to quarantine |
| DynamoDB throttling / `UnprocessedKeys` | Retry with backoff; exhaustion fails as 5xx, never "not found". Check capacity and reserved concurrency |
| Data API access denied | Workgroup **ID** vs name; `redshift-serverless:GetCredentials`; IAM-mapped DB user exists; schema grants |
| COPY cannot read staged file | `pl-<env>-copy-role` attached to namespace as default; manifest paths under `staged/`; bucket policy TLS; same Region |
| Batch conflict error | A committed `(generation, batch_id)` was reused with different manifest/counts; do not edit ledger rows or overwrite facts — investigate and use a new generation |
| "Generation configuration changed" | Reusing a generation with different mode/version/URL/bucket/range; restore original config or allocate a new generation |
| Replay finds no input | Actual Firehose arrival-time prefix, Firehose delivery complete, event-time bounds; an empty selection writes no ledger row |
| `sent_at` set but no email | That only proves SQS acceptance; check budget workflow execution, case item, SNS subscription confirmation, spam filters |
| Queue messages repeat | Confirm `ReportBatchItemFailures`, Lambda errors, visibility timeout; duplicates are expected and safe |
| Missing data after stream retention | Reconcile from `raw/` archive with a replay generation; a period absent from both stream and archive cannot be recovered |
