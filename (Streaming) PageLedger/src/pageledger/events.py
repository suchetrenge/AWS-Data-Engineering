"""Usage event validation and canonical encoding."""

import hashlib
import json
import re
from datetime import UTC, datetime


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def utc(value):
    if not isinstance(value, str) or "T" not in value:
        raise ValueError("Expected an RFC3339 timestamp")
    date = datetime.fromisoformat(value)
    if date.tzinfo is None:
        raise ValueError("Expected a timezone")
    return date.astimezone(UTC)


def parse(raw):
    try:
        wrapper = json.loads(raw)
        event = json.loads(wrapper["payload"])
    except (ValueError, TypeError, KeyError) as exc:
        raise ValueError("INVALID_JSON") from exc
    widths = {
        "tenant_id": 128,
        "request_id": 256,
        "service": 128,
        "contract_version": 128,
        "event_id": 64,
    }
    if not isinstance(event, dict) or any(
        not isinstance(event.get(key), str)
        or not event[key].strip()
        or len(event[key].encode()) > width
        for key, width in widths.items()
    ):
        raise ValueError("INVALID_EVENT")
    if not re.fullmatch("[0-9a-f]{64}", event["event_id"]):
        raise ValueError("INVALID_EVENT")
    if event.get("outcome") not in ("SUCCESS", "FAILED"):
        raise ValueError("OUTCOME_INVALID")
    pages = event.get("pages_processed")
    if type(pages) is not int or not 0 <= pages <= 1_000_000:
        raise ValueError("INVALID_EVENT")
    try:
        event_time = utc(event.get("event_time"))
    except ValueError as exc:
        raise ValueError("INVALID_EVENT_TIME") from exc
    return {key: event[key] for key in widths} | {
        "event_time": event_time.isoformat(),
        "outcome": event["outcome"],
        "pages_processed": pages,
    }
