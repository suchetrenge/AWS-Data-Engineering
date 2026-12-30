# PageLedger

Streaming usage metering and budget alerting on AWS for a document-processing
API. PageLedger turns completed processing events into deduplicated customer
usage totals, estimated charges, and asynchronous budget alerts.

![PageLedger architecture](assets/PageLedger-animated.gif)

### High-Level Architecture

![PageLedger high-level architecture](docs/architecture-high-level.png)

## How it works

1. **Generate & ingest** — a deterministic Lambda producer (`pl-<env>-producer`,
   optionally driven by Step Functions for sustained runs) sends usage events
   to Kinesis (`pl-<env>-usage-stream`). Firehose (`pl-<env>-raw-archive`)
   independently archives every record to S3 (`raw/`).
2. **Enrich & commit** — Glue Spark Streaming (`pl-<env>-usage-stream`) reads
   Kinesis, resolves historical contract/rate snapshots through the
   `AWS_IAM`-protected lookup API (`pl-<env>-api` → `pl-<env>-context` →
   DynamoDB), prices events with `Decimal`, stages enriched batches to S3,
   and commits them atomically to Redshift Serverless (`pl.commit_batch`).
   Invalid events go to `quarantine/`.
3. **Alert** — when a monthly budget is crossed, the commit writes one outbox
   row. A scheduled dispatcher sends it to SQS; a starter Lambda runs the
   budget workflow, which opens a DynamoDB case, emails via SNS, and
   escalates if it is not acknowledged within 120 s.
4. **Ship** — CodePipeline builds and tests once (CodeBuild), then deploys
   CloudFormation stacks to `dev`, `qa`, and `prod` with manual approvals.

The warehouse design follows the reference pattern: immutable facts keyed by
`(tenant_id, event_id, processing_version)`, a batch ledger, atomic stored
procedure, and generation-scoped checkpoints for replay/recovery.

## Repository layout

```text
src/pageledger/     Settings, event validation, producer, pricing, billing API, warehouse client
tests/              pytest suite (mocked AWS, no credentials needed)
glue/               Streaming/replay entry point for staging and warehouse commits
local/glue/         Local AWS Glue 5.0 Docker environment (runs the job against real Kinesis/S3)
infra/              IAM policies, SQL, seed data, Step Functions ASL, CloudFormation (Phase 1-4)
docs/               plan.md, runbook.md, local-glue.md, architecture-high-level.png, architecture.png, data-model.png
inputs/             reference material only, git-ignored — do not modify
```

## Quickstart

Requires [uv](https://docs.astral.sh/uv/) and Python 3.11+ locally
(Lambda runtime target is Python 3.12).

```bash
uv sync --frozen        # create .venv from uv.lock
uv run pytest           # unit tests
uv run ruff check .     # lint
```

Copy `.env.example` to `.env` if you need local overrides; never commit `.env`
or AWS credentials.

## Local Glue development

The Glue streaming job can run locally against the real Kinesis stream and S3
bucket using the official AWS Glue 5.0 Docker image in `local/glue/` — no AWS
Glue job/DPU is created while developing. The [step-by-step setup and probe
guide](docs/plan-based-implementation/README.md) includes steps through priced warehouse commits and replay. It also includes
a temporary Kinesis connectivity probe and the local application launch command. See also [docs/local-glue.md](docs/local-glue.md).

## Documentation

- [docs/project-overview.md](docs/project-overview.md) — purpose, architecture,
  event identity, pricing, warehouse flow, recovery, and implementation status.
- [docs/plan.md](docs/plan.md) — phased implementation plan, resource/role
  names, data contracts, acceptance checks, progress tracker.
- [docs/runbook.md](docs/runbook.md) — AWS Console setup, operating and
  recovery manual.
- [docs/local-glue.md](docs/local-glue.md) — run the Glue streaming job locally
  against Kinesis/S3 with the official Glue 5.0 Docker image (no Glue DPU cost).
- [docs/architecture-high-level.png](docs/architecture-high-level.png) —
  high-level architecture with AWS service icons and numbered flow lanes.
- [docs/architecture.png](docs/architecture.png) — detailed architecture with
  resource and IAM role names.
- [docs/data-model.png](docs/data-model.png) — keys, tables, S3 layout, and
  warehouse procedure.
- [AGENTS.md](AGENTS.md) — conventions for coding agents working in this repo.

## Status

| Phase | Scope | Status |
|---|---|---|
| 0 | Project scaffold, docs, diagrams | Done |
| 1 | IAM, S3, Kinesis, Firehose, producer, Glue streaming, staged output | Done |
| 2 | DynamoDB reference data, lookup API, Redshift warehouse, replay | Done |
| 3 | Budget alerts: outbox, SQS, Step Functions, SNS, cases + ack API | Planned |
| 4 | CI/CD: CloudFormation, CodeBuild tests, CodePipeline dev/qa/prod | Planned |
