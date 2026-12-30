import os

import pytest

from pageledger.config import Settings, env


def _clear_pl_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith("PL_") or key == "AWS_REGION":
            monkeypatch.delenv(key, raising=False)


def test_env_returns_default_and_rejects_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PL_MISSING", raising=False)
    assert env("PL_MISSING", "fallback") == "fallback"
    with pytest.raises(RuntimeError, match="PL_MISSING"):
        env("PL_MISSING")


def test_settings_default_to_dev_names(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_pl_vars(monkeypatch)
    settings = Settings.from_env()
    assert settings.environment == "dev"
    assert settings.region == "us-east-1"
    assert settings.stream_name == "pl-dev-usage-stream"
    assert settings.contracts_table == "pl-dev-contracts"
    assert settings.rates_table == "pl-dev-rates"
    assert settings.cases_table == "pl-dev-cases"
    assert settings.workgroup_name == "pl-dev-workgroup"
    assert settings.database == "pageledger"
    assert settings.alert_queue_url is None


def test_settings_honour_environment_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_pl_vars(monkeypatch)
    monkeypatch.setenv("PL_ENV", "qa")
    monkeypatch.setenv("AWS_REGION", "ap-south-1")
    monkeypatch.setenv("PL_STREAM_NAME", "custom-stream")
    settings = Settings.from_env()
    assert settings.environment == "qa"
    assert settings.region == "ap-south-1"
    assert settings.stream_name == "custom-stream"
    assert settings.cases_table == "pl-qa-cases"


def test_settings_reject_unknown_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_pl_vars(monkeypatch)
    monkeypatch.setenv("PL_ENV", "staging")
    with pytest.raises(RuntimeError, match="PL_ENV"):
        Settings.from_env()
