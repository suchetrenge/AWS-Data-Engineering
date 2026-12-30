# Step 01 — Dev IAM execution roles

[Guide index](README.md) · Next: [Dev S3 bucket](02-dev-s3.md)

## Outcome and prerequisites

Use an existing setup identity authorized to create roles and inline policies.
Replace every `ACCOUNT_ID` in the JSON with the dev account ID locally. All
regional ARNs below use `ap-south-1`. Policies may reference the future bucket
and stream before they exist.

| Role | Trusted service | Responsibility |
|---|---|---|
| `pl-dev-producer-role` | `lambda.amazonaws.com` | Publish usage events |
| `pl-dev-firehose-role` | `firehose.amazonaws.com` | Read Kinesis and archive original records |
| `pl-dev-glue-role` | `glue.amazonaws.com` | Read Kinesis and manage processing output/checkpoints |

## 1. Create each role

Repeat these steps for each row:

1. Open **IAM → Roles → Create role**.
2. Choose **Custom trust policy**.
3. Paste this policy, replacing SERVICE_PRINCIPAL with the trusted service from the table (above).
4. Choose **Next**. Leave managed permissions unselected.
5. Choose **Next** and enter the exact role name.
6. Add tags `Project=PageLedger` and `Environment=dev`.
7. Choose **Create role**.
8. Open **Permissions → Add permissions → Create inline policy**.
9. Select **JSON** and paste the corresponding permission policy below.
10. Review and save using the specified inline policy name.

Trust policy template:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": {"Service": "SERVICE_PRINCIPAL"},
      "Action": "sts:AssumeRole"
    }
  ]
}
```

Trust controls who may assume a role; permissions control its available actions.

## 2. Producer permissions

Role: `pl-dev-producer-role`  
Inline policy: `pl-dev-producer-permissions`

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "WriteUsageEvents",
      "Effect": "Allow",
      "Action": "kinesis:PutRecords",
      "Resource": "arn:aws:kinesis:ap-south-1:ACCOUNT_ID:stream/pl-dev-usage-stream"
    },
    {
      "Sid": "CreateProducerLogGroup",
      "Effect": "Allow",
      "Action": "logs:CreateLogGroup",
      "Resource": "arn:aws:logs:ap-south-1:ACCOUNT_ID:log-group:/aws/lambda/pl-dev-producer:*"
    },
    {
      "Sid": "WriteProducerLogs",
      "Effect": "Allow",
      "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
      "Resource": "arn:aws:logs:ap-south-1:ACCOUNT_ID:log-group:/aws/lambda/pl-dev-producer:log-stream:*"
    }
  ]
}
```

The producer Lambda is created later. Add reference lookup permissions when
Phase 2 is implemented. Set log retention to 14 days when the log group exists.

## 3. Firehose permissions

Role: `pl-dev-firehose-role`  
Inline policy: `pl-dev-firehose-permissions`

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ReadUsageStream",
      "Effect": "Allow",
      "Action": [
        "kinesis:DescribeStream", "kinesis:DescribeStreamSummary",
        "kinesis:ListShards", "kinesis:GetShardIterator", "kinesis:GetRecords"
      ],
      "Resource": "arn:aws:kinesis:ap-south-1:ACCOUNT_ID:stream/pl-dev-usage-stream"
    },
    {
      "Sid": "InspectArchiveBucket",
      "Effect": "Allow",
      "Action": [
        "s3:ListBucket", "s3:GetBucketLocation", "s3:ListBucketMultipartUploads"
      ],
      "Resource": "arn:aws:s3:::pl-dev-data-ACCOUNT_ID"
    },
    {
      "Sid": "DeliverRawArchive",
      "Effect": "Allow",
      "Action": ["s3:PutObject", "s3:GetObject", "s3:AbortMultipartUpload"],
      "Resource": [
        "arn:aws:s3:::pl-dev-data-ACCOUNT_ID/raw/*",
        "arn:aws:s3:::pl-dev-data-ACCOUNT_ID/firehose-errors/*"
      ]
    },
    {
      "Sid": "WriteDeliveryLogs",
      "Effect": "Allow",
      "Action": "logs:PutLogEvents",
      "Resource": "arn:aws:logs:ap-south-1:ACCOUNT_ID:log-group:/aws/kinesisfirehose/pl-dev-raw-archive:log-stream:*"
    }
  ]
}
```

When configuring Firehose later, use log group
`/aws/kinesisfirehose/pl-dev-raw-archive`. The setup identity creates/selects
the group and destination stream; the execution role writes events. Set log
retention to 14 days.

This policy assumes same-account S3 with SSE-S3. Customer-managed KMS keys need
additional permissions/key policies.
[AWS Firehose access reference](https://docs.aws.amazon.com/firehose/latest/dev/controlling-access.html).

## 4. Glue permissions

Role: `pl-dev-glue-role`  
Inline policy: `pl-dev-glue-permissions`

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ReadUsageStream",
      "Effect": "Allow",
      "Action": [
        "kinesis:DescribeStream", "kinesis:DescribeStreamSummary",
        "kinesis:ListShards", "kinesis:GetShardIterator", "kinesis:GetRecords"
      ],
      "Resource": "arn:aws:kinesis:ap-south-1:ACCOUNT_ID:stream/pl-dev-usage-stream"
    },
    {
      "Sid": "InspectDataBucket",
      "Effect": "Allow",
      "Action": [
        "s3:ListBucket", "s3:GetBucketLocation", "s3:ListBucketMultipartUploads"
      ],
      "Resource": "arn:aws:s3:::pl-dev-data-ACCOUNT_ID"
    },
    {
      "Sid": "ReadArchiveAndScripts",
      "Effect": "Allow",
      "Action": "s3:GetObject",
      "Resource": [
        "arn:aws:s3:::pl-dev-data-ACCOUNT_ID/raw/*",
        "arn:aws:s3:::pl-dev-data-ACCOUNT_ID/scripts/*"
      ]
    },
    {
      "Sid": "ManageProcessingObjects",
      "Effect": "Allow",
      "Action": [
        "s3:GetObject", "s3:PutObject", "s3:DeleteObject",
        "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"
      ],
      "Resource": [
        "arn:aws:s3:::pl-dev-data-ACCOUNT_ID/staged/*",
        "arn:aws:s3:::pl-dev-data-ACCOUNT_ID/quarantine/*",
        "arn:aws:s3:::pl-dev-data-ACCOUNT_ID/checkpoints/*",
        "arn:aws:s3:::pl-dev-data-ACCOUNT_ID/spark-logs/*"
      ]
    },
    {
      "Sid": "WriteGlueLogs",
      "Effect": "Allow",
      "Action": [
        "logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"
      ],
      "Resource": "arn:aws:logs:ap-south-1:ACCOUNT_ID:log-group:/aws-glue/*"
    },
    {
      "Sid": "PublishGlueMetrics",
      "Effect": "Allow",
      "Action": "cloudwatch:PutMetricData",
      "Resource": "*",
      "Condition": {"StringEquals": {"cloudwatch:namespace": "Glue"}}
    }
  ]
}
```

Spark manages temporary output/checkpoint objects, so processing prefixes
include deletion permissions. Application code must still preserve committed
batches and recovery state. Archive and script objects have read access only.
`PutMetricData` requires a wildcard resource; the condition limits its namespace
to `Glue`. Add API Gateway and Redshift permissions in Phase 2.

## 5. Authorize the local Glue profile

The container uses host profile `pl-dev-local`. It does not implicitly assume
`pl-dev-glue-role`, whose trust policy is for the Glue service.

Grant the profile's backing identity these statements from the Glue policy:

- `ReadUsageStream`
- `InspectDataBucket`
- `ReadArchiveAndScripts`
- `ManageProcessingObjects`

For IAM Identity Center, add them to the dev permission set and provision the
updated permission set to the account. For an existing role-based profile,
add them to the backing role through the approved IAM process. Refresh the
local session after permission changes if necessary.

The event writer in document 04 needs a separate identity with
`kinesis:PutRecords` on the dev stream. Local Glue needs read access to Kinesis.

## Completion checks

- [ ] All three roles exist with the exact dev names and intended trust.
- [ ] Each inline policy uses the correct account substitutions locally.
- [ ] Runtime policies are scoped to the intended dev resources/actions.
- [ ] The local profile identity has the required data permissions.
- [ ] Committed documentation retains placeholders only.

Continue with [Step 02 — Dev S3 bucket](02-dev-s3.md).
