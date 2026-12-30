"""Insert dev pricing references without replacing existing rows."""

import argparse
import json
from decimal import Decimal
from pathlib import Path

import boto3
from botocore.exceptions import ClientError


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", required=True)
    args = parser.parse_args()
    db = boto3.Session(profile_name=args.profile, region_name="ap-south-1").resource(
        "dynamodb"
    )
    data = json.loads(Path(__file__).with_name("reference-items.json").read_text())
    for suffix, fields, amount in (
        ("rates", ("rate_id",), "rate_per_page"),
        ("contracts", ("tenant_id", "contract_version"), "budget_amount"),
    ):
        table = db.Table(f"pl-dev-{suffix}")
        for row in data[suffix]:
            item = row | {amount: Decimal(row[amount])}
            key = {field: item[field] for field in fields}
            try:
                table.put_item(
                    Item=item,
                    ConditionExpression="attribute_not_exists(#pk)",
                    ExpressionAttributeNames={"#pk": fields[0]},
                )
            except ClientError as exc:
                if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                    raise
                if table.get_item(Key=key, ConsistentRead=True).get("Item") != item:
                    raise RuntimeError(
                        f"Existing immutable reference differs in {table.name}"
                    ) from exc
        print(f"Verified {len(data[suffix])} references in {table.name}")


if __name__ == "__main__":
    main()
