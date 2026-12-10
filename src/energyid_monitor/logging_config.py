"""
Logging configuration using loguru.

Configures structured logging with rotation, compression, and retention.
- Log level can be controlled via ENERGYID_LOG_LEVEL environment variable.
- Log file path can be controlled via ENERGYID_LOG_FILE environment variable.
- Console logging can be controlled via ENERGYID_CONSOLE_LOGGING environment variable.
All can be specified in .env file or as environment variables.

Exception diagnostics (variable values) are disabled so provisioning secrets and
tokens never appear in logged tracebacks. Message text is also scrubbed for known
secret env values and common credential patterns.
"""

import os
import re
import sys
from pathlib import Path

from dotenv import load_dotenv
from loguru import logger

from energyid_monitor import common

load_dotenv(override=True)

DEFAULT_LOG_LEVEL = "INFO"
LOG_LEVEL_ENV_VAR = "ENERGYID_LOG_LEVEL"
LOG_FILE_ENV_VAR = "ENERGYID_LOG_FILE"
CONSOLE_LOGGING_ENV_VAR = "ENERGYID_CONSOLE_LOGGING"
DEFAULT_LOG_FILE = "/var/log/energyid-solarbank/energyid-solarbank.log"
FALLBACK_LOG_FILE = (
    Path.home() / ".local" / "log" / "energyid-solarbank" / "energyid-solarbank.log"
)
LOG_RETENTION_DAYS = 30
DEFAULT_CONSOLE_LOGGING = "false"

# Env vars whose values must never appear in log output.
SENSITIVE_ENV_VARS = ("ENERGYID_KEY", "ENERGYID_SECRET")

# Dict-style dumps from exception diagnose / debug reprs, e.g.
# 'provisioning_key': '78U8A6172GEH'
_PROVISIONING_DICT_RE = re.compile(
    r"(['\"]provisioning_(?:key|secret)['\"]\s*:\s*['\"])([^'\"]+)(['\"])",
    re.IGNORECASE,
)
# HTTP header style: X-Provisioning-Key: value
_PROVISIONING_HEADER_RE = re.compile(
    r"(X-Provisioning-(?:Key|Secret)\s*[:=]\s*)(\S+)",
    re.IGNORECASE,
)
# Env-style accidental logs: ENERGYID_KEY=...
_SENSITIVE_ENV_ASSIGN_RE = re.compile(
    r"((?:ENERGYID_KEY|ENERGYID_SECRET)\s*[:=]\s*)(\S+)",
    re.IGNORECASE,
)

_REDACTED = "[REDACTED]"


def mask_token(authorization: str) -> str:
    """
    Mask an EnergyID authorization header value for safe logging.

    EnergyID `/hello` returns a SharedAccessSignature string. Older JWT-style
    values with a `Bearer ` prefix are still accepted for masking.

    Shows first 10 characters and last 4 characters of the credential body.
    """
    if not authorization:
        return ""

    raw = authorization.strip()
    if raw.lower().startswith("bearer "):
        prefix = "Bearer "
        token = raw[7:].strip()
    elif raw.startswith("SharedAccessSignature "):
        prefix = "SharedAccessSignature "
        token = raw.split(" ", 1)[1]
    else:
        prefix = ""
        token = raw

    if len(token) <= 14:
        if len(token) > 4:
            return f"{prefix}{token[:2]}...{token[-2:]}"
        return f"{prefix}[REDACTED]" if prefix else "[REDACTED]"

    return f"{prefix}{token[:10]}...{token[-4:]}"


def mask_secret(
    secret: str, *, visible_prefix: int = 2, visible_suffix: int = 2
) -> str:
    """Mask a short secret (provisioning key/secret) for intentional debug use."""
    if not secret:
        return ""
    if len(secret) <= visible_prefix + visible_suffix + 1:
        return _REDACTED
    return f"{secret[:visible_prefix]}...{secret[-visible_suffix:]}"


def _secrets_from_env() -> tuple[str, ...]:
    """Collect non-empty sensitive env values to scrub from log text."""
    secrets: list[str] = []
    for name in SENSITIVE_ENV_VARS:
        value = os.getenv(name)
        if value is None:
            continue
        stripped = value.strip()
        if stripped:
            secrets.append(stripped)
    # Longest first so partial overlaps redact fully
    secrets.sort(key=len, reverse=True)
    return tuple(secrets)


def redact_secrets(text: str, secrets: tuple[str, ...] | None = None) -> str:
    """Redact provisioning credentials and related patterns from log text."""
    if not text:
        return text

    if secrets is None:
        secrets = _secrets_from_env()

    redacted = text
    for secret in secrets:
        if secret:
            redacted = redacted.replace(secret, _REDACTED)

    redacted = _PROVISIONING_DICT_RE.sub(rf"\1{_REDACTED}\3", redacted)
    redacted = _PROVISIONING_HEADER_RE.sub(rf"\1{_REDACTED}", redacted)
    redacted = _SENSITIVE_ENV_ASSIGN_RE.sub(rf"\1{_REDACTED}", redacted)
    return redacted


def _scrub_record(record: dict) -> bool:
    """Loguru filter: scrub secrets from the message before it is written."""
    record["message"] = redact_secrets(str(record["message"]))
    return True


def get_log_level() -> str:
    """Get log level from environment variable or return default."""
    level = common._require_env(LOG_LEVEL_ENV_VAR, default=DEFAULT_LOG_LEVEL).upper()
    valid_levels = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
    if level not in valid_levels:
        logger.warning(
            f"Invalid log level '{level}', defaulting to {DEFAULT_LOG_LEVEL}"
        )
        return DEFAULT_LOG_LEVEL
    return level


def setup_logging(
    log_file: str | Path | None = None, log_level: str | None = None
) -> None:
    """Configure loguru logger with file rotation, compression, and retention."""
    logger.remove()

    if log_file is None:
        log_file = common._require_env(LOG_FILE_ENV_VAR, default=DEFAULT_LOG_FILE)
    log_file_path = Path(log_file)
    level = log_level or get_log_level()

    try:
        log_file_path.parent.mkdir(parents=True, exist_ok=True)
    except PermissionError:
        fallback_path = FALLBACK_LOG_FILE
        fallback_path.parent.mkdir(parents=True, exist_ok=True)
        print(
            f"Warning: Permission denied creating log directory at {log_file_path.parent}. "
            f"Using fallback location: {fallback_path}",
            file=sys.stderr,
        )
        log_file_path = fallback_path

    log_format = (
        "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | "
        "{name}:{function}:{line} - {message}"
    )

    # diagnose=False: never dump local variable values (would leak ENERGYID_KEY/SECRET
    # from ProvisioningConfig in exception frames). Scrub filter covers message text.
    common_handler_kwargs = {
        "format": log_format,
        "level": level,
        "filter": _scrub_record,
        "backtrace": True,
        "diagnose": False,
    }

    logger.add(
        log_file_path,
        rotation="00:00",
        retention=f"{LOG_RETENTION_DAYS} days",
        compression="gz",
        enqueue=True,
        **common_handler_kwargs,
    )

    console_logging = common._require_env(
        CONSOLE_LOGGING_ENV_VAR, default=DEFAULT_CONSOLE_LOGGING
    ).lower()
    if console_logging in ("true", "1", "yes", "on"):
        logger.add(
            lambda msg: print(msg, end=""),
            colorize=True,
            **common_handler_kwargs,
        )

    logger.info(f"Logging initialized: level={level}, file={log_file_path}")
