"""Read-only durable preflight for ADR-123 HTTP start idempotency.

This boundary authenticates the request packet against one durable challenge
snapshot and derives only the content-free idempotency input.  It never proves
live owner custody and therefore cannot authorize challenge mutation or worker
launch.  A fresh reservation must independently obtain the exact owner-bound
preflight before any effect.
"""

from __future__ import annotations

from typing import Protocol

from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpStartCommand,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpStartIdempotencyInput,
)


class SequentialHttpStartDurablePreflightReader(Protocol):
    """Authenticate one packet/durable snapshot without consulting an owner."""

    def preflight_start(
        self,
        command: SequentialHttpStartCommand,
        *,
        verified_authority_scope: str,
        idempotency_key: str,
    ) -> SequentialHttpStartIdempotencyInput: ...


def revalidate_sequential_http_start_durable_preflight(
    value: object,
    *,
    command: SequentialHttpStartCommand,
    verified_authority_scope: str,
) -> SequentialHttpStartIdempotencyInput:
    """Require an exact content-free result correlated to packet and authority."""

    if (
        type(command) is not SequentialHttpStartCommand
        or type(verified_authority_scope) is not str
        or type(value) is not SequentialHttpStartIdempotencyInput
    ):
        raise ValueError("sequential HTTP durable start preflight is unavailable.")
    try:
        command.__post_init__()
        exact = SequentialHttpStartIdempotencyInput(value.payload)
    except (TypeError, ValueError) as exc:
        raise ValueError("sequential HTTP durable start preflight is unavailable.") from exc
    if (
        exact != value
        or value.challenge_id != command.challenge_packet.challenge_id
        or value.authority_scope != verified_authority_scope
    ):
        raise ValueError("sequential HTTP durable start preflight is unavailable.")
    return value


__all__ = (
    "SequentialHttpStartDurablePreflightReader",
    "revalidate_sequential_http_start_durable_preflight",
)
