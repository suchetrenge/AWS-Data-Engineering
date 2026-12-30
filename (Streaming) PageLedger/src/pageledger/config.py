"""Runtime settings loaded from environment variables.

Resource names follow the project convention ``pl-<env>-<name>`` where
``<env>`` is one of ``dev``, ``qa`` or ``prod``. Environment variables can
override individual names for local tests or console experiments.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

VALID_ENVIRONMENTS = ("dev", "qa", "prod")
DEFAULT_REGION = "us-east-1"


def env(name: str, default: str | None = None) -> str:
    """Return a required or defaulted environment variable."""

    value = os.environ.get(name)
    if value is None or value == "":
        if default is None:
            raise RuntimeError(f"Missing required environment variable: {name}")
        return default
    return value


@dataclass(frozen=True)
class Settings:
    """Names and settings shared by handlers and the Glue job."""

    region: str
    environment: str
    stream_name: str
    contracts_table: str
    rates_table: str
    cases_table: str
    workgroup_name: str
    database: str
    alert_queue_url: str | None = None
    budget_topic_arn: str | None = None

    @classmethod
    def from_env(cls) -> Settings:
        environment = env("PL_ENV", "dev")
        if environment not in VALID_ENVIRONMENTS:
            raise RuntimeError(
                f"PL_ENV must be one of {', '.join(VALID_ENVIRONMENTS)}; got {environment!r}"
            )

        prefix = f"pl-{environment}"
        return cls(
            region=env("AWS_REGION", DEFAULT_REGION),
            environment=environment,
            stream_name=env("PL_STREAM_NAME", f"{prefix}-usage-stream"),
            contracts_table=env("PL_CONTRACTS_TABLE", f"{prefix}-contracts"),
            rates_table=env("PL_RATES_TABLE", f"{prefix}-rates"),
            cases_table=env("PL_CASES_TABLE", f"{prefix}-cases"),
            workgroup_name=env("PL_WORKGROUP_NAME", f"{prefix}-workgroup"),
            database=env("PL_DATABASE", "pageledger"),
            alert_queue_url=os.environ.get("PL_ALERT_QUEUE_URL") or None,
            budget_topic_arn=os.environ.get("PL_BUDGET_TOPIC_ARN") or None,
        )
