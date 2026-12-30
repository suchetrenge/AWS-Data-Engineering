"""Resolve immutable reference snapshots for an API Gateway proxy request."""

import json
import time

import boto3
from boto3.dynamodb.types import TypeDeserializer
from botocore.exceptions import BotoCoreError, ClientError

from pageledger.config import Settings


def read(client, table, keys):
    request = (
        {
            table: {
                "Keys": [
                    {field: {"S": value} for field, value in key.items()}
                    for key in keys
                ],
                "ConsistentRead": True,
            }
        }
        if keys
        else {}
    )
    items = []
    decode = TypeDeserializer()
    for attempt in range(5):
        if not request:
            return items
        response = client.batch_get_item(RequestItems=request)
        items.extend(
            {name: decode.deserialize(value) for name, value in item.items()}
            for item in response["Responses"].get(table, [])
        )
        request = response.get("UnprocessedKeys", {})
        if request and attempt < 4:
            time.sleep(0.1 * 2**attempt)
    if request:
        raise RuntimeError("Reference read retries exhausted")
    return items


def response(status, body):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body, default=str),
    }


def lambda_handler(event, context):
    try:
        keys = json.loads(event["body"])["keys"]
        if not isinstance(keys, list) or not 1 <= len(keys) <= 100:
            raise ValueError
        identities = list(
            dict.fromkeys((key["tenant_id"], key["contract_version"]) for key in keys)
        )
        if any(
            not isinstance(v, str) or not 0 < len(v.encode()) <= 128
            for key in identities
            for v in key
        ):
            raise ValueError
    except (TypeError, KeyError, ValueError):
        return response(400, {"error": "INVALID_KEYS"})
    config = Settings.from_env()
    client = boto3.client("dynamodb", region_name=config.region)
    try:
        contracts = {
            (row["tenant_id"], row["contract_version"]): row
            for row in read(
                client,
                config.contracts_table,
                [{"tenant_id": t, "contract_version": v} for t, v in identities],
            )
        }
        rates = {
            row["rate_id"]: row
            for row in read(
                client,
                config.rates_table,
                [
                    {"rate_id": rate}
                    for rate in sorted({r["rate_id"] for r in contracts.values()})
                ],
            )
        }
    except (BotoCoreError, ClientError, RuntimeError):
        return response(503, {"error": "REFERENCE_UNAVAILABLE"})
    results = []
    for tenant, version in identities:
        key = {"tenant_id": tenant, "contract_version": version}
        contract = contracts.get((tenant, version))
        if not contract:
            results.append(key | {"error": "CONTRACT_NOT_FOUND"})
        elif contract["rate_id"] not in rates:
            results.append(key | {"error": "RATE_NOT_FOUND"})
        else:
            results.append(contract | rates[contract["rate_id"]])
    return response(200, {"results": results})
