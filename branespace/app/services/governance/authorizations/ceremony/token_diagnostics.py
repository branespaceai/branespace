"""Content-free token failure observations; never settlement or retry authority."""

import logging
import time
from contextlib import suppress
from uuid import UUID

_LOGGER = logging.getLogger(__name__)
_PHASES = frozenset(
    {
        "reservation",
        "provider_call",
        "response_validation",
        "effect_trace",
        "candidate_write",
        "candidate_custody",
        "candidate_validation",
        "publication",
        "pending_cleanup",
        "settlement",
    }
)


def report_token_failure(*, kind, operation, phase, started, deadline, error):
    """Log only a validated operation id, fixed phase/family, and local timing."""
    with suppress(Exception):
        if kind not in ("exchange", "refresh") or phase not in _PHASES:
            return
        identity = None if operation is None else operation.payload["operation_id"]
        if identity is not None and (type(identity) is not str or str(UUID(identity)) != identity):
            return
        now = time.monotonic()
        family = next(
            kind.__name__
            for kind in (TimeoutError, OSError, ValueError, TypeError, RuntimeError, Exception)
            if isinstance(error, kind)
        )
        _LOGGER.warning(
            "oauth_%s_failure operation=%s phase=%s elapsed_seconds=%.3f "
            "deadline_elapsed=%s exception_family=%s",
            kind,
            identity,
            phase,
            max(0.0, now - started),
            deadline is not None and now >= deadline,
            family,
        )
