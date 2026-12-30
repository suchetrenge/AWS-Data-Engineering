# PageLedger — Implementation Plan

> Working name: **PageLedger** (proposed replacement for "MeterGuard"; see §2).
> This plan is the source of truth for what we build and in which order.
> Tick the progress checkboxes in §11 as each step lands.

## 1. Goal and scope

PageLedger meters usage from a document-processing service and turns it into
deduplicated customer usage totals, estimated charges, and asynchronous budget
alerts on AWS.

**In scope**

- Deterministic synthetic completion-event generator (Lambda) → Kinesis.
- Independent raw archive of every stream record (Firehose → S3).
- Streaming enrichment with historical pricing: Glue Spark Streaming → lookup
  API → S3 staged output → Redshift Serverless warehouse commit.
- Immutable contract/rate reference data in DynamoDB.
- Budget-alert pipeline: warehouse outbox → SQS → Step Functions → SNS email,
  with acknowledgement/escalation state in DynamoDB.
- CI/CD for `dev`, `qa`, `prod` using CodePipeline + CodeBuild + CloudFormation.

**Out of scope**

- Tax, credits, invoice finalization, payment collection, PDF processing.
- Hard real-time spend enforcement; alerts are asynchronous.
- Multi-region / multi-account setup.

**Core correctness rules**

1. One warehouse fact per `(tenant_id, event_id, processing_version)`.
2. Contracts and rates are immutable; a price change is a new version.
3. At-least-once delivery everywhere; effects are made idempotent at the
   warehouse commit, S3 manifest write, and conditional DynamoDB case updates.
4. A batch is committed to the warehouse **before** the Glue checkpoint moves.

## 2. Naming

Recommended project name: **PageLedger** — it names the two things the system
manages: processed pages and the immutable usage/charge ledger. Other options:
`UsageLedger`, `PagePulse`, `MeterFlow`, `ChargeTrail`.

All runtime resources are per-environment and follow `pl-<env>-<name>`, where
`<env>` is `dev`, `qa`, or `prod`. Examples below use `dev`; CI/CD in Phase 4
creates the same set for `qa` and `prod`. Region: `us-east-1` (parameterised).
Account ID appears as `<acct>`.

### Resource names (per environment)

| Service | Name | Notes |
|---|---|---|
| S3 | `pl-<env>-data-<acct>` | Data lake. Prefixes: `raw/`, `firehose-errors/`, `staged/`, `quarantine/`, `checkpoints/`, `spark-logs/`, `scripts/` |
| Kinesis Data Stream | `pl-<env>-usage-stream` | Provisioned, 1 shard, 72 h retention, SSE (`alias/aws/kinesis`) |
| Data Firehose | `pl-<env>-raw-archive` | Kinesis → S3 `raw/`, 1 MiB / 60 s buffer, GZIP |
| DynamoDB | `pl-<env>-contracts`, `pl-<env>-rates`, `pl-<env>-cases` | On-demand, PITR on |
| Lambda | `pl-<env>-producer`, `-context`, `-dispatcher`, `-starter`, `-cases` | Python 3.12, x86_64 |
| API Gateway (REST) | `pl-<env>-api` | Stage `v1`, `AWS_IAM` auth on every method |
| Glue jobs | `pl-<env>-usage-stream`, `pl-<env>-usage-replay` | Glue 5.0, Spark; streaming and batch |
| Redshift Serverless | workgroup `pl-<env>-workgroup`, namespace `pl-<env>-namespace` | Database `pageledger`, schema `pl` |
| SNS | `pl-<env>-budget-alerts` | Email subscription |
| SQS | `pl-<env>-alert-queue`, `pl-<env>-alert-dlq` | Main queue + DLQ (max receives 5) |
| Step Functions | `pl-<env>-producer-workflow`, `pl-<env>-budget-workflow` | Standard workflows |
| EventBridge rule | `pl-<env>-dispatch-outbox` | Schedule, rate 1 minute |
| CloudWatch Logs | `/aws/lambda/pl-<env>-*`, `/aws/vendedlogs/states/pl-<env>-*`, `/aws/kinesisfirehose/pl-<env>-raw-archive` | 14-day retention |
| CodePipeline | `pl-pipeline` | Shared CI/CD pipeline (Phase 4) |
| CodeBuild | `pl-build`, `pl-pr-build` | Shared build/test projects |
| S3 artifacts | `pl-cicd-artifacts-<acct>` | Shared pipeline artifact bucket |
| CloudFormation | `pl-<env>-foundation`, `-compute`, `-streaming`, `-warehouse`, and `pl-cicd` | Stacks |

### IAM roles and where they are used

| IAM role | Used by | Permissions (least privilege) |
|---|---|---|
| `pl-<env>-producer-role` | Lambda `pl-<env>-producer` | `kinesis:PutRecords` on stream; `dynamodb:GetItem` on contracts + rates; own log group |
| `pl-<env>-producer-workflow-role` | Step Functions `pl-<env>-producer-workflow` | `lambda:InvokeFunction` on `pl-<env>-producer`; workflow log delivery |
| `pl-<env>-firehose-role` | Firehose `pl-<env>-raw-archive` | Read stream (`DescribeStream*`, `ListShards`, `GetShardIterator`, `GetRecords`); `s3:PutObject`/`GetObject`/`AbortMultipartUpload` on `raw/*`, `firehose-errors/*`; Firehose log group |
| `pl-<env>-glue-role` | Glue jobs `pl-<env>-usage-stream`, `pl-<env>-usage-replay` | Read stream; `execute-api:Invoke` on `POST /v1/billing-context/batch`; S3 read `raw/*`, read/write `staged/*`, `quarantine/*`, `checkpoints/*`, `spark-logs/*`; `redshift-data:ExecuteStatement`/`DescribeStatement`/`CancelStatement`, `redshift-serverless:GetCredentials` on workgroup; Glue logs + metrics |
| `pl-<env>-context-role` | Lambda `pl-<env>-context` | `dynamodb:BatchGetItem` on contracts + rates; own log group |
| `pl-<env>-copy-role` | Redshift namespace `pl-<env>-namespace` (used by `COPY` inside `pl.commit_batch`) | `s3:GetObject` on `staged/*`; `s3:ListBucket` + `GetBucketLocation` on bucket |
| `pl-<env>-dispatcher-role` | Lambda `pl-<env>-dispatcher` | `redshift-data` statement actions + `GetCredentials` on workgroup; `sqs:SendMessage` on alert queue; own log group |
| `pl-<env>-starter-role` | Lambda `pl-<env>-starter` | `sqs:ReceiveMessage`/`DeleteMessage`/`GetQueueAttributes` on alert queue; `states:StartExecution` on budget workflow; `states:DescribeExecution`; own log group |
| `pl-<env>-cases-role` | Lambda `pl-<env>-cases` | `dynamodb:GetItem`/`PutItem`/`UpdateItem` on cases table; own log group |
| `pl-<env>-workflow-role` | Step Functions `pl-<env>-budget-workflow` | `lambda:InvokeFunction` on `pl-<env>-cases`; `sns:Publish` on budget topic; workflow log delivery |
| `pl-cicd-codepipeline-role` | CodePipeline `pl-pipeline` | Artifact bucket access, `codebuild:StartBuild`, CloudFormation change-set actions, `iam:PassRole` to `pl-cicd-cloudformation-role` |
| `pl-cicd-codebuild-role` | CodeBuild `pl-build`, `pl-pr-build` | Logs, artifact bucket read/write, KMS if configured |
| `pl-cicd-cloudformation-role` | CodePipeline CloudFormation deploy actions | Deploy `pl-<env>-*` stacks, manage stack resources, `iam:PassRole` only to `pl-<env>-*` execution roles |
| `pl-operator-api-invoke-policy` | Operator/API client identity (not a role owned by the stack) | `execute-api:Invoke` on `POST /v1/cases/*/ack` |

## 3. Data contracts

### Usage event (produced to Kinesis)

```json
{
  "event_id": "8f2c...64-hex-chars",
  "tenant_id": "meridian-legal",
  "request_id": "REQ-baseline-001-000000000",
  "event_time": "2026-10-18T10:00:00Z",
  "service": "document_extraction",
  "pages_processed": 20,
  "outcome": "SUCCESS",
  "contract_version": "v1"
}
```

- `event_id = sha256("{tenant_id}:{run_id}:{index}")` hex — stable across retries.
- Transport envelope on Kinesis: NDJSON, one JSON object per record:
  `{"payload": "<usage event as JSON string>"}`; partition key = `tenant_id`.
- Count mode (`count`, `duplicate_every`, `start_time`, `tenant_id`,
  `contract_version`) creates fixed 20-page operations advancing 1 s each.
- Sustained mode (`mode="sustained"`, `run_id`, `duration_seconds` 1–3600,
  `events_per_second` 1–250, `duplicate_every`, `start_time`) rotates four
  customers, advances event time by `1/events_per_second` s per operation, and
  emits ~2 % `FAILED` operations with 0 pages deterministically.
- `duplicate_every=N` re-sends every N-th operation; `0` disables duplicates.

### Reference data (DynamoDB, immutable)

| Table | Key | Attributes |
|---|---|---|
| `pl-<env>-rates` | `rate_id` (S) | `service`, `currency`, `rate_per_page` (N) |
| `pl-<env>-contracts` | `tenant_id` (S), `contract_version` (S) | `rate_id`, `valid_from`, `valid_to`, `budget_amount` (N), `budget_policy_version`; optional `currency` check label |
| `pl-<env>-cases` | `case_id` (S) | `tenant_id`, `billing_period`, `processing_version`, `budget_policy_version`, `status`, `opened_at`, `acknowledged_at`, `escalated_at`, `execution_arn` |

Seed set (`infra/seed/reference-items.json`):

| Rate | service | currency | rate_per_page |
|---|---|---|---|
| `document-v1` | `document_extraction` | INR | 0.40 |
| `document-v2` | `document_extraction` | INR | 0.30 |

| Tenant | Contract | Rate | Valid from (UTC) | Valid to (UTC) | Budget (INR) | Budget policy | Category (pages on success) |
|---|---|---|---|---|---|---|---|
| `meridian-legal` | `v1` | `document-v1` | 2026-01-01T00:00:00Z | 2026-10-18T12:00:00Z | 500 | `monthly-500-v1` | Fixed 20 in count mode |
| `meridian-legal` | `v2` | `document-v2` | 2026-10-18T12:00:00Z | open | 500 | `monthly-500-v1` | Fixed 20 in count mode |
| `northstar-lending` | `v1` | `document-v1` | 2026-01-01T00:00:00Z | open | 75000 | `monthly-scale-v1` | Loan applications, 8–45 |
| `harborline-claims` | `v1` | `document-v1` | 2026-01-01T00:00:00Z | open | 30000 | `monthly-scale-v1` | Insurance claims, 3–24 |
| `cedar-logistics` | `v1` | `document-v1` | 2026-01-01T00:00:00Z | open | 20000 | `monthly-scale-v1` | Shipment documents, 1–8 |
| `quill-invoices` | `v1` | `document-v1` | 2026-01-01T00:00:00Z | open | 15000 | `monthly-scale-v1` | Invoices, 1–5 |

### S3 data lake (`pl-<env>-data-<acct>`)

| Prefix | Written by | Content |
|---|---|---|
| `raw/yyyy/MM/dd/HH/` | Firehose | GZIP NDJSON archive of every Kinesis record (arrival time, UTC) |
| `firehose-errors/` | Firehose | Delivery failures / transformed-record errors |
| `scripts/usage_stream.py` | CI/upload | Glue job script |
| `staged/<generation>/<batch_id>/` | Glue | Enriched batch file + `ready.json` manifest (written with conditional `IfNoneMatch`) |
| `quarantine/<generation>/<batch_id>/` | Glue | Invalid or unresolved records with reason codes |
| `checkpoints/<generation>/` | Glue | Spark streaming/batch checkpoint |
| `spark-logs/` | Glue | Spark UI logs |

### Warehouse (Redshift Serverless, DB `pageledger`, schema `pl`)

Same design as the reference warehouse module:

- `pl.usage_fact`: one immutable row per `(tenant_id, event_id, processing_version)`
  with source fields, resolved reference snapshot (`rate_id`, `currency`,
  `rate_per_page`, `estimated_charge`, `budget_amount`,
  `budget_policy_version`), `billing_period`, and `source_hash` / `result_hash`.
- `pl.batch_commits`: one row per `(generation, batch_id)` with input/valid/
  rejected/inserted counts, `manifest_uri`, `publish_alerts`, `committed_at`.
- `pl.alert_outbox`: `case_id`, tenant, billing period, processing version,
  budget policy version, currency, `estimated_total` at threshold crossing,
  budget, `created_at`, `sent_at`.
- `pl.writer_lock`: single-row lock table used to serialize commits.
- `pl.commit_batch(...)` stored procedure (atomic `SECURITY DEFINER`):
  1. `LOCK TABLE pl.writer_lock`; check `pl.batch_commits` for an identical
     retry (same config/counts/manifest) and return if already committed, or
     raise on conflicting reuse of the batch key.
  2. `COPY` the manifest's staged file(s) with `pl-<env>-copy-role` into a temp table.
  3. Validate/dedupe by fact key, compare `source_hash`/`result_hash` against
     existing rows and raise on conflicts; insert only new fact keys.
  4. When `publish_alerts = true`, evaluate month-to-date estimated totals per
     `(tenant_id, billing_period, processing_version, budget_policy_version)` and
     insert one `pl.alert_outbox` row per crossed budget with a deterministic
     `case_id`; never insert outbox rows when `publish_alerts = false` (replay).
  5. Insert the `pl.batch_commits` ledger row in the same transaction.
- Views: `pl.tenant_usage` (monthly totals by processing version) and
  `pl.daily_usage` (UTC event date totals). Reports must filter one
  `processing_version`.
- Pricing: `estimated_charge = 0` when `outcome != 'SUCCESS'`; otherwise
  `pages_processed * rate_per_page` using `Decimal`, 6 decimal places.

## 4. Target repository layout

```text
.
├── .env.example
├── .gitignore                 # ignores inputs/, .venv, secrets, build output
├── AGENTS.md                  # instructions for coding agents (canonical)
├── CLAUDE.md                  # imports AGENTS.md
├── README.md                  # short overview + quickstart
├── pyproject.toml             # uv project (package: pageledger)
├── uv.lock
├── src/pageledger/
│   ├── config.py              # env-driven settings, pl-<env>-* names (exists)
│   ├── events.py              # event validation, hashing, envelope encode/decode    [P1]
│   ├── producer/              # Lambda handler: deterministic generator + pacing    [P1]
│   ├── pricing.py             # Decimal pricing, billing period, result hash        [P2]
│   ├── context_api/           # Lambda handler: contract/rate lookup                [P2]
│   ├── warehouse/             # Redshift Data API client, SQL helpers               [P2]
│   ├── dispatcher/            # Lambda handler: outbox -> SQS                       [P3]
│   ├── starter/               # Lambda handler: SQS -> Step Functions               [P3]
│   └── cases/                 # Lambda handler: case state + acknowledgement        [P3]
├── glue/usage_stream.py       # PySpark streaming + replay + commit                 [P1→P2]
├── local/glue/
│   ├── docker-compose.yml     # Official Glue 5.0 local runtime → real Kinesis/S3   [done]
│   └── .env.example           # Local profile, pl-dev-* names, local-* generation   [done]
├── infra/
│   ├── iam/                   # trust + permission policies per role (JSON/templates) [P1→P3]
│   ├── seed/reference-items.json                                                    [P2]
│   ├── sql/{schema,commit_batch,reports}.sql                                        [P2]
│   ├── stepfunctions/{producer,budget}-workflow.asl.json                            [P1/P3]
│   ├── cloudformation/        # foundation/compute/streaming/warehouse/cicd         [P4]
│   └── env/{dev,qa,prod}.json # per-env parameters                                  [P4]
├── tests/                     # pytest unit tests; moto for AWS boundaries
├── docs/
│   ├── plan.md                # this file
│   ├── architecture-high-level.png  # high-level flow with AWS service icons
│   ├── architecture.png       # detailed architecture (resources + IAM roles)
│   ├── data-model.png         # keys, tables, S3 zones, warehouse procedure
│   ├── local-glue.md          # how to run the Glue job locally against Kinesis/S3
│   └── runbook.md             # AWS Console setup + operating/recovery manual
└── inputs/                    # reference-only, git-ignored (do not modify)
```

Implementation order and status are tracked in §11.

## 5. Phase 0 — Repository scaffold (done)

- [x] `uv` project, `src/` layout, `pageledger.config.Settings`, smoke tests.
- [x] `.gitignore` (ignores `inputs/`), `.env.example`, `AGENTS.md`, `CLAUDE.md`.
- [x] `docs/plan.md`, `docs/runbook.md`, `docs/local-glue.md`, new
      `docs/architecture-high-level.png`, `docs/architecture.png`,
      `docs/data-model.png`.
- [x] Local Glue 5.0 Docker environment (`local/glue/`) so the Glue streaming
      job can run locally against real Kinesis + S3 instead of a paid AWS Glue
      job.
- Exit check: `uv sync --frozen && uv run pytest && uv run ruff check .` pass
  without AWS credentials.

## 6. Phase 1 — Streaming ingestion and durable output

Use the [dev implementation guides](plan-based-implementation/README.md) for
the console and Docker sequences. The Docker job uses the available Spark SQL
Kinesis connector with `--SOURCE spark`. The managed job uses its Glue
connector with `--SOURCE glue` and a separate checkpoint.


**Outcome:** events flow producer → Kinesis → (Firehose archive + Glue
streaming validation/dedup) → S3 `staged/` output; invalid records go to
`quarantine/`; every raw record is archived. No pricing/API/warehouse yet.

> **Local Glue note:** Glue jobs can be developed and tested locally against
> the real Kinesis stream and S3 bucket using the official AWS Glue 5.0 Docker
> image (`local/glue/`, `docs/local-glue.md`). This avoids AWS Glue DPU
> charges while iterating; Kinesis/S3/Redshift charges still apply. The AWS
> Glue job `pl-<env>-usage-stream` is only needed when running on AWS (a short
> dev validation run and `qa`/`prod` deploys).

Resources created manually in the AWS Console for this phase (settings in
`docs/runbook.md`): S3 bucket, Kinesis stream, Firehose delivery stream,
Lambda producer, Glue job `pl-<env>-usage-stream`, and roles
`pl-<env>-producer-role`, `pl-<env>-producer-workflow-role`,
`pl-<env>-firehose-role`, `pl-<env>-glue-role`.

Step-by-step:

1. **IAM roles** — write `infra/iam/producer.json`, `producer-workflow.json`,
   `firehose.json`, `glue.json` (trust + inline policy, placeholders for
   region/account/bucket). Create roles in IAM with the exact names from §2/§3.
2. **S3 bucket** — create `pl-<env>-data-<acct>`: general purpose, ACLs
   disabled, Block Public Access all on, versioning on, SSE-S3. Create prefixes
   `raw/`, `firehose-errors/`, `staged/`, `quarantine/`, `checkpoints/`,
   `spark-logs/`, `scripts/`. Add bucket policy denying non-TLS requests.
   Retention note: never expire active checkpoints or referenced staged files.
3. **Kinesis stream** — `pl-<env>-usage-stream`, provisioned, 1 shard,
   encryption `alias/aws/kinesis`, retention 72 h. Wait for Active.
4. **Firehose** — `pl-<env>-raw-archive`: source Kinesis stream; destination S3
   with prefix `raw/!{timestamp:yyyy/MM/dd/HH}/`, error prefix
   `firehose-errors/!{firehose:error-output-type}/!{timestamp:yyyy/MM/dd/HH}/`;
   buffering 1 MiB / 60 s; GZIP; no transform, no format conversion; role
   `pl-<env>-firehose-role`; error logs to its CloudWatch group. Wait for Active.
5. **Producer code** — `src/pageledger/events.py` + `src/pageledger/producer/`:
   - validate inputs (ranges above), deterministic event creation, envelope
     encoding, paced `PutRecords` with per-record retry on partial failures,
     structured progress log every 30 s in sustained mode;
   - handler `lambda_handler(event, context)`; environment `PL_ENV`,
     `PL_STREAM_NAME`. Phase 2 adds `PL_CONTRACTS_TABLE` /
     `PL_RATES_TABLE` and a sustained-mode DynamoDB preflight that fails
     fast when seeded references are missing or do not cover the interval;
     count mode leaves pricing validation to Glue so the quarantine path
     can be tested.
   - deploy as Lambda `pl-<env>-producer` (512 MB, 600 s timeout, reserved
     concurrency 1) and publish version `1`.
6. **Producer workflow (sustained runs only)** — Step Functions
   `pl-<env>-producer-workflow` with role `pl-<env>-producer-workflow-role`:
   sequential 5-minute Lambda segments that carry `next_input` until
   `complete=true` (definition `infra/stepfunctions/producer-workflow.asl.json`).
   Count-mode tests invoke the Lambda directly.
7. **Glue streaming job** — `glue/usage_stream.py` + job `pl-<env>-usage-stream`:
   - Glue 5.0, Spark Streaming, role `pl-<env>-glue-role`, G.1X × 2 workers,
     max concurrent runs 1, retries 0, job bookmarks disabled,
     `--conf spark.speculation=false`, pinned
     `--additional-python-modules boto3==1.40.0,botocore==1.40.0,s3transfer==0.13.1`.
   - Read Kinesis with 30 s micro-batches; decode envelope, validate fields
     (required strings, RFC3339 timezone, outcome in `SUCCESS|FAILED`,
     non-negative integer pages, allowed limit), dedupe inside the batch by
     `(tenant_id, event_id, processing_version)`.
   - Phase-1 transformation writes enriched-enough records (source fields +
     validation flags + `source_hash`) as newline JSON (or Parquet) to
     `staged/<generation>/<batch_id>/part-*.json.gz`, plus
     `ready.json` manifest (`batch_id`, counts, file list) written with
     conditional `IfNoneMatch`; rejected records to `quarantine/...` with
     `reason_code` (`INVALID_JSON`, `INVALID_EVENT`, `OUTCOME_INVALID`, …).
   - Job args: `--REGION`, `--BUCKET`, `--STREAM_ARN`, `--GENERATION`,
     `--PROCESSING_VERSION`, `--RUN_MODE live|replay`, replay bounds,
     `--FAIL_AFTER_COMMIT_BATCH -1`. Persist a generation config guard in the
     checkpoint path so a generation cannot be reused with different settings.
   - Unity of work: keep transformation/validation as pure functions at module
     level so they can be unit-tested without Spark.
8. **Tests** — pytest: determinism of `event_id`/payload, duplicate injection,
   partial `PutRecords` retry (moto or stubbed client), event validation rules,
   manifest conditional write, quarantine reason codes. Pure validation and
   transformation functions stay testable in `.venv`; Spark/Glue integration
   runs use the local container.
9. **Local Glue run (instead of creating the AWS Glue job)** — set up
   `local/glue/.env` from the example, start the Glue 5.0 container, start the
   producer, and run `spark-submit /home/hadoop/workspace/glue/usage_stream.py`
   with `--GENERATION=local-001` against the real `pl-dev-usage-stream` and
   `pl-dev-data-<account-id>`. Outputs land in `staged/local-001/`,
   `quarantine/local-001/` and `checkpoints/local-001/`. Full commands,
   prerequisites and cost/parity notes: `docs/local-glue.md`.
10. **Verification** — invoke `pl-<env>-producer` with the baseline input (see
    §10); verify:
   - Lambda result: `unique_operations=100`, `delivered_records=110`,
     `expected_pages=2000`;
   - S3 `raw/yyyy/MM/dd/HH/*.gz` appears after Firehose flush and contains the
     original envelope; `staged/live-001/0/ready.json` exists with
     `input_count=110`, `valid_count>=...`, `rejected_count=0` (duplicates are
     valid inputs, not rejects); `checkpoints/live-001/` exists;
   - invalid event test (e.g. unknown tenant in Phase 2, malformed envelope in
     Phase 1 unit test) lands in `quarantine/`.

**Exit criteria:** baseline run is archived in `raw/`, staged and deduplicated
in `staged/`, checkpoints exist, replay-mode Glue job (`pl-<env>-usage-replay`)
reads a fixed `raw/` prefix and writes one bounded `staged/replay-001/0/`
output without duplicate facts.

## 7. Phase 2 — Reference data, lookup API and warehouse

The dev procedures cover pricing, immutable fact and ledger commits, and
bounded replay. The current procedure disables alert publishing in both modes.
The third phase adds outbox production and alert delivery. The dev procedure
uses the namespace default COPY role so callers do not pass a role ARN.
The acceptance rows below describe the target plan, including future alerts.


**Outcome:** Glue enriches each event with the historical contract/rate via an
IAM-protected API, writes priced facts to `staged/`, and atomically commits
them to Redshift Serverless using the same warehouse design as the reference
solution.

### 2.1 DynamoDB reference tables

1. Create `pl-<env>-contracts` (PK `tenant_id`, SK `contract_version`),
   `pl-<env>-rates` (PK `rate_id`), on-demand, default encryption, PITR on,
   no TTL, no GSIs.
2. Write `infra/seed/reference-items.json` (items in §3) and a small seed
   script/Lambda (Phase 4 custom resource) that puts items only if absent.
3. Values are immutable. Any pricing/budget change means a new
   `contract_version`/`rate_id`, never an in-place edit.
4. Producer update: add `PL_CONTRACTS_TABLE` / `PL_RATES_TABLE` and the
   sustained-mode preflight (verified before the first segment publishes);
   count mode publishes without preflight so Glue handles missing refs.

### 2.2 Lookup API (`pl-<env>-api`)

1. REST API Gateway `pl-<env>-api`, Regional, stage `v1`; throttle 20 rps /
   burst 40.
2. `POST /billing-context/batch` → Lambda proxy integration `pl-<env>-context`
   (role `pl-<env>-context-role`, 256 MB, 30 s, reserved concurrency 4),
   `Authorization: AWS_IAM`, API key disabled.
3. Request: `{"keys":[{"tenant_id":"...","contract_version":"..."}]}` (1–100).
   Response 200: for each key return the contract snapshot + resolved rate:
   `rate_id`, `currency`, `rate_per_page`, `budget_amount`,
   `budget_policy_version`, `valid_from`, `valid_to`; missing contract →
   `error: "CONTRACT_NOT_FOUND"`; missing rate → `error: "RATE_NOT_FOUND"`.
   DynamoDB throttling/`UnprocessedKeys` exhaustion or IAM errors return 5xx
   (never a fake "not found").
4. `src/pageledger/context_api/` with unit tests for success, missing keys,
   partial batch failure retries; environment `PL_CONTRACTS_TABLE`,
   `PL_RATES_TABLE`.
5. Lambda resource policy allows API Gateway; integration tested through the
   API with `AWS_IAM`.

### 2.3 Glue enrichment and staging

1. Extend `glue/usage_stream.py`:
   - exact snapshot lookup per batch via SigV4-signed POST to `--CONTEXT_URL`;
   - validate contract validity window at `event_time`, rate existence and
     matching service; missing/invalid → quarantine with reason
     `CONTRACT_NOT_FOUND`, `RATE_NOT_FOUND`, `CONTRACT_NOT_VALID_AT_EVENT_TIME`,
     `RATE_SERVICE_MISMATCH` etc.;
   - compute `billing_period = date_trunc('month', event_time)` (UTC) and
     `estimated_charge` with `Decimal` (failed operations → `0.000000`);
   - compute `source_hash` (raw event) and `result_hash` (enriched fact fields);
   - write staged file + manifest with final counts
     (`input_count`, `valid_count`, `rejected_count`), then call the warehouse
     commit, then let the checkpoint advance.
   - transient API/5xx/429 errors retry with backoff; exhausted retries fail
     the batch (do not quarantine).
   - Keep `FAIL_AFTER_COMMIT_BATCH` switch for recovery tests.
2. Replay mode (`--RUN_MODE replay`): read bounded `--REPLAY_PREFIX` with
   `--REPLAY_FROM`/`--REPLAY_TO` (half-open event-time bounds), one batch,
   `publish_alerts=false`, same validation/enrichment/commit path.

### 2.4 Redshift Serverless warehouse

1. Create namespace `pl-<env>-namespace` (admin credentials via Secrets
   Manager/console) and workgroup `pl-<env>-workgroup` (base RPU minimal
   supported, e.g. 8; default VPC or dedicated VPC, publicly accessible off,
   enhanced VPC routing off). Record workgroup **ID** and ARN.
2. Create `pl-<env>-copy-role` (trust `redshift.amazonaws.com` and
   `redshift-serverless.amazonaws.com`; S3 read `staged/*`) and attach it to
   the namespace as default.
3. Author `infra/sql/schema.sql`: schema `pl`, tables `writer_lock`,
   `usage_fact`, `batch_commits`, `alert_outbox`, views `tenant_usage`,
   `daily_usage`, IAM-mapped users `"IAMR:pl-<env>-glue-role"` and
   `"IAMR:pl-<env>-dispatcher-role"` with minimal grants.
4. Author `infra/sql/commit_batch.sql`: atomic `SECURITY DEFINER` procedure
   implementing §3 rules (lock, idempotent retry/conflict check, COPY,
   dedupe/conflict detection, fact insert, budget crossing → outbox insert,
   ledger insert). Glue gets only `EXECUTE` on the procedure.
5. Author `infra/sql/reports.sql`: monthly totals, daily totals, duplicate/
   ledger reconciliation queries, pending outbox query.
6. Implement `src/pageledger/warehouse/` Redshift Data API client
   (`ExecuteStatement`/`DescribeStatement`/`GetStatementResult`, wait for
   completion, error surfacing); Glue invokes `CALL pl.commit_batch(...)`.
7. Run schema + procedure as namespace admin (Query Editor v2), upload
   `glue/usage_stream.py` to `s3://pl-<env>-data-<acct>/scripts/usage_stream.py`.
8. Update Glue job args with `--CONTEXT_URL`, `--WORKGROUP_NAME`,
   `--DATABASE`, `--COPY_ROLE_ARN`, run live job.

### 2.5 Verification (uses the seed data from §3)

| Test | Input | Expected |
|---|---|---|
| Baseline | `count=100, duplicate_every=10, start=2026-10-18T10:00:00Z, tenant=meridian-legal, contract=v1, run_id=baseline-001` | 100 facts, 2,000 pages, INR 800.00 (`pl.tenant_usage`), 1 outbox row at first threshold crossing, 1 commit ledger row; facts carry rate 0.40 |
| Duplicate retry | repeat identical baseline input | counts unchanged (100/2,000/800), single outbox row |
| Rate change | `run_id=rate-change-001, count=100, duplicate_every=10, start=2026-10-18T13:00:00Z, contract=v2` | cumulative 200 facts, 4,000 pages, INR 1,400.00; old facts retain 0.40, new facts 0.30 |
| Missing reference | `run_id=missing-001, count=1, duplicate_every=0, tenant=unknown-tenant, contract=v1` | quarantine object with `CONTRACT_NOT_FOUND`, batch committed with `rejected_count=1`, tenant totals unchanged |
| Conflict | reuse a committed `run_id` with a different `start_time` | procedure raises conflict; transaction rolls back; totals and ledger unchanged |
| Commit-before-checkpoint | set `--FAIL_AFTER_COMMIT_BATCH any`, invoke `run_id=recovery-001, count=10, duplicate_every=1, start=2026-10-18T11:00:00Z, contract=v1`; job fails after commit; restore `-1`, restart same generation | after recovery: 210 facts, 4,200 pages, INR 1,480.00; failed batch is recognised from ledger and not re-inserted |
| API outage | temporarily set `pl-<env>-context` reserved concurrency 0; send events | batch fails (not quarantined); Firehose archive continues; restore and restart same generation → recovers without duplicates |
| Replay | stop live job; run `pl-<env>-usage-replay` with fixed `raw/` prefix and `replay-001` | same totals, no new facts, `publish_alerts=false` ledger row, outbox count unchanged |

**Exit criteria:** all rows above pass; reconciliation queries from
`reports.sql` report no duplicate fact or ledger keys.

## 8. Phase 3 — Budget-alert pipeline

**Outcome:** crossing a monthly budget produces one logical case, an email
notification, an acknowledgement route, and an escalation email if no ack
arrives in time.

1. **DynamoDB** — create `pl-<env>-cases` (PK `case_id`, on-demand, PITR).
2. **SNS / SQS** — create Standard topic `pl-<env>-budget-alerts` with a
   confirmed email subscription; Standard queue `pl-<env>-alert-queue`
   (4-day retention, 180 s visibility, 20 s long-poll, SSE-SQS) with DLQ
   `pl-<env>-alert-dlq` (14-day retention, max receives 5). Note queue URL for
   `pl-<env>-dispatcher`.
3. **Dispatcher** — Lambda `pl-<env>-dispatcher` (`src/pageledger/dispatcher/`,
   role `pl-<env>-dispatcher-role`, 256 MB, 240 s, reserved concurrency 1):
   query up to 10 pending `pl.alert_outbox` rows via Redshift Data API, send
   one JSON message per case to SQS (message body carries case identity,
   tenant, billing period, total, budget, currency, policy version), then mark
   `sent_at`. A failed DB update after a successful send can redeliver; that
   is safe by design. Trigger with EventBridge schedule rule
   `pl-<env>-dispatch-outbox` (rate 1 minute).
4. **Starter** — Lambda `pl-<env>-starter` (`src/pageledger/starter/`, role
   `pl-<env>-starter-role`, 256 MB, 30 s, SQS trigger batch size 1,
   `ReportBatchItemFailures` enabled, max concurrency 2): start Standard
   workflow execution named with `case_id`; treat existing execution names
   as idempotent when state is `RUNNING`/`SUCCEEDED` and otherwise inspect/
   fail; return failed item IDs so SQS retries/DLQs.
5. **Budget workflow** — Standard state machine `pl-<env>-budget-workflow`
   (role `pl-<env>-workflow-role`, definition
   `infra/stepfunctions/budget-workflow.asl.json`):
   `CaseOpen` (invoke `pl-cases` with `action=open`) → `NotifyOpened`
   (SNS publish) → `WaitForAck` (120 s wait) → `CaseCheck` (invoke
   `pl-cases` with `action=escalate`) → `NotifyIfEscalated` (SNS publish if
   escalated) → `Done`. CASE statuses: `OPEN`, `ACKNOWLEDGED`, `ESCALATED`.
6. **Cases Lambda & ack API** — `src/pageledger/cases/`, Lambda
   `pl-<env>-cases` (role `pl-<env>-cases-role`, 256 MB, 15 s):
   `open` uses conditional `PutItem` (`attribute_not_exists(case_id)`) and
   is idempotent; `escalate` uses conditional `UpdateItem` so a case is
   escalated only if still `OPEN`, and a late ack is accepted separately;
   repeated acks keep the first `acknowledged_at`. Add route
   `POST /cases/{case_id}/ack` on `pl-<env>-api` (AWS_IAM) → `pl-<env>-cases`.
   Document `pl-operator-api-invoke-policy` for client identities.
7. **Ops** — CloudWatch alarms (Lambda errors/throttles, API 5XX, SQS age,
   DLQ depth, Step Functions failed/timed out, Firehose freshness) published
   to `pl-<env>-budget-alerts`; EventBridge rule for Glue FAILED/TIMEOUT
   notifications.
8. **Tests** — unit tests for case state transitions, idempotent open/ack,
   dispatcher query→send→mark order, starter duplicate execution handling,
   workflow definition validation.

**Verification:** baseline outbox row dispatches within ~1 minute; case
created in `pl-<env>-cases`; SNS email received; ack within 120 s → status
`ACKNOWLEDGED`, no escalation; no ack → escalation email and `ESCALATED`;
repeating an ack preserves timestamp; injected dispatcher failure leaves
`sent_at` null for a later retry; DLQ redrive after fixing starter works.

**Exit criteria:** the three alert paths (ack, escalate, duplicate delivery)
verified on dev; `reports.sql` pending-outbox query returns empty after drain.

## 9. Phase 4 — CI/CD with dev / qa / prod

**Outcome:** a push to `main` builds and tests once, then deploys the same
artifact through `dev → qa → prod` with manual approvals and CloudFormation.

1. **CloudFormation templates** (`infra/cloudformation/`) — each takes
   `Env` (`dev|qa|prod`), `Region`, `AccountId` implicit, `GlueWorkers`,
   `RedshiftBaseRpu`, lambda settings, log retention, `DeletionPolicy`:
   - `foundation.yaml`: IAM env roles from §3, S3 data bucket (folder markers,
     bucket policy, lifecycle), DynamoDB tables + reference seed custom
     resource, Kinesis stream, SNS topic, SQS queues + DLQ, CloudWatch log
     groups, alarms.
   - `compute.yaml`: API Gateway REST API + routes + stage `v1`, all five
     Lambda functions, IAM role wiring, EventBridge dispatch rule, Step
     Functions workflows, SQS trigger on starter.
   - `streaming.yaml`: Firehose delivery stream, Glue jobs (script uploaded
     from artifacts), Glue error EventBridge rule.
   - `warehouse.yaml`: Redshift namespace, workgroup, copy role + namespace
     association; schema/procedure migration invoked via a CodeBuild/Lambda
     custom resource using Redshift Data API (idempotent SQL).
   - `cicd.yaml`: `pl-pipeline`, `pl-build`, `pl-pr-build`, artifact bucket,
     `pl-cicd-*` roles, GitHub connection (CodeStar Connections) — shared,
     not per env.
2. **Lambda packaging** — CodeBuild packages each handler into
   `dist/lambda/<name>.zip` (handler path `pageledger.<module>.handler.lambda_handler`
   or a thin `lambda_function.py` shim), Glue script to `dist/glue/`.
   Artifacts uploaded to `pl-cicd-artifacts-<acct>`; CloudFormation
   parameters reference the versioned artifact keys.
3. **Buildspec** (`infra/buildspec.yml`):
   `uv sync --frozen` → `uv run ruff check .` → `uv run pytest` →
   `cfn-lint infra/cloudformation/*.yaml` → package Lambdas/Glue script →
   emit artifacts. `pl-pr-build` runs on pull requests (lint + tests +
   cfn-lint, no deploy).
4. **Pipeline** — `pl-pipeline`: Source (GitHub `main`) → Build (`pl-build`) →
   Deploy `dev` (all `pl-dev-*` stacks in dependency order) → Manual approval
   (optional in dev) → Deploy `qa` → Manual approval → Deploy `prod`.
   CloudFormation deploy actions use `pl-cicd-cloudformation-role`; pipeline
   role `pl-cicd-codepipeline-role`; build role `pl-cicd-codebuild-role`.
   Per-env parameters in `infra/env/{dev,qa,prod}.json`; prod enables
   termination protection/deletion protection and slower approvals.
5. **Smoke tests** — optional CodeBuild `pl-smoke` stage after `dev` deploy
   invoking producer baseline input and asserting `pl.tenant_usage` row via
   Redshift Data API; failures stop promotion.
6. **Rollback** — CloudFormation automatic rollback on failed stack update;
   Lambda aliases/versions for producer workflow pinning; document rollback
   in `docs/runbook.md`.
7. **Tests** — validate templates with `cfn-lint`; unit-test any custom
   resource Lambda; CI gate must fail on lint/test errors.

**Exit criteria:** a commit to `main` produces a green pipeline deploying
dev, and promoting the same artifact to qa/prod requires approval; stack
drift is avoided (console changes back-ported into templates and resources
recreated by CloudFormation).

## 10. Acceptance inputs (copy into Lambda / Step Functions test events)

```json
{"run_id":"baseline-001","count":100,"duplicate_every":10,"start_time":"2026-10-18T10:00:00Z","tenant_id":"meridian-legal","contract_version":"v1"}
```

```json
{"run_id":"rate-change-001","count":100,"duplicate_every":10,"start_time":"2026-10-18T13:00:00Z","tenant_id":"meridian-legal","contract_version":"v2"}
```

```json
{"run_id":"recovery-001","count":10,"duplicate_every":1,"start_time":"2026-10-18T11:00:00Z","tenant_id":"meridian-legal","contract_version":"v1"}
```

```json
{"run_id":"missing-001","count":1,"duplicate_every":0,"start_time":"2026-10-18T10:00:00Z","tenant_id":"unknown-tenant","contract_version":"v1"}
```

```json
{"mode":"sustained","run_id":"usage-20261018-001","duration_seconds":900,"events_per_second":200,"duplicate_every":100,"start_time":"2026-10-18T14:00:00Z"}
```

Sustained workload target: 180,000 distinct operations across the four seeded
customers (45,000 each) plus 1,800 intentional duplicate deliveries; expected
per-customer charges are computed from the generator's deterministic output
and must be identical on every retry.

## 11. Progress tracker

Confirmed dev resource steps 1 (IAM), 2 (S3), and 3 (Kinesis) are complete.
Producer, Glue, billing API, reference seed, and warehouse code are implemented.
Dev integration has reached the Redshift COPY path; full phase acceptance
verification remains in progress. See the [project overview](project-overview.md)
for the implemented flow and its current delivery boundary.

- [x] Phase 0 — scaffold, docs, diagrams
- [ ] Phase 1 — IAM, S3, Kinesis, Firehose, producer, Glue streaming, staged output
- [ ] Phase 2 — DynamoDB reference data, lookup API, Redshift warehouse, commit procedure, replay
- [ ] Phase 3 — outbox dispatcher, SQS starter, budget workflow, cases + ack API, alarms
- [ ] Phase 4 — CloudFormation stacks, CodeBuild tests, CodePipeline, dev/qa/prod

## 12. Key decisions

| Decision | Rationale |
|---|---|
| Firehose independently archives the stream to S3 | Raw events survive Glue/warehouse failures within stream retention and enable replay |
| Glue Streaming with 30 s micro-batches | Managed Spark with Kinesis checkpointing; same script supports bounded S3 replay |
| Redshift Serverless + single atomic stored procedure | One transaction for facts, ledger and alert intent; Data API avoids VPC/JDBC setup |
| Immutable contracts/rates in DynamoDB | Historical pricing stays reproducible when rates change mid-month |
| Deterministic `event_id` and `case_id` | Retries across Lambda/Step Functions/SQS are safe without extra coordination |
| Per-env `pl-<env>-*` resource names | Clear isolation across dev/qa/prod in one account and region |
| Console first, CloudFormation in Phase 4 | Fastest path to validate the pipeline; templates codify the proven setup |
| Local Glue 5.0 Docker image for development | Same Glue libs/Spark/Python as AWS Glue 5.0; runs against real Kinesis/S3 without Glue DPU charges; `.venv` stays lightweight for app/tests |
