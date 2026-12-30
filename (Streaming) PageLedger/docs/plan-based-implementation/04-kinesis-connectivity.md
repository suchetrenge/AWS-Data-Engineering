# Local verification — Glue to Kinesis connectivity

Previous: [Docker setup](03-local-glue-docker.md) · Next: [Application job](05-run-local-glue-job.md)

## Prerequisites and boundary

Complete Docker setup and start the runtime with `dc up -d`. In each new host
terminal, return to the repository root and define `dc` from document 03.
The next resource step in the main plan must already have created:

| Stream setting | Dev value |
|---|---|
| Name | `pl-dev-usage-stream` |
| Region | `ap-south-1` |
| Capacity | Provisioned, 1 shard |
| Retention | 72 hours |
| Encryption | AWS managed Kinesis key, `alias/aws/kinesis` |
| Status | Active |

This document does not create the stream. Local Glue reads Kinesis directly.
Firehose is a separate consumer and must be configured for raw archival;
starting the probe alone does not archive records under `raw/`.

The probe displays envelopes and stores an S3 checkpoint. It does not implement
validation, deduplication, pricing, manifests or warehouse commits. It runs independently of `glue/usage_stream.py`.

## 1. Verify stream metadata

```bash
dc exec glue-local bash -lc \
  'aws kinesis describe-stream-summary \
    --stream-name "$PL_STREAM_NAME" \
    --region "$AWS_REGION" \
    --query "StreamDescriptionSummary.[StreamStatus,RetentionPeriodHours,OpenShardCount]" \
    --output table'
```

Expected values: `ACTIVE`, `72`, `1`. An IAM error means the profile's backing
identity needs the stream read permissions in document 01.

## 2. Create the temporary Spark probe

Run this block from the host terminal. The script is created in the running
container's `/tmp`; repeat this step after recreating the container. This
replaces any older probe with the same filename; run the complete block.

```bash
dc exec -T glue-local bash -lc \
  'cat > /tmp/pl_kinesis_probe.py' <<'PY'
"""Display Kinesis envelopes in local Spark; not the application streaming job."""

import os

from pyspark.sql import SparkSession

region = os.environ["AWS_REGION"]
stream = os.environ["PL_STREAM_NAME"]
bucket = os.environ["PL_DATA_BUCKET"]

spark = SparkSession.builder.appName("PageLedgerKinesisProbe").getOrCreate()
spark.sparkContext.setLogLevel("WARN")

records = (
    spark.readStream.format("aws-kinesis")
    .option("kinesis.region", region)
    .option("kinesis.streamName", stream)
    .option("kinesis.endpointUrl", f"https://kinesis.{region}.amazonaws.com")
    .option("kinesis.consumerType", "GetRecords")
    .option("kinesis.startingPosition", "TRIM_HORIZON")
    .load()
)

query = (
    records.selectExpr("CAST(data AS STRING) AS envelope")
    .writeStream.format("console")
    .outputMode("append")
    .option("truncate", "false")
    .option(
        "checkpointLocation",
        f"s3://{bucket}/checkpoints/local-aws-kinesis-probe-001/",
    )
    .trigger(processingTime="30 seconds")
    .start()
)
query.awaitTermination()
PY
```

The older Glue `kinesis` probe is not compatible with this local classpath.
This probe uses the image's AWS Spark SQL connector (`aws-kinesis`). It is
separate from the managed Glue `kinesis` source; their APIs and checkpoint
semantics differ. The probe checks local connectivity, not the application job.

## 3. Start the probe

```bash
dc exec glue-local bash -lc \
  'spark-submit \
    --master "local[2]" \
    --conf spark.speculation=false \
    --conf spark.ui.enabled=true \
    --conf spark.ui.port=4040 \
    --jars /usr/share/aws/kinesis/spark-sql-kinesis/lib/spark-streaming-sql-kinesis-connector_2.12-1.1.0.jar \
    /tmp/pl_kinesis_probe.py'
```

Keep this terminal open. The probe uses 30-second micro-batches and prints the
raw envelope as a string. Startup may take longer than one interval. The Spark
UI normally runs at <http://localhost:4040>; use the port from Spark startup
logs if it selects 4041–4056. See [Docker setup](03-local-glue-docker.md) for
UI troubleshooting.

A fresh `local-aws-kinesis-probe-001` checkpoint starts from the oldest retained
records. An existing checkpoint controls resume position. Run one query per
checkpoint, and do not reuse this checkpoint with another source or application.

## 4. Send one deterministic synthetic event

Open a second host terminal. Use a dev writer profile with
`kinesis:PutRecords` on `pl-dev-usage-stream`; local Glue needs only read
permission on the stream.

Create a non-secret request file:

```bash
python3 - <<'PY'
import base64
import hashlib
import json
from pathlib import Path

tenant_id = "meridian-legal"
run_id = "local-connectivity-001"
event = {
    "event_id": hashlib.sha256(
        f"{tenant_id}:{run_id}:0".encode()
    ).hexdigest(),
    "tenant_id": tenant_id,
    "request_id": f"REQ-{run_id}-000000000",
    "event_time": "2026-10-18T10:00:00Z",
    "service": "document_extraction",
    "pages_processed": 20,
    "outcome": "SUCCESS",
    "contract_version": "v1",
}
envelope = json.dumps({"payload": json.dumps(event)}) + "\n"
records = [{
    "Data": base64.b64encode(envelope.encode()).decode(),
    "PartitionKey": tenant_id,
}]
Path("/tmp/pl-kinesis-probe-records.json").write_text(
    json.dumps(records)
)
PY
```

The `Data` field is base64-encoded for the AWS CLI request. The decoded record
is a newline-terminated JSON envelope. The fixed `event_time` is synthetic;
Kinesis retention starts from ingestion rather than this event field.

Replace `YOUR_DEV_WRITER_PROFILE` (pl-dev-local) and submit:

```bash
aws kinesis put-records \
  --profile pl-dev-local \
  --region ap-south-1 \
  --stream-name pl-dev-usage-stream \
  --records file:///tmp/pl-kinesis-probe-records.json
```

Verify `FailedRecordCount` is `0`. A zero process exit status alone does not
prove record success; `PutRecords` can report per-record failures. Repeating
the request reuses the event identity but creates more transport records.
This diagnostic displays duplicates as received.

## 5. Verify results and stop

The Spark terminal should display a batch table containing an `envelope` column
with the synthetic event. From the other terminal, with `dc` defined, check:

```bash
dc exec glue-local bash -lc \
  'aws s3 ls "s3://$PL_DATA_BUCKET/checkpoints/local-aws-kinesis-probe-001/" --recursive'
```

Success demonstrates writer → Kinesis → local Spark and S3 checkpoint access.
Console output has Spark's default display row limit; this is not a record
reconciliation test.

Press **Ctrl+C** in the Spark terminal to stop. Keep the checkpoint for resume.
For a fresh diagnostic, stop the old query and change its checkpoint suffix
to another `local-connectivity-*` value.

## Troubleshooting

| Symptom | Check |
|---|---|
| Stream not found | Account, Region, stream name and Active state |
| Kinesis access denied | Local profile identity has the read permissions |
| CLI works but Spark authentication fails | Java SDK profile/credential-provider compatibility; CLI success alone does not verify Spark authentication |
| Expired token | Refresh host SSO session; restart the query if the provider does not refresh |
| S3 checkpoint access denied | Bucket and read/write/delete permissions on the checkpoint prefix |
| No displayed records | Writer result, initialization, checkpoint position and retained records |
| Port 4040 unavailable | Another container/Spark application owns the port |
| Temporary probe missing | Recreate it after the container is replaced |

Continue with [the application job guide](05-run-local-glue-job.md) to test the staging path.
