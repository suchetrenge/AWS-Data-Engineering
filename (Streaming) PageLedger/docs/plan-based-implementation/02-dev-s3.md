# Step 02 — Dev S3 data bucket

Previous: [Dev IAM roles](01-dev-iam.md) · Next: [Local Glue Docker setup](03-local-glue-docker.md)

## Outcome

Create `pl-dev-data-ACCOUNT_ID` in `ap-south-1` with versioning, SSE-S3,
blocked public access and the required data prefixes. Substitute the dev
account ID locally in the name and policies.

## 1. Create the bucket

1. Sign in with the setup identity and open **Amazon S3**.
2. Choose **General purpose buckets → Create bucket**.
3. Select **US East (N. Virginia) — ap-south-1**.
4. Choose bucket type **General purpose**.
5. Enter bucket name `pl-dev-data-ACCOUNT_ID`.
6. Set **Object Ownership → ACLs disabled / Bucket owner enforced**.
7. Keep **Block all public access** enabled, including all four settings.
8. Set **Bucket Versioning → Enable**.
9. Add tags `Project=PageLedger` and `Environment=dev`.
10. Select **Server-side encryption with Amazon S3 managed keys (SSE-S3)**.
11. Leave Object Lock disabled.
12. Review and choose **Create bucket**.

Bucket names are globally unique. If unavailable, use an available name
consistently in IAM policies and local configuration.
[AWS bucket creation reference](https://docs.aws.amazon.com/AmazonS3/latest/userguide/create-bucket-overview.html).

## 2. Create the data prefixes

Open **Objects → Create folder** for each row. Enter names without a leading
slash and create each folder.

| Folder | Prefix | Purpose |
|---|---|---|
| `raw` | `raw/` | Original records archived independently by Firehose |
| `firehose-errors` | `firehose-errors/` | Archive delivery failures |
| `staged` | `staged/` | Processed batch files and manifests |
| `quarantine` | `quarantine/` | Rejected records and reason codes |
| `checkpoints` | `checkpoints/` | Durable streaming recovery state |
| `spark-logs` | `spark-logs/` | Spark event logs when configured |
| `scripts` | `scripts/` | Scripts for AWS-hosted execution |

S3 folders are key prefixes; jobs also create prefixes when first writing
objects. Local code is mounted into the container and needs no S3 script upload.

## 3. Apply the HTTPS policy

1. Open **Permissions → Bucket policy → Edit**.
2. Paste the policy below, replacing both `ACCOUNT_ID` placeholders locally.
3. Review IAM Access Analyzer findings and choose **Save changes**.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "DenyInsecureTransport",
      "Effect": "Deny",
      "Principal": "*",
      "Action": "s3:*",
      "Resource": [
        "arn:aws:s3:::pl-dev-data-ACCOUNT_ID",
        "arn:aws:s3:::pl-dev-data-ACCOUNT_ID/*"
      ],
      "Condition": {
        "Bool": {
          "aws:SecureTransport": "false",
          "aws:PrincipalIsAWSService": "false"
        }
      }
    }
  ]
}
```

The policy denies insecure transport for non-service principals. The service
exclusion follows AWS network-condition guidance because service-to-service
calls can redact network context. It does not grant access by itself.
[AWS transport condition guidance](https://docs.aws.amazon.com/us_en/AmazonS3/latest/userguide/amazon-s3-policy-keys.html).

## 4. Verify the result

| Console location | Expected state |
|---|---|
| Properties → Region | `ap-south-1` |
| Properties → Versioning | Enabled |
| Properties → Default encryption | SSE-S3 |
| Permissions → Block Public Access | All enabled |
| Permissions → Object Ownership | Bucket owner enforced; ACLs disabled |
| Permissions → Bucket policy | HTTPS policy saved |
| Objects | All seven prefixes visible |

Keep lifecycle expiration rules unconfigured for now. Checkpoints, raw archives
and completed staged files/manifests must remain for the recovery horizon.

## Completion checks

- [ ] Bucket exists in the intended account/Region and matches IAM policies.
- [ ] Versioning, encryption and public access settings match the table.
- [ ] The policy covers the bucket and object ARN pattern.
- [ ] All seven prefixes are visible.

The first two resource creation steps are complete. Continue with
[Docker preparation](03-local-glue-docker.md). A live connectivity test needs
the Kinesis stream from resource step 3 in the main plan.
