# PageLedger project overview

PageLedger meters usage for a document-processing API. It turns completion
events into customer usage facts, reproducible estimated charges, and monthly
reports. The target architecture also delivers asynchronous budget alerts and
promotes deployments through dev, qa, and prod.

## Business purpose

A document-processing service needs to know how many operations each customer
performed, how many pages were billable, and which price applied when each
operation happened. Retried requests and repeated event deliveries must preserve
accurate totals. Historical price changes must remain explainable.

PageLedger records those decisions in an immutable usage ledger. Estimates use
the contract and rate version associated with the event. The ledger supplies
monthly and daily totals for reporting and investigation.

The current producer generates synthetic completion events. It represents the
usage signals a document-processing API would emit after completing work. Each
count-mode operation processes 20 pages successfully. The metering pipeline
validates and prices these events after ingestion.

## Current delivery status

The confirmed dev resource milestones are complete through resource step 3.

| Resource step | Result | Status |
|---|---|---|
| 1 | Dev producer, Firehose, and Glue IAM roles and local profile access | Complete |
| 2 | Dev S3 bucket and data prefixes | Complete |
| 3 | Dev Kinesis usage stream | Complete |

The repository also contains the producer, Glue job, billing context Lambda,
reference seed script, and warehouse SQL. Work on their dev integration has
reached the Redshift COPY path. The latest troubleshooting addressed S3 access
for the namespace's COPY role. Complete the acceptance checks in the
[enrichment and replay guide](plan-based-implementation/11-dev-enrichment-replay.md)
before marking the complete warehouse flow verified.

Budget-alert delivery and CI/CD remain planned. The current batch processor
sets publish_alerts to false, and the current commit procedure writes facts and
the batch ledger. The [implementation plan](plan.md) describes the full target.

## End-to-end architecture

```mermaid
flowchart TD
    Producer[Producer Lambda] --> Kinesis[Kinesis usage stream]
    Kinesis --> Firehose[Firehose raw archive]
    Firehose --> Raw[S3 raw envelopes]
    Kinesis --> Glue[Glue streaming processor]
    Raw --> Replay[Bounded replay]
    Replay --> Transform[Validate and price]
    Glue --> Transform
    Transform --> API[Signed billing context API]
    API --> Context[Context Lambda]
    Context --> DDB[DynamoDB contracts and rates]
    Transform --> Staged[S3 facts and manifests]
    Transform --> Quarantine[S3 rejected records]
    Staged --> Commit[Redshift commit_batch through Data API]
    Commit --> Ledger[Immutable facts and batch ledger]
    Ledger --> Reports[Daily and monthly reports]
```

Firehose archives independently of Glue. A processor or warehouse outage can
therefore be reconciled from delivered raw objects. Local development runs the
Spark processor inside the Glue Docker image while Kinesis, S3, the billing API,
DynamoDB, and Redshift remain real AWS resources.

## Customer and operation identity

| Field | Meaning | Behavior |
|---|---|---|
| tenant_id | Stable customer/account identifier | Shared by the customer's operations and used as the Kinesis partition key |
| run_id | Caller-selected producer workload identifier | Reuse for an identical retry and choose a new value for a new workload |
| index | Zero-based operation index within a run | Deterministically selects an operation in that run |
| event_id | SHA-256 of tenant_id, run_id, and index, separated by colons | Stable usage-event identity across retries |
| request_id | Readable REQ identifier containing run_id and index | Can coincide across tenants because it omits tenant_id |
| contract_version | Immutable contract snapshot key | Resolves the rate and validity interval for pricing |
| processing_version | Version of processing results | Separates fact sets produced by different processing versions |

The warehouse fact key is (tenant_id, event_id, processing_version). A repeated
transport delivery can carry exactly the same fact identity. Spark deduplicates
within each batch and the warehouse checks existing facts across batches.
Conflicting source or result hashes for the same key fail the commit.

The caller manages customer IDs and producer run IDs. Their uniqueness is an
application contract. The producer derives deterministic event IDs from those
inputs without keeping a customer registry.

## Ingestion and independent archival

The producer Lambda encodes each usage event as a JSON string inside an outer
payload object, terminates the envelope with a newline, and sends records using
PutRecords. It retries entries reported as failed and supports deliberate
duplicate delivery for verification. Request-level exceptions propagate, which
allows the operator to repeat the same deterministic invocation.

Kinesis holds the retained transport records for consumers. The dev plan uses
one provisioned shard and 72-hour retention. Firehose consumes the stream and
writes gzip NDJSON under raw/yyyy/MM/dd/HH/. Those prefixes reflect Firehose
time grouping. Billing timestamps come from event_time inside each event.

## Validation and historical pricing

The application entry point is [glue/usage_stream.py](../glue/usage_stream.py).
Its batch preparation validates required fields, event identity format, UTC
conversion, outcome, and page limits. Invalid envelopes and known reference
errors receive reason codes and are written under quarantine/.

For priced runs, Glue collects distinct (tenant_id, contract_version) keys and
calls the billing-context endpoint in groups of up to 100. The request is signed
with the active AWS identity for the API's Region and execute-api service. The
context Lambda uses DynamoDB BatchGetItem to resolve immutable contracts and
rates. Unprocessed keys are retried. Exhausted reads fail the request, allowing
Glue to fail and retry the batch.

The processor checks event_time against valid_from and valid_to and verifies
that the rate applies to the event's service. A successful operation's estimate
is pages_processed multiplied by rate_per_page. Failed operations receive zero
charge. Decimal arithmetic rounds half up to six decimal places. Billing
periods are the UTC calendar month of event_time.

For example, 100 successful operations at 20 pages each and INR 0.40 per page
produce 2,000 billable pages and INR 800.000000 of estimated charges. The
reference catalog includes a later INR 0.30 rate with a separate contract
version. Both versions remain available for historical processing.

## S3 manifests and warehouse commits

For each nonempty batch the job writes deterministic gzip fact files,
quarantine files when needed, and ready.json. The ready manifest records input,
valid, rejected, and unique counts, object URIs, and a digest of selected raw
inputs. Valid counts include duplicate inputs before deduplication.

Conditional S3 writes prevent replacement of existing objects. On an existing
key, the job compares bytes and accepts an identical retry. A content mismatch
raises an immutable-object conflict. Deterministic serialization and gzip
metadata keep repeated output byte-identical.

A priced warehouse batch also gets a separate COPY manifest listing the fact
objects. The [warehouse client](../src/pageledger/warehouse/__init__.py) calls
pl.commit_batch through the Redshift Data API and polls its statement status.
The [stored procedure](../infra/sql/commit_batch.sql) performs these operations
in one transaction:

1. Lock the writer table to serialize warehouse commits.
2. Check whether the generation and batch ID already have an identical ledger
   entry and return for a matching retry.
3. Validate the batch counts and staging manifest path.
4. COPY the staged facts into a session temporary table using the namespace's
   default IAM role.
5. Detect duplicate keys and conflicts with committed facts.
6. Insert new facts and write the batch ledger entry.

Spark completes its batch callback only after the commit returns successfully.
A crash after commit and before checkpoint advancement can retry the same
batch using the ledger and immutable manifests.

Reports aggregate pl.usage_fact through pl.tenant_usage and pl.daily_usage.
Select one processing_version when interpreting totals across reprocessing runs.

## Generations, checkpoints, and replay

GLUE_GENERATION from the local environment file becomes the job's GENERATION
argument. It namespaces configuration, Spark checkpoints, staging, and
quarantine objects. A generation configuration guard prevents reuse with changed
arguments. The failure-injection switch is excluded so a recovery test can
resume its original generation.

Use the same generation for an unchanged restart against the same source. If a
Kinesis stream is deleted and recreated, choose a fresh generation. The previous
checkpoint can contain sequence numbers that belong to the deleted stream.
A fresh checkpoint starts at the oldest retained records under TRIM_HORIZON.

Replay reads a closed raw archive prefix and filters valid events by a half-open
UTC interval. Malformed records under the prefix are quarantined because their
event time cannot be resolved. Use a new replay generation. Replaying previously
committed events with the same processing version should leave fact totals
unchanged after the warehouse key checks.

The development implementation collects a bounded batch on the driver. Its
limits are 25,000 input rows and 32 MiB of raw text. A replay selection exceeding
either limit fails and requires a smaller prefix or input selection.

## Runtime and permission boundaries

- The local Glue image uses a named hadoop user whose UID/GID match the host
  owner of mounted profile files. It prepares a writable S3A buffer directory
  and installs an SDK supporting conditional S3 writes.
- The local source is the Spark SQL aws-kinesis connector. Managed Glue uses
  the Glue streaming source. Each source uses its own generation and checkpoint.
- The producer identity can publish records. The local processor identity reads
  the stream, manages processing paths, invokes the API, and calls the Data API.
- The context Lambda role reads reference tables. API Gateway invokes that
  Lambda through its resource policy.
- The Redshift database user needs schema USAGE and procedure EXECUTE. The
  namespace's default COPY role needs staged-object GetObject and bucket-level
  ListBucket and GetBucketLocation. These AWS and database permissions serve
  different parts of the commit path.

All account IDs, API IDs, endpoint URLs, and identity-specific settings are
substituted locally. Credentials stay in approved AWS profiles. Use the
configured Region consistently across resources, signing, and job arguments.

## Planned budget alerts and deployment automation

The target alert design adds an outbox row when a customer's monthly estimate
crosses its configured budget. A scheduled dispatcher sends outbox items to
SQS, a starter invokes a budget workflow, and SNS delivers notifications.
DynamoDB records case acknowledgements and escalation state. The target CI/CD
pipeline tests and promotes artifacts through dev, qa, and prod with approvals.
Those components are tracked separately from the confirmed resource milestones.

## Operating references

- [Implementation sequence and dev guides](plan-based-implementation/README.md)
- [Project plan and acceptance checks](plan.md)
- [Console setup and recovery runbook](runbook.md)
- [Local Glue reference](local-glue.md)
- [High-level architecture](architecture-high-level.png)
- [Detailed architecture](architecture.png)
- [Data model](data-model.png)
