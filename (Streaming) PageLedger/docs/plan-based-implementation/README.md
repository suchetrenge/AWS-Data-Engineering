# Dev implementation steps

Detailed procedures for PageLedger's dev setup through enrichment, warehouse
commits, and replay. All resource names target `dev` in `us-east-1`. Step Functions
is excluded from these procedures.

## Read and execute in order

| Document | Scope | Prerequisite |
|---|---|---|
| [01 — Dev IAM roles](01-dev-iam.md) | Producer, Firehose, Glue execution roles and local profile permissions | Authorized setup identity |
| [02 — Dev S3 bucket](02-dev-s3.md) | Bucket, prefixes, encryption, versioning, HTTPS policy | IAM policies prepared |
| [03 — Local Glue Docker setup](03-local-glue-docker.md) | Docker/WSL, credentials, Compose, runtime and S3 checks | Bucket and local permissions |
| [04 — Kinesis connectivity test](04-kinesis-connectivity.md) | Spark connector probe and deterministic test event | Kinesis stream already exists |
| [05 — Run the application job](05-run-local-glue-job.md) | Local staging, quarantine, checkpoints | Docker, Kinesis and a producer |
| [06 — Kinesis and Firehose](06-dev-kinesis-firehose.md) | Plan resource steps 3 and 4 | IAM and S3 |
| [07 — Producer Lambda](07-dev-producer.md) | Package and invoke a dev Lambda | Kinesis and Firehose |
| [08 — DynamoDB](08-dev-dynamodb.md) | Tables and immutable seeding | Dev setup identity |
| [09 — Billing context API](09-dev-billing-context-api.md) | Lambda, IAM REST route and signed verification | Seeded tables |
| [10 — Redshift](10-dev-redshift.md) | Namespace, workgroup, COPY role, SQL and grants | Dev staging bucket |
| [11 — Enrichment and replay](11-dev-enrichment-replay.md) | Priced streaming, bounded replay and validation | Producer, API and warehouse |

After IAM and S3, follow guides **06 → 07 → 03 → 04 → 05** and then
**08 → 09 → 10 → 11**. Guides 03–05 keep their existing numbers for the local
workflow. This sequence stops before budget alert delivery and CI/CD.

## Dev values

| Setting | Value |
|---|---|
| Region | `us-east-1` |
| Environment | `dev` |
| Account | `ACCOUNT_ID` placeholder for the target 12-digit account ID |
| Data bucket | `pl-dev-data-ACCOUNT_ID` |
| Kinesis stream | `pl-dev-usage-stream` |
| Firehose delivery stream | `pl-dev-raw-archive` |
| Producer Lambda | `pl-dev-producer` |
| Local AWS profile | `pl-dev-local` |
| Local generation | `local-001` |
| Processing version | `v1` |

Replace every `ACCOUNT_ID` locally before submitting a policy or command to
AWS. IAM does not interpolate placeholders. If the bucket name is unavailable
globally, choose an available name and use it consistently everywhere.

Use an existing authorized setup identity for resource creation. Local Glue
uses a profile whose backing identity has the data permissions required by
Glue. Creating a service execution role alone does not authorize a laptop.

## Credentials and private configuration

This guide contains placeholders and synthetic events only.

- Authenticate using an approved host AWS profile, preferably with temporary
  credentials. Do not create access keys for these procedures.
- Keep real account configuration, SSO URLs, identity ARNs and credentials
  out of committed documentation.
- Keep access keys, session tokens and passwords out of commands, examples,
  screenshots and repository files.
- `local/glue/.env` holds non-secret local settings and stays git-ignored.
  Credentials come from the mounted host `~/.aws` profile.
- Identity checks display account metadata locally; do not paste their output
  into these documents.
- Run host commands from the repository root in Bash/WSL.
- These procedures do not indicate that resources have been created or tested.

## Implementation status

The repository includes the count-mode producer, Glue entry point, pricing
lookup API, seed script and warehouse SQL. Guide 11 covers live verification in
dev. The connectivity probe remains a separate diagnostic.

## Related documentation

- [Implementation plan and progress tracker](../plan.md)
- [Console and operating runbook](../runbook.md)
- [Local Glue environment reference](../local-glue.md)
