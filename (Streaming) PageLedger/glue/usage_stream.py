"""Validate, stage, and optionally price PageLedger usage events.

Live mode consumes Kinesis in 30-second Spark micro-batches. Replay mode reads
an S3 archive prefix once and filters valid events by a half-open UTC time
window. Both paths call the same batch processor, which writes immutable S3
objects and, when warehouse settings are supplied, waits for a Redshift Data
API commit before allowing the streaming callback to finish.

Local runs use the Spark SQL Kinesis connector, while managed Glue runs use
the Glue streaming source. Their checkpoints must use separate generations.
The job keeps batch contents on the driver within explicit development limits;
it is not a distributed enrichment implementation. Alert publishing is disabled
for both modes. Pricing and warehouse commits are enabled only when all three
context and warehouse options are provided.
"""

import argparse
import gzip
import re

import boto3
from botocore.exceptions import ClientError

from pageledger.events import canonical, digest, parse, utc
from pageledger.pricing import lookup, price
from pageledger.warehouse import commit

# prepare() collects each batch on the driver for lookup, sorting, and upload.
# Bound both record count and input bytes to fail rather than grow without limit.
MAX_BATCH_ROWS = 25_000
MAX_BATCH_BYTES = 32 * 1024 * 1024


def arguments():
    """Parse job options and reject incompatible source, replay, and pricing settings.

    Generation and processing-version values become S3 path components. Local
    Spark runs must use a local-* generation. Replay requires a raw/ prefix in
    the configured bucket and an increasing, half-open event-time interval.
    Managed Glue may inject additional options, while local runs reject them.
    """
    parser = argparse.ArgumentParser()
    for name in ("JOB_NAME", "REGION", "BUCKET", "GENERATION", "PROCESSING_VERSION"):
        parser.add_argument(f"--{name}", required=True)
    for name in (
        "STREAM_ARN",
        "REPLAY_PREFIX",
        "REPLAY_FROM",
        "REPLAY_TO",
        "CONTEXT_URL",
        "WORKGROUP_NAME",
        "DATABASE",
    ):
        parser.add_argument(f"--{name}")
    parser.add_argument("--RUN_MODE", choices=("live", "replay"), default="live")
    parser.add_argument("--SOURCE", choices=("spark", "glue"), default="glue")
    parser.add_argument("--FAIL_AFTER_COMMIT_BATCH", type=int, default=-1)
    args, unknown = parser.parse_known_args()
    if args.SOURCE == "spark" and unknown:
        parser.error(f"Unknown local arguments: {unknown}")
    for value in (args.GENERATION, args.PROCESSING_VERSION):
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", value):
            parser.error("Invalid generation or processing version")
    if args.SOURCE == "spark" and not args.GENERATION.startswith("local-"):
        parser.error("Local execution requires a local-* generation")
    if args.RUN_MODE == "live" and not args.STREAM_ARN:
        parser.error("Live mode requires STREAM_ARN")
    if args.RUN_MODE == "replay" and (
        not all((args.REPLAY_PREFIX, args.REPLAY_FROM, args.REPLAY_TO))
        or not args.REPLAY_PREFIX.startswith(f"s3://{args.BUCKET}/raw/")
        or utc(args.REPLAY_FROM) >= utc(args.REPLAY_TO)
    ):
        parser.error(
            "Replay requires a bucket raw/ prefix and an increasing time window"
        )
    warehouse = (args.CONTEXT_URL, args.WORKGROUP_NAME, args.DATABASE)
    if any(warehouse) and not all(warehouse):
        parser.error("Supply CONTEXT_URL, WORKGROUP_NAME and DATABASE together")
    if args.CONTEXT_URL and not args.CONTEXT_URL.startswith("https://"):
        parser.error("CONTEXT_URL must use HTTPS")
    return args


def store(s3, bucket, key, data):
    """Create an immutable S3 object or verify an identical existing object.

    IfNoneMatch prevents overwriting an object during concurrent attempts. An
    HTTP 412 means the key exists, so compare its bytes with the proposed
    content. A mismatch fails the batch; other S3 errors propagate to Spark.
    """
    try:
        s3.put_object(Bucket=bucket, Key=key, Body=data, IfNoneMatch="*")
    except ClientError as exc:
        if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 412:
            raise
        with s3.get_object(Bucket=bucket, Key=key)["Body"] as existing:
            if existing.read() != data:
                raise RuntimeError(f"Immutable object conflict at {key}") from exc


def upload_lines(s3, bucket, prefix, rows):
    """Write canonical JSON lines as a deterministic gzip object and return its URI.

    The object key includes a digest of the ordered rows and gzip mtime is zero,
    making repeated uploads of the same rows byte-identical. Empty collections
    produce no file and return None.
    """
    if not rows:
        return None
    key = f"{prefix}/part-{digest(rows)}.json.gz"
    body = gzip.compress(
        "".join(canonical(row) + "\n" for row in rows).encode(), mtime=0
    )
    store(s3, bucket, key, body)
    return f"s3://{bucket}/{key}"


def prepare(rows, args, session):
    """Validate, optionally enrich, and deduplicate a bounded batch on the driver.

    Rows expose a raw envelope string. Invalid envelopes become quarantine
    records; valid replay records outside the requested window are excluded.
    Pricing references are fetched in groups of at most 100 unique keys. Known
    validation and reference errors are quarantined, while unexpected lookup
    failures and conflicting facts fail the batch for retry.

    Return input count, valid count before deduplication, sorted unique facts,
    sorted quarantine records, and an order-independent digest of selected raw
    inputs. Duplicates contribute to the counts and input digest.
    """
    events, rejects, hashes = [], [], []
    size = 0
    for index, row in enumerate(rows):
        raw = row.raw or ""
        size += len(raw.encode())
        if index >= MAX_BATCH_ROWS or size > MAX_BATCH_BYTES:
            raise RuntimeError(
                "Batch exceeds the dev driver limit; use a smaller input range"
            )
        try:
            event = parse(raw)
        except ValueError as exc:
            rejects.append({"reason_code": str(exc), "raw": raw})
            hashes.append(digest(raw))
            continue
        if args.RUN_MODE == "replay" and not (
            utc(args.REPLAY_FROM) <= utc(event["event_time"]) < utc(args.REPLAY_TO)
        ):
            continue
        events.append((event, raw))
        hashes.append(digest(raw))
    # Resolve each contract version once per batch. An API failure propagates;
    # it must not be converted into a missing-contract quarantine result.
    references = {}
    if args.CONTEXT_URL:
        keys = sorted(
            {(event["tenant_id"], event["contract_version"]) for event, _ in events}
        )
        for index in range(0, len(keys), 100):
            references.update(
                lookup(
                    session, args.REGION, args.CONTEXT_URL, keys[index : index + 100]
                )
            )
    # Deduplicate within this processing version and detect different payloads
    # that claim the same tenant and event identity before writing any files.
    facts = {}
    input_count = len(events) + len(rejects)
    for event, raw in events:
        enriched = {}
        if args.CONTEXT_URL:
            try:
                enriched = price(
                    event, references[(event["tenant_id"], event["contract_version"])]
                )
            except ValueError as exc:
                rejects.append({"reason_code": str(exc), "raw": raw})
                continue
        key = event["tenant_id"], event["event_id"]
        fact = (
            event
            | enriched
            | {
                "processing_version": args.PROCESSING_VERSION,
                "source_hash": digest(event),
            }
        )
        fact["result_hash"] = digest(fact)
        if key in facts and facts[key] != fact:
            raise RuntimeError("Conflicting usage for the same fact key")
        facts[key] = fact
    return (
        input_count,
        input_count - len(rejects),
        [facts[key] for key in sorted(facts)],
        sorted(rejects, key=canonical),
        digest(sorted(hashes)),
    )


def run():
    """Initialize Spark and AWS clients, then execute replay or a streaming query.

    A generation-scoped configuration object prevents accidental reuse with
    different arguments. The streaming callback completes only after staging
    and any configured warehouse commit return successfully. Spark maintains
    its own checkpoint separately under the same generation.
    """
    from pyspark.sql import SparkSession
    from pyspark.sql.functions import col, struct, to_json

    args = arguments()
    spark = SparkSession.builder.appName(args.JOB_NAME).getOrCreate()
    session = boto3.Session(region_name=args.REGION)
    s3 = session.client("s3")
    checkpoint = f"checkpoints/{args.GENERATION}"
    # Persist all configuration that defines the generation. Exclude the
    # failure-injection switch so the same generation can resume after a test.
    config = vars(args).copy()
    del config["FAIL_AFTER_COMMIT_BATCH"]
    store(
        s3,
        args.BUCKET,
        f"{checkpoint}/pageledger-config.json",
        canonical(config).encode(),
    )

    def process(frame, batch):
        """Process one Spark batch, publish its manifests, and optionally commit it.

        The ready manifest records counts, object URIs, and the raw input hash.
        A separate Redshift COPY manifest is created only when there are facts
        and warehouse settings are enabled. Repeating the callback compares
        immutable S3 objects and delegates warehouse retry handling to commit().
        """
        inputs, valid, facts, rejects, source_digest = prepare(
            frame.toLocalIterator(), args, session
        )
        if not inputs:
            return
        prefix = f"staged/{args.GENERATION}/{batch}"
        data = upload_lines(s3, args.BUCKET, prefix, facts)
        rejected = upload_lines(
            s3, args.BUCKET, f"quarantine/{args.GENERATION}/{batch}", rejects
        )
        ready = {
            "batch_id": batch,
            "input_count": inputs,
            "valid_count": valid,
            "rejected_count": len(rejects),
            "unique_count": len(facts),
            "files": [data] if data else [],
            "quarantine_uri": rejected,
            "publish_alerts": False,
            "input_hash": source_digest,
        }
        # Redshift COPY uses its own manifest format, distinct from ready.json.
        copy_uri = ""
        if data and args.WORKGROUP_NAME:
            key = f"{prefix}/copy-{digest(ready)}.json"
            store(
                s3,
                args.BUCKET,
                key,
                canonical({"entries": [{"url": data, "mandatory": True}]}).encode(),
            )
            copy_uri = f"s3://{args.BUCKET}/{key}"
        ready["copy_manifest_uri"] = copy_uri
        store(s3, args.BUCKET, f"{prefix}/ready.json", canonical(ready).encode())
        # Keep this callback open until the Data API reports the commit outcome.
        if args.WORKGROUP_NAME:
            commit(
                session.client("redshift-data"),
                args.WORKGROUP_NAME,
                args.DATABASE,
                {
                    "generation": args.GENERATION,
                    "batch": batch,
                    "uri": copy_uri or "-",
                    "digest": digest(ready),
                    "inputs": inputs,
                    "valid": valid,
                    "rejected": len(rejects),
                    "unique_rows": len(facts),
                },
            )
            if args.FAIL_AFTER_COMMIT_BATCH == batch:
                raise RuntimeError("Injected failure after warehouse commit")

    # Replay scans the selected archive prefix once and lets prepare() apply
    # the event-time filter. Malformed rows cannot be time-filtered and are
    # retained as quarantine records.
    if args.RUN_MODE == "replay":
        data = spark.read.option("recursiveFileLookup", "true").text(args.REPLAY_PREFIX)
        process(data.selectExpr("value AS raw"), 0)
        return

    # The local Spark SQL connector exposes binary data; managed Glue exposes
    # the parsed envelope. Normalize both paths to a single raw string column.
    if args.SOURCE == "spark":
        stream = args.STREAM_ARN.split(":stream/", 1)[1]
        frame = (
            spark.readStream.format("aws-kinesis")
            .option("kinesis.streamName", stream)
            .option("kinesis.region", args.REGION)
            .option(
                "kinesis.endpointUrl", f"https://kinesis.{args.REGION}.amazonaws.com"
            )
            .option("kinesis.startingPosition", "TRIM_HORIZON")
            .option("kinesis.maxFetchRecordsPerShard", "2500")
            .load()
            .selectExpr("CAST(data AS STRING) AS raw")
        )
    else:
        from awsglue.context import GlueContext

        frame = (
            GlueContext(spark.sparkContext)
            .create_data_frame.from_options(
                connection_type="kinesis",
                connection_options={
                    "streamARN": args.STREAM_ARN,
                    "classification": "json",
                    "startingPosition": "TRIM_HORIZON",
                    "inferSchema": "false",
                    "schema": "payload STRING",
                    "maxFetchRecordsPerShard": "2500",
                },
            )
            .select(to_json(struct(col("payload"))).alias("raw"))
        )
    query = (
        frame.writeStream.foreachBatch(process)
        .option("checkpointLocation", f"s3://{args.BUCKET}/{checkpoint}/spark/")
        .trigger(processingTime="30 seconds")
        .start()
    )
    query.awaitTermination()


if __name__ == "__main__":
    run()
