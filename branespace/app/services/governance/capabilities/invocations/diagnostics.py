"""Bounded, content-free diagnostics for provider invocation failures."""

import logging
from contextlib import suppress
from uuid import UUID

from branespace.kernel.domain.capabilities.provider_failures import (
    provider_failure_code_or_none,
)

_LOGGER = logging.getLogger(__name__)
_PHASES = frozenset(
    {
        "context_setup",
        "provider_handler",
        "context_cleanup",
        "provider_result",
        "activity_validation",
        "activity_release",
        "model_membrane",
        "model_authority",
        "model_response",
        "pre_handler",
        "operation_authority",
    }
)
_OUTCOMES = frozenset(
    {"provider_failed", "outcome_unknown", "response_invalid", "unavailable", "admission_denied"}
)


def report_invocation_failure(*, invocation_id, phase, outcome, code=None, error=None) -> None:
    """Never retain exception messages, tracebacks, request data, or provider identities."""
    with suppress(Exception):
        if type(phase) is not str or phase not in _PHASES:
            return
        if type(outcome) is not str or outcome not in _OUTCOMES:
            return
        correlation = "unavailable"
        if type(invocation_id) is str and len(invocation_id) == 36:
            with suppress(ValueError):
                correlation = str(UUID(invocation_id))
        _LOGGER.warning(
            "provider_invocation_failure invocation=%s phase=%s outcome=%s code=%s",
            correlation,
            phase,
            outcome,
            provider_failure_code_or_none(code) or "unavailable",
        )
        if isinstance(error, Exception):
            from branespace.app.services.relevance.maintenance.diagnostics import failure_evidence

            families, sites, database_errors = failure_evidence(error)
            _LOGGER.warning(
                "provider_invocation_host_failure invocation=%s phase=%s "
                "exception_families=%s host_sites=%s database_errors=%s",
                correlation,
                phase,
                families,
                sites,
                database_errors,
            )
