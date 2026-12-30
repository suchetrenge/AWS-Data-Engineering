# Dev enrichment, replay, and verification

Complete the [reference table](08-dev-dynamodb.md), [API](09-dev-billing-context-api.md),
and [warehouse](10-dev-redshift.md) setup before starting this stage.

## 1. Start a priced local stream

Stop the staging-only job. From the repo root, with the `dc` helper defined,
set the real dev endpoint in the current shell. Use a fresh generation and
processing version so earlier staging files remain readable.

```bash
# Paste the actual Invoke URL for POST /billing-context/batch from stage v1.
read -r -p 'Billing context invoke URL: ' PL_CONTEXT_URL
export PL_CONTEXT_URL

dc exec -T -e PL_CONTEXT_URL glue-local bash -lc '
  export PYTHONPATH="/home/hadoop/workspace/src${PYTHONPATH:+:$PYTHONPATH}"
  python3.11 -
' <<'PY'
import os
import socket
from urllib.parse import urlsplit

import boto3

from pageledger.pricing import lookup

url = os.environ["PL_CONTEXT_URL"].strip()
endpoint = urlsplit(url)
if endpoint.scheme != "https" or not endpoint.hostname:
    raise SystemExit("Use the full HTTPS invoke URL from API Gateway stage v1")
try:
    socket.getaddrinfo(endpoint.hostname, 443)
except socket.gaierror as exc:
    raise SystemExit(f"Glue container cannot resolve {endpoint.hostname}: {exc}") from None

keys = [("meridian-legal", "v1")]
session = boto3.Session()
result = lookup(session, os.environ["AWS_REGION"], url, keys)
if result[keys[0]].get("rate_id") != "document-v1":
    raise SystemExit("Billing API did not return the seeded document-v1 rate")
print("Signed billing context lookup passed from Glue")
PY
```

Continue once this prints the success message. If DNS fails, check that you
copied the real stage URL and that the hostname resolves in Docker. For an
`ap-south-1` API, the job's `AWS_REGION` should also be `ap-south-1` in this
same-region setup. If the URL passed to a previous run changes, use a fresh
generation because the job saves the URL in the generation configuration.
If you only fixed DNS and the arguments are identical, reuse the generation.

```bash
dc exec -e PL_CONTEXT_URL glue-local bash -lc '
  set -e
  export PYTHONPATH="/home/hadoop/workspace/src${PYTHONPATH:+:$PYTHONPATH}"
  account=$(aws sts get-caller-identity --query Account --output text)
  spark-submit --master "local[2]" --conf spark.speculation=false \
    --jars /usr/share/aws/kinesis/spark-sql-kinesis/lib/spark-streaming-sql-kinesis-connector_2.12-1.1.0.jar \
    /home/hadoop/workspace/glue/usage_stream.py \
    --JOB_NAME pl-dev-usage-stream-local --SOURCE spark --RUN_MODE live \
    --REGION "$AWS_REGION" --BUCKET "$PL_DATA_BUCKET" \
    --STREAM_ARN "arn:aws:kinesis:$AWS_REGION:$account:stream/$PL_STREAM_NAME" \
    --GENERATION local-priced-001 --PROCESSING_VERSION v2 \
    --CONTEXT_URL "$PL_CONTEXT_URL" --WORKGROUP_NAME "$PL_WORKGROUP_NAME" \
    --DATABASE "$PL_DATABASE"
'
```

Invoke the [producer baseline](07-dev-producer.md). The local source can also
read earlier retained records. Use a clean dev stream/warehouse or capture
before-and-after counts if the stream contains unrelated probe records.
The job waits for the Redshift commit before completing Spark's micro-batch.

## 2. Verify pricing, deduplication, and recovery

From Query Editor v2, inspect dev totals and the warehouse ledger:

```sql
SELECT * FROM pl.tenant_usage
WHERE tenant_id = 'meridian-legal' AND processing_version = 'v2'
  AND billing_period = DATE '2026-10-01';

SELECT generation, batch_id, input_count, valid_count, rejected_count, inserted_count
FROM pl.batch_commits WHERE generation LIKE 'local-priced-%'
ORDER BY generation, batch_id;

SELECT tenant_id, event_id, processing_version, COUNT(*)
FROM pl.usage_fact GROUP BY 1, 2, 3 HAVING COUNT(*) > 1;
```

- The baseline adds 100 facts, 2,000 billable pages, and INR 800.000000.
  Repeating the exact invoke adds no facts. A run can span several batches.
- Send a separate 100-event run using contract `v2` and start time
  `2026-10-18T13:00:00Z`. At INR 0.30 per page it adds INR 600.000000.
  Previously written facts retain their original rates.
- Send a one-event run with an unseeded tenant. Check the `quarantine/` prefix
  for `CONTRACT_NOT_FOUND` and verify no extra facts.
- To test restart, select the next batch number in a dedicated test generation
  and start that run with `--FAIL_AFTER_COMMIT_BATCH BATCH_NUMBER`. Send test
  data. After the injected failure, remove that flag and restart with the same
  generation and arguments. A completed batch is recognized by its manifest hash.
- API throttling or unavailability causes batch failure after retries. Restore
  the endpoint before restarting with the same configuration.

## 3. Replay a frozen archive range

Stop the live job before this check. Wait for Firehose delivery and use a
closed `raw/yyyy/MM/dd/HH/` prefix. The archive prefix is based on Firehose
time. Replay bounds apply to valid records' UTC event times. Malformed records
under the selected prefix are quarantined because their time cannot be resolved.

```bash
export PL_REPLAY_PATH=raw/YYYY/MM/DD/HH/
dc exec -e PL_CONTEXT_URL -e PL_REPLAY_PATH glue-local bash -lc '
  set -e
  export PYTHONPATH="/home/hadoop/workspace/src${PYTHONPATH:+:$PYTHONPATH}"
  spark-submit --master "local[2]" --conf spark.speculation=false \
    /home/hadoop/workspace/glue/usage_stream.py \
    --JOB_NAME pl-dev-usage-replay-local --SOURCE spark --RUN_MODE replay \
    --REGION "$AWS_REGION" --BUCKET "$PL_DATA_BUCKET" \
    --GENERATION local-replay-001 --PROCESSING_VERSION v2 \
    --REPLAY_PREFIX "s3://$PL_DATA_BUCKET/$PL_REPLAY_PATH" \
    --REPLAY_FROM 2026-10-18T10:00:00Z --REPLAY_TO 2026-10-18T11:00:00Z \
    --CONTEXT_URL "$PL_CONTEXT_URL" --WORKGROUP_NAME "$PL_WORKGROUP_NAME" \
    --DATABASE "$PL_DATABASE"
'
```

Expect an unchanged fact total when replaying only previously committed
events under the same processing version. Check `pl.batch_commits` for
`local-replay-001`, with `inserted_count=0` and `publish_alerts=false`.
An empty range creates no ledger row. For the dev job, keep each replay
selection below 25,000 input lines and 32 MiB of serialized event text.
Use a new generation and a narrower, closed prefix if a selection is too large.

## 4. Optional managed Glue deployment

For a dev integration run on managed Glue, package the shared Python modules,
upload the job and ZIP under `scripts/`, and use the existing service role.

```bash
export PL_DATA_BUCKET=pl-dev-data-ACCOUNT_ID
glue_zip=$(mktemp -d)/pageledger-glue.zip
(cd src && zip -r "$glue_zip" pageledger -x '*/__pycache__/*' '*.pyc')
aws s3 cp --profile YOUR_DEV_SETUP_PROFILE glue/usage_stream.py \
  "s3://$PL_DATA_BUCKET/scripts/usage_stream.py"
aws s3 cp --profile YOUR_DEV_SETUP_PROFILE "$glue_zip" \
  "s3://$PL_DATA_BUCKET/scripts/pageledger-glue.zip"
```

In Glue Studio, choose the Spark script editor and a streaming job for live
mode. Use Glue 5.0, the role `pl-dev-glue-role`, two G.1X workers, max
concurrent runs 1, and retries 0. For replay choose a separate Spark batch job.
Set the script location to the uploaded Python file and
`--extra-py-files` to the ZIP URI. Use `--SOURCE=glue`, the actual stream
ARN, a fresh `live-*` generation, and the region, bucket, context URL,
database, and workgroup options above. Use a separate `replay-*` generation
for managed replay. Keep job bookmarks disabled and Spark speculation off.
Start with a small test run and stop the streaming job after verification.

The managed and local sources use separate checkpoints. This repository's
local connector was verified with the standalone probe. The application
and managed job require their own acceptance runs.
