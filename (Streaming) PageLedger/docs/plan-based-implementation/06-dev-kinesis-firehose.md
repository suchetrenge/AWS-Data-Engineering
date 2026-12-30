# Dev Kinesis and Firehose

This guide covers [plan §6](../plan.md) resource steps 3 and 4. Complete the
[IAM](01-dev-iam.md) and [S3](02-dev-s3.md) guides first. Use **ap-south-1**
throughout. Substitute the dev bucket name locally.

## 1. Create the Kinesis source

1. In **Kinesis → Data streams → Create data stream**, enter `pl-dev-usage-stream`.
2. Select **Provisioned** and enter **1 shard**. Create the stream and wait for
   **Active**.
3. In the stream configuration, set retention to **72 hours**. Enable server-side
   encryption and select the AWS managed Kinesis key `alias/aws/kinesis`.
4. Verify the stream before configuring Firehose.

```bash
aws kinesis describe-stream-summary --profile YOUR_DEV_PROFILE --region ap-south-1 \
  --stream-name pl-dev-usage-stream \
  --query 'StreamDescriptionSummary.{Status:StreamStatus,Hours:RetentionPeriodHours,Shards:OpenShardCount,Key:KeyId}'
```

Expect one shard, 72 hours, the Kinesis key, and `ACTIVE`. The producer uses the
tenant ID as the partition key. Keep this stream separate from the Firehose
delivery stream.

## 2. Configure independent archival

1. In **Amazon Data Firehose → Create Firehose stream**, choose **Amazon Kinesis
   Data Streams** as the source and **Amazon S3** as the destination.
2. Select `pl-dev-usage-stream` and name the delivery stream `pl-dev-raw-archive`.
3. Select bucket `pl-dev-data-ACCOUNT_ID`. Set the destination prefix to
   `raw/!{timestamp:yyyy/MM/dd/HH}/` and the error prefix to
   `firehose-errors/!{firehose:error-output-type}/!{timestamp:yyyy/MM/dd/HH}/`.
   Leave the prefix timezone at UTC and compression at **GZIP**.
4. Set buffering hints to **1 MiB** and **60 seconds**. Disable transformation,
   format conversion, dynamic partitioning, and extra newline insertion.
   The producer already terminates every record with a newline.
5. Select the existing `pl-dev-firehose-role`. Enable CloudWatch error logging.
   Use `/aws/kinesisfirehose/pl-dev-raw-archive` when configuring a log group
   explicitly and set its retention to 14 days. Confirm the role can write to
   the actual configured log stream.
6. Create the delivery stream and wait for **Active**. Start the producer only
   after Firehose is ready so the verification records can be archived.

After sending a test event, check Firehose's delivery metrics and inspect the
bucket under `raw/`. Small batches wait for a buffer flush. The date in the
prefix reflects Firehose's delivery grouping, while each event carries its own
billing timestamp. Download one gzip object locally and inspect its NDJSON.

See [Firehose destination settings](https://docs.aws.amazon.com/firehose/latest/dev/create-destination.html)
and [Firehose prefix rules](https://docs.aws.amazon.com/firehose/latest/dev/s3-prefixes.html).

Next: [Producer Lambda](07-dev-producer.md).
