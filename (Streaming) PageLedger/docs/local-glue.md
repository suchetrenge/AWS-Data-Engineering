# Running the Glue Job Locally (Kinesis → S3)

> **Note:** AWS Glue jobs can be developed and tested **locally while connected
> to real Kinesis Data Streams** (and the real S3 bucket / lookup API /
> warehouse). Running the official Glue 5.0 libraries in a local container
> avoids AWS Glue DPU charges — Kinesis, S3, DynamoDB, API Gateway and
> Redshift usage still bill normally.

Instead of creating and running the AWS Glue job `pl-<env>-usage-stream`
during development, run the same `glue/usage_stream.py` inside the official
AWS Glue 5.0 container:

```text
Kinesis Data Stream (real AWS)   +   S3 bucket (real AWS)
        └──────────► local Glue 5.0 container (Spark 3.5.4, Python 3.11)
                        └─► staged/ + quarantine/ + checkpoints/ → S3
                        └─► (Phase 2) lookup API → pl.commit_batch() → Redshift
```

The application job is available at `glue/usage_stream.py`. Follow the
[local application guide](plan-based-implementation/05-run-local-glue-job.md)
for the Docker command and the [enrichment and replay guide](plan-based-implementation/11-dev-enrichment-replay.md)
for warehouse runs.

## Why a container (and what `.venv` is for)

- The local runtime is the **official AWS Glue 5.0 image**
  `public.ecr.aws/glue/aws-glue-libs:5.0.10` (Glue 5.0 line; multi-arch).
  Glue 5.0 ships one image for both batch and streaming jobs with the
  `awsglue` Python library, Spark 3.5.4, Python 3.11 and connectors (Kinesis,
  DynamoDB, etc.) pre-loaded. It matches the planned AWS Glue 5.0 runtime.
- The uv environment `.venv` (Python 3.12) stays for application code,
  `pytest`, `ruff` and small host-side helpers. Do **not** install PySpark or
  Glue libs into `.venv`; Spark/Glue code runs in the container (Python 3.11).
- `source .venv/bin/activate` on the host is still useful for running tests
  and host-side commands (`uv run pytest`, `uv run ruff check .`).

`awsglue`/Glue JARs are distributed in the AWS Glue environments, not on
PyPI, so the container is the supported way to reproduce Glue locally.

## What is in the repo

| File | Purpose |
|---|---|
| `local/glue/docker-compose.yml` | Local Glue 5.0 service: mounts `~/.aws` (credentials), `glue/`, `src/`, `docs/`; exposes the Spark application UI range `127.0.0.1:4040–4056` and history UI port `127.0.0.1:18080` |
| `local/glue/.env.example` | Template for `local/glue/.env` (git-ignored): AWS profile/region plus `pl-dev-*` resource names and a `local-*` generation |
| `glue/` | Mounted at `/home/hadoop/workspace/glue` in the container; contains `usage_stream.py` |

## Prerequisites

1. **Docker + Compose** on the host (already available here). Ensure the
   Docker daemon is running.
2. **Disk and memory:** the image pulls ~5 GB compressed and needs at least
   10 GB free disk (more with layers/containers); give Docker ≥8 GB RAM for a
   local Spark driver. First pull takes a while on a slow link.
3. **AWS profile on the host** in `~/.aws` (SSO or named profile, e.g. via
   `aws configure sso`). Use least-privilege permissions mirroring
   `pl-<env>-glue-role` from `docs/plan.md` §2, not an administrator profile:
   - Kinesis read on `pl-<env>-usage-stream`: `DescribeStream*`, `ListShards`,
     `GetShardIterator`, `GetRecords`
   - S3 data bucket: read `raw/*`, `scripts/*`; read/write `staged/*`,
     `quarantine/*`, `checkpoints/*`, `spark-logs/*`; `ListBucket` +
     `GetBucketLocation`
   - Phase 2: `execute-api:Invoke` on `POST /v1/billing-context/batch`
     (stage `v1`, AWS_IAM) and `redshift-data` `ExecuteStatement` /
     `DescribeStatement` / `CancelStatement` + `redshift-serverless:GetCredentials`
     on `pl-<env>-workgroup`
   - AWS Glue job creation is **not** needed for local runs.
4. **AWS resources already exist** (per `docs/runbook.md`):
   - Phase 1 local runs: S3 data bucket `pl-<env>-data-<account-id>` and
     Kinesis stream `pl-<env>-usage-stream` (plus the producer running).
   - Phase 2+ local runs: DynamoDB reference data, lookup API, Redshift
     workgroup/namespace, schema and `pl.commit_batch` procedure.
5. Init/SSO token valid on the host: run `aws sso login --profile <name>` if
   needed. The container mounts `~/.aws` read-write so token cache refresh
   works.

## Setup

```bash
# from the repository root
cp local/glue/.env.example local/glue/.env
# edit local/glue/.env: AWS_PROFILE, AWS_REGION, PL_DATA_BUCKET (real account id), ...

# host-side tooling env (tests/lint only)
source .venv/bin/activate

# pull the official image once (~5 GB compressed)
docker compose --env-file local/glue/.env -f local/glue/docker-compose.yml build --pull

# start the idle local Glue container
docker compose --env-file local/glue/.env -f local/glue/docker-compose.yml up -d
```

Verify the runtime and mounted credentials:

```bash
COMPOSE="docker compose -f local/glue/docker-compose.yml"

$COMPOSE exec glue-local bash -lc \
  'python3.11 -c "import awsglue, pyspark; print(\"pyspark\", pyspark.__version__)"; \
   ls "$SPARK_HOME/jars" | grep -iE "kinesis|aws-java-sdk" | head'

$COMPOSE exec glue-local bash -lc \
  'python3.11 -c "import boto3; print(boto3.client(\"sts\").get_caller_identity()[\"Arn\"])"'

$COMPOSE exec glue-local bash -lc \
  'aws kinesis describe-stream-summary --stream-name "$PL_STREAM_NAME" \
     --query "StreamDescriptionSummary.[StreamStatus,RetentionPeriodHours,OpenShardCount]" \
     --output table'
```

`local/glue/.env` is git-ignored. Never put access keys in it or in
`docker-compose.yml`.

## Run streaming and replay

Use the [Docker setup guide](plan-based-implementation/03-local-glue-docker.md)
and the [connectivity probe](plan-based-implementation/04-kinesis-connectivity.md)
to verify the mounted profile and Spark SQL Kinesis connector. The
[application guide](plan-based-implementation/05-run-local-glue-job.md)
contains the full `spark-submit` command for local staging. Use the
[enrichment and replay guide](plan-based-implementation/11-dev-enrichment-replay.md)
for priced batches, Data API commits, and bounded replay.

Restart unchanged logic with the same generation and switch to a new
`local-*` generation for changes to the source or job configuration.
Keep existing completed batches and checkpoints for recovery.

### Interactive development

```bash
COMPOSE="docker compose -f local/glue/docker-compose.yml"

# PySpark REPL with Glue libs (awsglue importable)
$COMPOSE exec glue-local pyspark

# Shell inside the running container
$COMPOSE exec glue-local bash

# One-off shell (without the idle container)
$COMPOSE run --rm glue-local bash
```

The project tree is mounted read-only under `/home/hadoop/workspace`
(`glue/`, `src/`, `docs/`); edit on the host and restart the job to pick up
changes.

## Stop and clean up

```bash
COMPOSE="docker compose -f local/glue/docker-compose.yml"
$COMPOSE down                      # stop/remove the idle container
$COMPOSE down -v                   # also remove project networks if any
docker image rm public.ecr.aws/glue/aws-glue-libs:5.0.10   # reclaim ~14 GB when done
```

For AWS-side resources (Kinesis, S3, Redshift, etc.) follow the pause/cleanup
guidance in `docs/runbook.md` §5 — the local container does not remove them
and their charges continue.

## Cost notes

- **No AWS Glue DPU charges** while running locally; the container uses your
  machine's CPU/RAM/disk.
- **Still billed by AWS:** Kinesis shard-hours and requests, S3 storage and
  requests, DynamoDB RCUs, API Gateway calls, Redshift Serverless RPU-hours
  while the workgroup is active, CloudWatch logs/metrics. Keep test runs
  small and pause/delete resources when not needed.

## Limitations vs running on AWS Glue

- Local mode is `local[*]` in one container: no distributed workers, no DPU
  autoscaling, no Glue job timeout/concurrency/retry policy, no Glue
  bookmarks (Spark checkpoints are used instead). Performance observed
  locally is not representative of `2 × G.1X` workers.
- The AWS Glue Docker image does not support some Glue-specific features
  (for example Glue Data Quality, `FindMatches`, some Lake Formation
  credential vending). The job is written to avoid those.
- Local runs still call real AWS APIs (Kinesis `GetRecords`, S3, lookup API,
  Redshift Data API). IAM permissions, throttles and network latency match
  your host network/profile, not the Glue service role/network.
- Validate in a short AWS Glue run on `dev` before promoting to `qa`/`prod`
  (Phase 4 pipeline does this automatically).

## Troubleshooting

| Symptom | Check |
|---|---|
| `NoCredentialsError` / `ExpiredToken` | `~/.aws` mounted? `AWS_PROFILE` in `local/glue/.env` matches the host profile? Re-run `aws sso login --profile <name>` on the host |
| `AccessDenied` on Kinesis/S3/API/Redshift | Profile policy mirrors `pl-<env>-glue-role`? Stream/bucket/workgroup names and Region match `local/glue/.env`? |
| `ResourceNotFoundException` (Kinesis) | Stream `pl-<env>-usage-stream` exists in `AWS_REGION`? ARN account/Region correct? |
| Pull is slow or fails | Image is ~5 GB compressed; check disk space, network/proxy, and ECR Public reachability (`docker pull public.ecr.aws/glue/aws-glue-libs:5.0.10`) |
| Container exits immediately | `docker compose -f local/glue/docker-compose.yml logs glue-local` |
| `spark-submit: command not found` | Use the quoted command form shown above (single shell string passed to `bash -lc`), or run through `exec glue-local` |
| `Generation ... changed` / checkpoint error | Reused a generation with different args; restore original args or use a new `local-*` generation |
| Port 4040 already in use | Another Spark app is running; stop it or ignore the Spark UI |
| Job reads nothing from Kinesis | Producer running? Check stream metrics `IncomingRecords` and logger output; check shard iterator/Region |
| Slow local runs | Lower producer rate; local single-node Spark limits throughput. Validate scaling on AWS Glue |
