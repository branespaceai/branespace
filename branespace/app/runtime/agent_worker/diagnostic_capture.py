"""Explicit, bounded retention of closed Agent failure diagnostics.

The caller owns the private destination and lifetime. Nothing installs this sink
by default. It never formats a LogRecord, copies exception text, or changes
canonical outcomes; worker details have already crossed the validated IPC edge.
"""

import json
import logging
import os
import re
import stat
import time
from pathlib import Path

_MAX_RECORDS = 128
_MAX_BYTES = 256 * 1024
_MAX_RECORD_BYTES = 8192
_WORKER_LOGGER = "branespace.app.runtime.agent_worker.diagnostics"
_RUN_LOGGER = "branespace.app.services.agents.runs.sequential.preparation.session.diagnostics"
_ROUTING_LOGGER = "branespace.app.server.features.agents.agent_sessions.routing"
_HOST_FIELDS = {"host_sites", "database_errors", "exception_families"}
_SCHEMAS = {
    "worker_host": (
        _WORKER_LOGGER,
        "agent_worker_host_failure stage=execution run=%s "
        "host_sites=%s database_errors=%s worker_operation=%s",
        _HOST_FIELDS | {"run_id", "worker_operation"},
    ),
    "worker": (
        _WORKER_LOGGER,
        "agent_worker_failure run=%s reason=%s exception_families=%s worker_sites=%s",
        {"run_id", "reason", "exception_families", "worker_sites"},
    ),
    "run": (
        _RUN_LOGGER,
        "agent_run_failure turn=%s challenge=%s stage=%s run=%s host_sites=%s database_errors=%s%s",
        _HOST_FIELDS
        | {
            "turn_id",
            "challenge_id",
            "run_id",
            "stage",
            "invocation_id",
            "tool_phase",
            "tool_response_code",
            "memory_failure_reason",
            "worker_operation",
        },
    ),
    "routing": (
        _ROUTING_LOGGER,
        "routing_submission_failure attempt=%s stage=%s host_sites=%s database_errors=%s",
        _HOST_FIELDS | {"attempt_id", "stage"},
    ),
}
_CLOSED_FIELDS = {
    "stage": {
        "roles",
        "submission",
        "context",
        "initial",
        "consumption",
        "execution",
        "initialization",
        "credential_preparation",
        "artifact_approval",
        "memory_recall",
        "reserved",
        "classifying",
        "selected",
        "dispatching",
    },
    "worker_operation": {
        "seal_base",
        "seal_transient",
        "skill_catalog",
        "skill_read",
        "memory_recall",
        "model_inference",
        "computer_execution",
        "image_generation",
        "web_search",
    },
    "reason": {"agent_result_invalid", "worker_failed", "worker_protocol_invalid"},
    "tool_phase": {
        "preparation",
        "provider_admission",
        "provider_call",
        "response_validation",
        "settlement_currentness",
        "settlement",
    },
    "tool_response_code": {
        "succeeded",
        "provider_unavailable",
        "tool_rejected",
        "tool_failed",
        "response_invalid",
        "authorization_required",
        "credential_reflection_blocked",
    },
    "memory_failure_reason": {
        "authority_denied",
        "binding_changed",
        "unavailable",
        "provider_failed",
        "response_invalid",
        "protocol_invalid",
    },
}
_FAMILIES = {
    "ValueError",
    "TypeError",
    "RuntimeError",
    "KeyError",
    "AttributeError",
    "ImportError",
    "AssertionError",
    "OSError",
    "BaseException",
}
_DATABASE_ERRORS = {
    "transaction_outcome_unknown",
    "storage_admission_busy",
    "transaction_scope_invalid",
    "transaction_failed",
    "storage_unavailable",
}
_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_HOST_SITE = re.compile(
    r"(?:app|kernel|data_layer|bootstrap|surfaces|plugin_api)(?:\.[A-Za-z_][A-Za-z_0-9]*)+"
    r":[1-9][0-9]{0,5}"
)
_WORKER_SITE = re.compile(r"(?:core|plugin)\[(?:0|[1-9][0-9]*)\]:(?:[1-9][0-9]{0,5}|1000000)")


def _safe_field(name, value):
    if name.endswith("_id"):
        return value if type(value) is str and _UUID.fullmatch(value) else None
    if type(value) is not str or len(value) > 4096:
        return "unavailable"
    if name in _CLOSED_FIELDS:
        return value if value in _CLOSED_FIELDS[name] else "unavailable"
    items = value.split(",")
    if not 0 < len(items) <= (8 if name in {"exception_families", "database_errors"} else 16):
        return "unavailable"
    if name == "exception_families":
        valid = all(item in _FAMILIES for item in items)
    elif name == "database_errors":
        valid = all(item in _DATABASE_ERRORS for item in items)
    else:
        pattern = _HOST_SITE if name == "host_sites" else _WORKER_SITE
        valid = all(len(item) <= 256 and pattern.fullmatch(item) for item in items)
    return value if valid else "unavailable"


def failure_diagnostic_extra(event, **fields):
    """Closed primitive metadata only; raw logging arguments are never retained."""
    if type(event) is not str or event not in _SCHEMAS or fields.keys() != _SCHEMAS[event][2]:
        return {}
    return {
        "agent_failure": {"event": event}
        | {key: _safe_field(key, value) for key, value in fields.items()}
    }


class AgentFailureCapture(logging.Handler):
    """An explicitly owned private sink, bounded to 128 records and 256 KiB."""

    def __init__(self, path: Path):
        super().__init__(level=logging.WARNING)
        self._descriptor = None
        self._loggers = ()
        self._records = self._bytes = 0
        self._saturated = self._failed = False
        if not path.is_absolute():
            raise ValueError("Diagnostic capture requires an explicit absolute path.")
        loggers = tuple(
            logging.getLogger(name)
            for name in dict.fromkeys(schema[0] for schema in _SCHEMAS.values())
        )
        if any(not logger.isEnabledFor(logging.WARNING) for logger in loggers):
            raise RuntimeError("Agent diagnostic logging is disabled.")
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        self._descriptor = descriptor
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("Diagnostic capture requires a new regular file.")
            self._loggers = loggers
            for logger in loggers:
                logger.addHandler(self)
        except BaseException:
            self.close()
            raise

    def emit(self, record):
        if self._descriptor is None or self._saturated or self._failed:
            return
        try:
            payload = record.__dict__.get("agent_failure")
            if type(payload) is not dict:
                return
            event = payload.get("event")
            if type(event) is not str or event not in _SCHEMAS:
                return
            logger, template, fields = _SCHEMAS[event]
            if record.name != logger or type(record.msg) is not str or record.msg != template:
                return
            if payload.keys() != fields | {"event"}:
                return
            safe = failure_diagnostic_extra(event, **{key: payload[key] for key in fields})[
                "agent_failure"
            ]
            row = {"schema_version": 1, "pid": os.getpid(), "observed_ns": time.time_ns()} | safe
            encoded = (json.dumps(row, separators=(",", ":")) + "\n").encode("ascii")
            if (
                len(encoded) > _MAX_RECORD_BYTES
                or self._records >= _MAX_RECORDS
                or self._bytes + len(encoded) > _MAX_BYTES
            ):
                self._saturated = True
                return
            while encoded:
                size = os.write(self._descriptor, encoded)
                if size <= 0:
                    raise OSError("Diagnostic capture write did not progress.")
                self._bytes += size
                encoded = encoded[size:]
            self._records += 1
        except BaseException:
            # This is evidence, never authority to replace the original result.
            self._failed = True

    def snapshot(self):
        with self.lock:
            return dict(
                records=self._records,
                bytes=self._bytes,
                saturated=self._saturated,
                failed=self._failed,
                closed=self._descriptor is None,
            )

    def close(self):
        with self.lock:
            retained = []
            for logger in self._loggers:
                try:
                    logger.removeHandler(self)
                except BaseException:
                    self._failed = True
                    retained.append(logger)
            self._loggers = tuple(retained)
            descriptor, self._descriptor = self._descriptor, None
            if descriptor is not None:
                try:
                    os.close(descriptor)
                except OSError:
                    self._failed = True
            super().close()
