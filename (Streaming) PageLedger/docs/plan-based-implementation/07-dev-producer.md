# Dev producer Lambda

The [producer handler](../../src/pageledger/producer/handler.py) generates
deterministic count-mode events. Run the function directly for this dev scope.
The plan's sustained workflow is deferred.

## 1. Package the Python source

From the repository root:

```bash
producer_zip=$(mktemp -d)/pageledger-producer.zip
(cd src && zip -r "$producer_zip" pageledger -x '*/__pycache__/*' '*.pyc')
printf '%s\n' "$producer_zip"
```

The ZIP must contain `pageledger/` at its root. Lambda supplies Boto3.

## 2. Create and configure the function

1. In **Lambda → Create function → Author from scratch**, create
   `pl-dev-producer` in **ap-south-1** using **Python 3.12** and **x86_64**.
2. Select the existing execution role `pl-dev-producer-role`.
3. In **Code**, upload the ZIP, then set the runtime handler to
   `pageledger.producer.handler.lambda_handler`.
4. In **Configuration → General configuration**, set memory to **512 MB** and
   timeout to **10 minutes**. Set reserved concurrency to 1 where quota allows.
5. In **Environment variables**, set `PL_ENV=dev` and
   `PL_STREAM_NAME=pl-dev-usage-stream`.
6. Publish a version after the first successful invocation if you need a fixed
   function revision for repeated testing.

## 3. Invoke from the Lambda console

In **Test**, save a private test event with this synthetic input:

```json
{
  "run_id": "baseline-001",
  "count": 100,
  "duplicate_every": 10,
  "start_time": "2026-10-18T10:00:00Z",
  "tenant_id": "meridian-legal",
  "contract_version": "v1"
}
```

Expect 100 unique operations, 110 delivered records, and 2,000 expected
pages. Reuse this input to verify retry deduplication. Choose a different run
ID for independent data. Identical invocations send identical payloads and
event IDs but append new transport records to Kinesis.

Check `IncomingRecords` in Kinesis monitoring and wait for the gzip archive
under `raw/`. Confirm each outer JSON object carries a string field
`payload`. The S3 archive retains intentional duplicates.

Start the [local Glue job](05-run-local-glue-job.md) for staging and quarantine
verification. Then continue with [DynamoDB](08-dev-dynamodb.md).
