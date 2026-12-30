# Dev Redshift Serverless warehouse

## 1. Create the namespace and workgroup

1. Create `pl-dev-copy-role` in IAM with service trust for Redshift and Redshift
   Serverless. Allow `s3:GetObject` on `arn:aws:s3:::pl-dev-data-ACCOUNT_ID/staged/*`
   and bucket-scoped `s3:ListBucket` and `s3:GetBucketLocation`. This role reads
   manifests and data files for COPY.
2. In **Redshift Serverless**, create namespace `pl-dev-namespace`, database
   `pageledger`, and workgroup `pl-dev-workgroup` in **ap-south-1**.
3. Use the lowest supported capacity appropriate for dev, keep public access
   off, and select the intended private networking. The job uses the Data API
   instead of connecting to a database port. For standard S3 COPY in this setup,
   leave enhanced VPC routing off.
4. Associate `pl-dev-copy-role` with the namespace and make it the **default**
   IAM role. Record the workgroup ARN with its ID for IAM policies.
5. In **Query Editor v2**, connect to database `pageledger` as the namespace
   admin. Open and execute these files in order:

   1. [schema.sql](../../infra/sql/schema.sql)
   2. [commit_batch.sql](../../infra/sql/commit_batch.sql)
   3. [reports.sql](../../infra/sql/reports.sql)

The procedure uses the namespace's default COPY role and commits facts and the
batch ledger together. Alert publishing is disabled for both live and replay.

## 2. Grant the job access

1. Give the local Glue profile identity `redshift-data:ExecuteStatement`,
   `redshift-data:DescribeStatement`, and `redshift-data:CancelStatement`
   as applicable, plus `redshift-serverless:GetCredentials` on the dev
   workgroup. Restrict statement access to the runner's statements. Apply the
   equivalent permissions to the Glue role only if running the managed job.
2. Resolve the mapped database username by running `SELECT current_user`
   through the Data API as the same profile the job uses. The workgroup is
   selected by name in the command. Poll the returned ID and retrieve the result.

```bash
aws redshift-data execute-statement --profile YOUR_DEV_PROFILE --region ap-south-1 \
  --workgroup-name pl-dev-workgroup --database pageledger --sql 'SELECT current_user'
aws redshift-data describe-statement --profile YOUR_DEV_PROFILE --region ap-south-1 \
  --id STATEMENT_ID
aws redshift-data get-statement-result --profile YOUR_DEV_PROFILE --region ap-south-1 \
  --id STATEMENT_ID
```

   The operator needs `GetStatementResult` for this check. The ingestion job
   only polls status. Wait for `FINISHED` before retrieving results.
3. As admin, grant these privileges to the exact database username returned.
   Replace the placeholder between the double quotes. If the database user has
   not been created by authentication, provision the IAM-mapped user with password
   authentication disabled before granting privileges.

```sql
GRANT USAGE ON SCHEMA pl TO "MAPPED_DATABASE_USER";
GRANT EXECUTE ON PROCEDURE pl.commit_batch(
    VARCHAR, BIGINT, VARCHAR, VARCHAR, INTEGER, INTEGER, INTEGER, INTEGER
) TO "MAPPED_DATABASE_USER";
```

The job calls the procedure with Data API parameters. Keep table write
permissions with the procedure owner. Restrict S3 writers to their processing
paths and grant the copy role access only to the intended staging bucket.

See [Redshift Data API IAM permissions](https://docs.aws.amazon.com/redshift/latest/mgmt/data-api-iam.html)
and [COPY role authorization](https://docs.aws.amazon.com/redshift/latest/dg/copy-parameters-authorization.html).

Next: [Enrichment, replay, and verification](11-dev-enrichment-replay.md).
