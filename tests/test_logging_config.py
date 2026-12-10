"""Tests for secret-safe logging helpers."""

from __future__ import annotations

from pathlib import Path

import pytest
from loguru import logger

from energyid_monitor import logging_config


def test_mask_secret_redacts_short_and_long_values() -> None:
    assert logging_config.mask_secret("") == ""
    assert logging_config.mask_secret("abcd") == "[REDACTED]"
    assert logging_config.mask_secret("abcdefgh") == "ab...gh"


def test_mask_token_handles_sas_and_bearer() -> None:
    sas = (
        "SharedAccessSignature "
        "sr=https%3a%2f%2fexample&sig=abcdefghijklmnop&se=123&skn=key"
    )
    masked = logging_config.mask_token(sas)
    assert masked.startswith("SharedAccessSignature ")
    assert "abcdefghijklmnop" not in masked
    assert "..." in masked

    bearer = "Bearer eyJhbGciOiJub25lIn0.e30.signaturetail"
    assert logging_config.mask_token(bearer).startswith("Bearer ")


def test_redact_secrets_replaces_env_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENERGYID_KEY", "LIVEKEY123456")
    monkeypatch.setenv("ENERGYID_SECRET", "LIVESECRETVALUE999")

    text = (
        "config={'provisioning_key': 'LIVEKEY123456', "
        "'provisioning_secret': 'LIVESECRETVALUE999'}"
    )
    redacted = logging_config.redact_secrets(text)
    assert "LIVEKEY123456" not in redacted
    assert "LIVESECRETVALUE999" not in redacted
    assert redacted.count("[REDACTED]") >= 2


def test_redact_secrets_matches_dict_and_header_patterns() -> None:
    text = (
        "headers X-Provisioning-Key: abcdefghijk "
        "X-Provisioning-Secret: zyxwvutsrqp "
        "and {'provisioning_key': 'otherkey999', "
        "'provisioning_secret': 'othersecret888'}"
    )
    redacted = logging_config.redact_secrets(text, secrets=())
    assert "abcdefghijk" not in redacted
    assert "zyxwvutsrqp" not in redacted
    assert "otherkey999" not in redacted
    assert "othersecret888" not in redacted
    assert "[REDACTED]" in redacted


def test_redact_secrets_masks_env_assignments() -> None:
    text = "ENERGYID_KEY=plainkey ENERGYID_SECRET=plainsecret"
    redacted = logging_config.redact_secrets(text, secrets=())
    assert "plainkey" not in redacted
    assert "plainsecret" not in redacted
    assert redacted == "ENERGYID_KEY=[REDACTED] ENERGYID_SECRET=[REDACTED]"


def test_setup_logging_scrubs_credential_values_from_messages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ENERGYID_KEY", "SCRUBMEKEY001")
    monkeypatch.setenv("ENERGYID_SECRET", "SCRUBMESECRET001")
    monkeypatch.setenv("ENERGYID_CONSOLE_LOGGING", "false")
    monkeypatch.setenv("ENERGYID_LOG_LEVEL", "INFO")

    log_file = tmp_path / "energyid-solarbank.log"
    logging_config.setup_logging(log_file=log_file, log_level="INFO")

    logger.info(
        "oops {'provisioning_key': 'SCRUBMEKEY001', "
        "'provisioning_secret': 'SCRUBMESECRET001'}"
    )
    logger.complete()

    contents = log_file.read_text()
    assert "SCRUBMEKEY001" not in contents
    assert "SCRUBMESECRET001" not in contents
    assert "[REDACTED]" in contents


def test_logger_exception_does_not_dump_credential_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """diagnose=False must keep ProvisioningConfig locals out of logged tracebacks."""
    secret_key = "EXPOSEKEYSHOULDNOTAPPEAR"
    secret_value = "EXPOSESECRETSHOULDNOTAPPEAR"
    monkeypatch.setenv("ENERGYID_KEY", secret_key)
    monkeypatch.setenv("ENERGYID_SECRET", secret_value)
    monkeypatch.setenv("ENERGYID_CONSOLE_LOGGING", "false")

    log_file = tmp_path / "energyid-solarbank-exc.log"
    logging_config.setup_logging(log_file=log_file, log_level="INFO")

    config = {
        "provisioning_key": secret_key,
        "provisioning_secret": secret_value,
        "device_id": "device-1",
    }

    def boom() -> None:
        raise ValueError("simulated failure")

    try:
        boom()
    except ValueError:
        # Same pattern as energyid.main: exception while config is in frame locals
        _ = config
        logger.exception("EnergyID flow failed")

    logger.complete()
    contents = log_file.read_text()
    assert "EnergyID flow failed" in contents
    assert secret_key not in contents
    assert secret_value not in contents
    # Loguru diagnose dumps locals with box-drawing markers (│ / └); keep those off
    assert "└" not in contents
    assert "│" not in contents
