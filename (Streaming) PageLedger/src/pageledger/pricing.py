"""Historical reference lookup and exact decimal pricing."""

import json
import time
from decimal import ROUND_HALF_UP, Decimal
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

from pageledger.events import canonical, utc


def lookup(session, region, url, keys):
    items = [{"tenant_id": tenant, "contract_version": ver} for tenant, ver in keys]
    body = canonical({"keys": items}).encode()
    expected = set(keys)
    for attempt in range(5):
        signed = AWSRequest(
            method="POST",
            url=url,
            data=body,
            headers={"Content-Type": "application/json"},
        )
        SigV4Auth(
            session.get_credentials().get_frozen_credentials(), "execute-api", region
        ).add_auth(signed)
        try:
            with urlopen(
                Request(url, data=body, headers=dict(signed.headers)), timeout=15
            ) as res:
                rows = json.load(res)["results"]
            indexed = {(row["tenant_id"], row["contract_version"]): row for row in rows}
            if indexed.keys() != expected or len(rows) != len(expected):
                raise RuntimeError("Incomplete billing context response")
            return indexed
        except HTTPError as exc:
            if (exc.code != 429 and exc.code < 500) or attempt == 4:
                raise
        except (URLError, TimeoutError):
            if attempt == 4:
                raise
        time.sleep(0.25 * 2**attempt)
    raise RuntimeError("Lookup retries exhausted")


def price(event, reference):
    if "error" in reference:
        if reference["error"] not in ("CONTRACT_NOT_FOUND", "RATE_NOT_FOUND"):
            raise RuntimeError("Unexpected billing context error")
        raise ValueError(reference["error"])
    when = utc(event["event_time"])
    if when < utc(reference["valid_from"]) or (
        reference.get("valid_to") and when >= utc(reference["valid_to"])
    ):
        raise ValueError("CONTRACT_NOT_VALID_AT_EVENT_TIME")
    if event["service"] != reference["service"]:
        raise ValueError("RATE_SERVICE_MISMATCH")
    rate = Decimal(reference["rate_per_page"])
    pages = event["pages_processed"] if event["outcome"] == "SUCCESS" else 0
    amount = (rate * pages).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    return {
        "rate_id": reference["rate_id"],
        "currency": reference["currency"],
        "budget_policy_version": reference["budget_policy_version"],
        "rate_per_page": str(rate),
        "budget_amount": str(reference["budget_amount"]),
        "estimated_charge": str(amount),
        "billing_period": when.date().replace(day=1).isoformat(),
    }
