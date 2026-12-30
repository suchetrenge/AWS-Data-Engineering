"""Generate deterministic count-mode usage events for a single Lambda invocation.

A tenant_id names the customer or account whose usage is being metered. The
caller chooses run_id to identify a generation run, and each operation receives
an index starting at zero. Together, tenant_id, run_id, and index determine the
stable event_id. The warehouse adds processing_version to its fact key.

request_id is a human-readable identifier derived from run_id and index. Since
it omits tenant_id, two tenants using the same run_id and index receive the
same request_id. Treat (tenant_id, event_id) as the usage-event identity.
Repeating the same inputs generates the same events for retry and deduplication.
"""

import hashlib
import time
from datetime import timedelta

import boto3

from pageledger.config import Settings
from pageledger.events import canonical, parse, utc


def publish(client, name, records):
    """Send a batch to Kinesis and retry records reported as failed.

    PutRecords can accept some records while rejecting others. Match each result
    to its original record, then retry only entries with an error code using
    bounded exponential delays. A request-level exception propagates to Lambda.
    If a request was accepted but its response was lost, a later invocation can
    send duplicates, so downstream processing must use stable event identities.
    """
    for attempt in range(5):
        result = client.put_records(StreamName=name, Records=records)
        records = [
            record
            for record, status in zip(records, result["Records"], strict=True)
            if "ErrorCode" in status
        ]
        if not records:
            return
        if attempt < 4:
            time.sleep(0.2 * 2**attempt)
    raise RuntimeError("Kinesis record retries exhausted")


def lambda_handler(event, context):
    """Generate and publish a count-mode run from a Lambda event.

    The input supplies run_id, count, start_time, tenant_id, and
    contract_version. duplicate_every optionally re-sends every Nth operation;
    zero disables those deliberate duplicates. Each operation represents a
    successful 20-page request, with its event time one second after the
    previous operation. The return values summarize successfully delivered
    transport records and expected unique operations and pages.

    Use a new run_id for a new workload for the same tenant. Retry the exact
    input with the same run_id to reproduce identities and payloads. The caller
    controls run_id uniqueness; this handler does not store or enforce it.
    """
    settings = Settings.from_env()
    if event.get("mode", "count") != "count":
        raise ValueError("This handler supports direct count-mode invocations")
    count = event["count"]
    duplicate = event.get("duplicate_every", 0)
    run = event["run_id"]
    if type(count) is not int or not 1 <= count <= 10_000:
        raise ValueError("count must be 1–10000")
    if (
        type(duplicate) is not int
        or duplicate < 0
        or not isinstance(run, str)
        or not run
    ):
        raise ValueError("Invalid run_id or duplicate_every")
    # Normalize the supplied starting time to UTC so a repeated input produces
    # the same event timestamps regardless of its original timezone offset.
    start = utc(event["start_time"])
    tenant = event["tenant_id"]
    client = boto3.client("kinesis", region_name=settings.region)
    batch = []
    for index in range(count):
        # Index is zero-based. Include the tenant in event_id so identical run
        # identifiers and indexes for different customers remain distinct.
        usage = {
            "event_id": hashlib.sha256(f"{tenant}:{run}:{index}".encode()).hexdigest(),
            "tenant_id": tenant,
            "request_id": f"REQ-{run}-{index:09d}",
            "contract_version": event["contract_version"],
            "event_time": (start + timedelta(seconds=index)).isoformat(),
            "service": "document_extraction",
            "outcome": "SUCCESS",
            "pages_processed": 20,
        }
        # Firehose archives these newline-delimited envelopes. Kinesis uses the
        # tenant as its partition key, grouping that customer's records by shard.
        wire = canonical({"payload": canonical(usage)}) + "\n"
        parse(wire)
        record = {"Data": wire.encode(), "PartitionKey": tenant}
        batch.append(record)
        # Send an identical transport record to exercise downstream deduplication.
        if duplicate and (index + 1) % duplicate == 0:
            batch.append(record)
        # Bound each PutRecords call; retries preserve the original record bytes.
        if len(batch) >= 250:
            publish(client, settings.stream_name, batch)
            batch = []
    if batch:
        publish(client, settings.stream_name, batch)
    return {
        "unique_operations": count,
        "expected_pages": 20 * count,
        "delivered_records": count + (count // duplicate if duplicate else 0),
    }
