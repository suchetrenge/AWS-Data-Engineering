# Local execution — Application Glue job

Previous: [Kinesis connectivity test](04-kinesis-connectivity.md) · [Guide index](README.md)

## Prerequisites

The application entry point is [glue/usage_stream.py](../../glue/usage_stream.py).
The Docker mount makes it available at
`/home/hadoop/workspace/glue/usage_stream.py`. Complete the
[Kinesis and Firehose setup](06-dev-kinesis-firehose.md) and
[producer setup](07-dev-producer.md). This run validates and stages events.
Use [the enrichment guide](11-dev-enrichment-replay.md) for pricing and warehouse
commits.

## 1. Prepare the terminal and runtime

Define the `dc` helper below, then follow **Rebuild the local SDK** before
submitting the job. Existing AWS profiles and S3 checkpoints remain in their
mounted locations.

From the repository root, define the helper in each new terminal:

```bash
dc() {
  docker compose \
    --env-file local/glue/.env \
    -f local/glue/docker-compose.yml \
    "$@"
}

dc up -d
```

Stop any running probe first. Using `exec` shares the existing runtime and
avoids a second container competing for port 4040. Check the script exists:

```bash
dc exec glue-local bash -lc \
  'test -f /home/hadoop/workspace/glue/usage_stream.py'
```

If the file is missing, confirm Compose uses the current checkout and recreate the container.

## Rebuild the local SDK

The image pins Boto3 and Botocore to versions that support the S3 conditional
`IfNoneMatch` write used by the generation guard and batch manifests. After
updating the Dockerfile, rebuild and recreate the container:

```bash
dc build
dc up -d --force-recreate
dc exec glue-local python3.11 -c 'import boto3, botocore; print(boto3.__version__, botocore.__version__); assert "IfNoneMatch" in boto3.client("s3", region_name="ap-south-1").meta.service_model.operation_model("PutObject").input_shape.members'
```

The command verifies the installed service model without writing to S3. The
first build needs network access to download the pinned packages. The Glue
container is recreated, so temporary probe files must be recreated if needed.

## 2. Submit the implemented Phase-1 job

```bash
dc exec glue-local bash -lc '
  set -e
  export PYTHONPATH="/home/hadoop/workspace/src${PYTHONPATH:+:$PYTHONPATH}"

  ACCOUNT_ID_FOR_JOB=$(aws sts get-caller-identity \
    --query Account --output text)

  spark-submit \
    --master "local[2]" \
    --conf spark.speculation=false \
    --jars /usr/share/aws/kinesis/spark-sql-kinesis/lib/spark-streaming-sql-kinesis-connector_2.12-1.1.0.jar \
    /home/hadoop/workspace/glue/usage_stream.py \
    --JOB_NAME pl-dev-usage-stream-local \
    --REGION "$AWS_REGION" \
    --BUCKET "$PL_DATA_BUCKET" \
    --STREAM_ARN "arn:aws:kinesis:$AWS_REGION:$ACCOUNT_ID_FOR_JOB:stream/$PL_STREAM_NAME" \
    --GENERATION "$GLUE_GENERATION" \
    --PROCESSING_VERSION "$GLUE_PROCESSING_VERSION" \
    --SOURCE spark \
    --RUN_MODE live \
    --FAIL_AFTER_COMMIT_BATCH -1
'
```

The account ID is resolved at runtime rather than embedded in this guide.
`PYTHONPATH` prepends `/home/hadoop/workspace/src`, which Compose mounts from
the repository's `src/` directory, while preserving any existing entries from
the Glue image. It makes `pageledger` imports available. The application
must keep executor-side package distribution compatible with local execution
and eventual AWS deployment.

| Argument | Purpose |
|---|---|
| `--master local[2]` | Run Spark on two local threads |
| `spark.speculation=false` | Disable speculative duplicate task execution |
| `JOB_NAME` | Local label; does not create an AWS Glue job |
| `REGION` | AWS endpoint Region |
| `BUCKET` | Real dev data bucket |
| `STREAM_ARN` | Real dev Kinesis source |
| `GENERATION` | Namespace for output/checkpoints |
| `PROCESSING_VERSION` | Processing logic version |
| `SOURCE spark` | Use the Spark SQL connector included in the Docker image |
| `RUN_MODE live` | Stream from Kinesis |
| `FAIL_AFTER_COMMIT_BATCH -1` | Disable the planned recovery-test failure hook |

The image connector uses `aws-kinesis` with its own checkpoint format.
Use a fresh `local-*` generation for this application, separate from the
standalone probe. Open the port shown in the Spark startup log on localhost
while the job is running.

## 3. Check application outputs

For `GLUE_GENERATION=local-001`, Phase 1 should produce:

| S3 location | Expected contents |
|---|---|
| `staged/local-001/<batch_id>/` | Validated/deduplicated files |
| `staged/local-001/<batch_id>/ready.json` | Complete manifest and counts |
| `quarantine/local-001/<batch_id>/` | Rejected records/reasons when present |
| `checkpoints/local-001/` | Durable streaming state |
| `spark-logs/` | Event logs only when configured by the job |

From another terminal with `dc` defined:

```bash
dc exec glue-local bash -lc \
  'aws s3 ls "s3://$PL_DATA_BUCKET/staged/$GLUE_GENERATION/" --recursive'

dc exec glue-local bash -lc \
  'aws s3 ls "s3://$PL_DATA_BUCKET/checkpoints/$GLUE_GENERATION/" --recursive'
```

Input can span micro-batches. Reconcile relevant manifests rather than assuming
all test events arrive in batch zero. Full application acceptance checks are
in the [main plan](../plan.md).

Local Glue does not write the Firehose `raw/` archive; verify archival separately
once Firehose is configured. Warehouse ledger rows arrive in Phase 2.

## 4. Resume or start a separate run

- Resume unchanged configuration with the same generation/processing version
  after stopping the query.
- Allocate a new local generation, such as `local-002`, for changed guarded
  settings. Follow the main plan's code/processing version rules when logic
  changes.
- Run one writer per checkpoint. Local and AWS-hosted jobs must use distinct
  checkpoint locations.
- Keep completed batches, manifests and checkpoints for recovery.

### Checkpoints after a stream is recreated

`GLUE_GENERATION` in `local/glue/.env` is passed as `--GENERATION` to the job.
For example, `local-001` selects these S3 locations:

```text
checkpoints/local-001/pageledger-config.json
checkpoints/local-001/spark/
staged/local-001/<batch_id>/
quarantine/local-001/<batch_id>/
```

The Spark checkpoint includes Kinesis shard positions. If the stream is deleted
and recreated with the same name, its old checkpoint can reference sequence
numbers that do not belong to the new stream. Kinesis then rejects the saved
position and the query stops.

Set a previously unused generation, such as `GLUE_GENERATION=local-002`, in
`local/glue/.env`. Recreate the container and run the job again using section 2.
The new generation uses a fresh checkpoint and separate staging and quarantine
paths. With `TRIM_HORIZON`, it starts at the oldest records still retained in
the recreated stream. Preserve the old checkpoint and outputs for investigation.
Records that are no longer in Kinesis may be available in the Firehose `raw/`
archive for a separate replay run. Compare Phase 1 outputs across generations
before treating them as unique facts.

After editing the generation in `local/glue/.env`, apply the environment change
before running the next query:

```bash
dc up -d --force-recreate
```

Recreating the container removes the temporary probe script. Mounted code and
S3 checkpoints remain.

## 5. Stop processing

Press **Ctrl+C** in the Spark terminal and stop the idle container:

```bash
dc down
```

S3 state remains and provisioned AWS resources keep running. Follow the
[operating runbook](../runbook.md) for AWS pause and cleanup procedures.
