"""Commit immutable staged batches via the Redshift Data API."""

import time


def commit(client, workgroup, database, values):
    response = client.execute_statement(
        WorkgroupName=workgroup,
        Database=database,
        Sql=(
            "CALL pl.commit_batch(:generation, CAST(:batch AS BIGINT), :uri, :digest, "
            "CAST(:inputs AS INTEGER), CAST(:valid AS INTEGER), "
            "CAST(:rejected AS INTEGER), CAST(:unique_rows AS INTEGER))"
        ),
        Parameters=[
            {"name": key, "value": str(value)} for key, value in values.items()
        ],
    )
    statement = response["Id"]
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        details = client.describe_statement(Id=statement)
        status = details["Status"]
        if status == "FINISHED":
            return
        if status in ("FAILED", "ABORTED"):
            error = details.get("Error", "No error details returned")
            raise RuntimeError(
                f"Warehouse commit {status} (Data API statement {statement}): {error}"
            )
        time.sleep(1)
    client.cancel_statement(Id=statement)
    raise TimeoutError(f"Warehouse commit timed out: {statement}")
