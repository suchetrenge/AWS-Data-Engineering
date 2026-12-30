# AWS Data Engineering

Hands-on AWS projects covering streaming usage metering, warehouse ingestion, and event-driven serverless processing.

## PageLedger — streaming usage metering

[PageLedger](%28Streaming%29%20PageLedger/README.md) turns document-processing API completion events into deduplicated customer usage totals and reproducible estimated charges. A synthetic Lambda producer supplies events for development and verification.

**Core flow:** Lambda → Kinesis → Glue Spark Streaming → S3 staging → Redshift Serverless. Firehose independently archives raw events to S3; an IAM-protected API Gateway and Lambda lookup resolves historical contracts and rates from DynamoDB.

- Validates events, quarantines rejected records, and prices usage with decimal arithmetic.
- Uses immutable facts, a batch ledger, and atomic warehouse commits to handle duplicate deliveries and retries.
- Supports bounded replay from the raw archive with generation-scoped checkpoints.
- Includes pytest tests and a local Glue Docker setup connected to AWS resources.

**Status:** Streaming, enrichment, warehouse, and replay code are present; dev integration and acceptance checks are ongoing. Budget alerts through SQS, Step Functions, and SNS, plus CloudFormation/CodePipeline deployment, remain planned.

See the [project overview](%28Streaming%29%20PageLedger/docs/project-overview.md) for implementation details and current verification status.

## Other projects

| Project | Summary |
|---|---|
| [Matrix transposition with Lambda Layers](Others/lambda-S3/README.md#-project-1-matrix-transposition-with-aws-lambda) | Reusable Python matrix-transposition function packaged as a Lambda Layer. |
| [S3 file-size alert](Others/lambda-S3/README.md#-project-2-s3-file-size-alert-with-aws-lambda) | S3 upload-triggered Lambda example that reads object metadata and logs a warning for files exceeding 100 MB. |

## Explore

- [PageLedger setup, architecture, and documentation](%28Streaming%29%20PageLedger/README.md)
- [Lambda mini-project guide](Others/lambda-S3/README.md)
- [More data engineering projects](https://github.com/suchetrenge/Data-Engineering): Spotify-to-Snowflake ETL, Spark analytics, and Hadoop MapReduce.
