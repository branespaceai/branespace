from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LocalHttpSecretCommandResult:
    command_name: str
    command_origin: str
    result_state: str
    result_reason: str
    idempotency_state: str | None
    idempotency_reason: str | None
    idempotency_record_state: str | None
    idempotency_failure_category: str | None
    idempotency_failure_reason: str | None
    secret: object | None
    onboarding: object | None = None
    default_credential: object | None = None
