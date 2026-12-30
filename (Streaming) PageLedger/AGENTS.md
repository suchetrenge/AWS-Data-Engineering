# AGENTS.md

Instructions for coding agents working in this repository. `CLAUDE.md` imports
this file; keep this file as the single source of agent guidance.

## Project

**PageLedger** is an AWS data engineering project: streaming usage metering
and asynchronous budget alerting for a document-processing API. It ingests
deterministically generated usage events, archives them independently, enriches
and prices them through an IAM-protected lookup API, commits immutable facts
to a Redshift Serverless warehouse, and delivers budget alerts through
SQS → Step Functions → SNS with DynamoDB case state. CI/CD deploys
`dev`, `qa`, and `prod` with CodePipeline, CodeBuild, and CloudFormation.

## Read first

1. [docs/plan.md](docs/plan.md) — phased plan, resource and IAM role names,
   data contracts, acceptance checks, progress tracker. This is the source of
   truth for what to build next.
2. [docs/runbook.md](docs/runbook.md) — AWS Console setup, operating,
   recovery, and troubleshooting manual.
3. [docs/architecture-high-level.png](docs/architecture-high-level.png) —
   high-level flow with AWS service icons; [docs/architecture.png](docs/architecture.png)
   and [docs/data-model.png](docs/data-model.png) — detailed design, IAM roles,
   keys and storage layout.
4. [docs/local-glue.md](docs/local-glue.md) — local AWS Glue 5.0 Docker
   environment for running the Glue job against real Kinesis/S3 without AWS
   Glue DPU charges.

## Documentation rules

- All reading material, manuals, plans, design notes, ADRs, troubleshooting
  notes, and diagrams belong in `docs/`. Do not scatter them at the root.
- `README.md` stays short: overview, quickstart, links.
- When you add or rename an AWS resource, role, table, folder, environment
  variable, or workflow, update `docs/plan.md`, `docs/runbook.md`, the
  diagrams if the architecture changed, and the resource prefixes in
  `src/pageledger/config.py`.
- Write every document as production project documentation; never frame the
  repository or docs as instructional or sample material.
- Keep `docs/plan.md` §11 progress tracker current when a phase completes.

## Repository layout

| Path | Purpose |
|---|---|
| `src/pageledger/` | Python package: `config.py` (exists), later `events.py`, `pricing.py`, `producer/`, `context_api/`, `warehouse/`, `dispatcher/`, `starter/`, `cases/` |
| `tests/` | pytest unit tests; mock AWS with moto or stubs, no real credentials |
| `glue/usage_stream.py` | PySpark streaming/replay job (Phase 1+) |
| `local/glue/` | Local Glue 5.0 Docker env: `docker-compose.yml` + `.env.example`; host `~/.aws` provides credentials; mounts `glue/`, `src/`, `docs/` read-only |
| `infra/` | `iam/`, `seed/`, `sql/`, `stepfunctions/`, `cloudformation/`, `env/`, `buildspec.yml` (per phase) |
| `docs/` | plan, runbook, high-level + detailed architecture diagrams, data model |
| `inputs/` | Reference-only material, ignored by git — **do not modify, edit, or commit it** |

## `inputs/` rule

`inputs/` is excluded by `.gitignore` and holds reference material only. Never
edit files there. Implementation in this repository must be original,
self-contained, and follow this repository's naming (`pl-<env>-*`) and design;
do not copy reference code, comments, seed IDs, or docs verbatim.

## Commands

```bash
uv sync --frozen            # install from uv.lock
uv run pytest               # run tests
uv run ruff check .         # lint
uv run ruff format --check .  # formatting check (when used)
uv add <pkg> / uv add --dev <pkg>   # change dependencies, then commit uv.lock
```

Phase 4 CI runs `uv sync --frozen`, `ruff check`, `pytest`, and `cfn-lint`.

## Engineering conventions

- **Python:** 3.11+ locally, Lambda runtime 3.12, `src/` layout, type hints,
  small pure functions for validation/pricing/transform logic so they can be
  unit-tested without Spark or AWS. Third-party runtime dependency is boto3
  (provided by Lambda runtime; pinned for Glue via
  `--additional-python-modules`).
- **Money & time:** use `Decimal` for rates/amounts, 6 decimal places, round
  half up; timezone-aware UTC datetimes everywhere; `billing_period` is the
  UTC month date of `event_time`.
- **Naming:** resources `pl-<env>-<name>` per `docs/plan.md` §2 where `<env>`
  is `dev`, `qa`, or `prod`; IAM roles `pl-<env>-<role>-role`; CI/CD roles
  `pl-cicd-*`. Never hardcode account IDs, bucket names, API IDs, or ARNs.
- **Event identity:** `event_id = sha256("{tenant_id}:{run_id}:{index}")`;
  fact key `(tenant_id, event_id, processing_version)`. Retries must produce
  identical payloads and IDs.
- **Immutability:** contracts and rates are immutable; changes are new
  versions. Never update seed/reference items in place or rewrite committed
  facts.
- **Idempotency:** S3 manifests use conditional `IfNoneMatch`; warehouse
  writes go only through `pl.commit_batch` (never direct fact INSERT/UPDATE
  from Glue); batch retries are validated against manifests/counts/hashes;
  DynamoDB cases use conditional writes; late/duplicate acks preserve the
  first timestamp. SQS handlers implement partial batch failure responses.
- **Alerts:** replay (`publish_alerts=false`) never creates outbox rows.
  Alerts are asynchronous, not a hard spending cap.
- **Security:** least-privilege inline IAM policies per function/job; no
  wildcard admin roles; TLS-only S3 bucket policy; SSE on all stores;
  `AWS_IAM` on every API method; no secrets in code, logs, or env example.
- **AWS shape:** Lambda Python 3.12 x86_64; Glue 5.0 Spark Streaming G.1X × 2;
  provisioned Kinesis 1 shard / 72 h; REST API stage `v1`; Redshift Serverless
  Data API (no JDBC/VPC); on-demand DynamoDB.
- **Local Glue runs:** The Glue job is developed and tested locally with the
  official AWS Glue 5.0 image (`local/glue/docker-compose.yml`, image
  `public.ecr.aws/glue/aws-glue-libs:5.0.10`, container Python 3.11) connected
  to the real Kinesis stream and S3 bucket. Do not install PySpark/Glue libs
  into `.venv`. Local runs must use a `local-*` generation and host AWS
  profile permissions mirroring `pl-<env>-glue-role`. Keep `docs/local-glue.md`
  in sync with job arguments; `local/glue/.env` is git-ignored and must never
  contain access keys.
- **Tests:** mirror module names under `tests/`; cover happy paths,
  duplicates/retries, validation/quarantine reasons, pricing precision,
  workflow/case transitions, and config/name consistency. Tests must pass
  offline.
- **Git:** work on `feature/*` branches, conventional commit messages, never
  commit `.env`, credentials, `inputs/`, build artifacts, or `.venv/`.
