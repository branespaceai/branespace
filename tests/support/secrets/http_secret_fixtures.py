"""Sanitized HTTP secret projections, request bodies and command/vault test doubles."""

from __future__ import annotations

from typing import Any

from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.secrets import (
    SECRET_DELETED_EVENT_TYPE,
    SECRET_STORED_EVENT_TYPE,
    SECRET_UPDATED_EVENT_TYPE,
    SecretRef,
)
from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
)
from branespace.kernel.ports.substrate.secrets import SecretBackendUnavailable
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.governance.secrets.contracts import (
    ConnectionOnboardingCommandProjection,
    DefaultConnectionCredentialCommandProjection,
    DefaultConnectionCredentialStatusProjection,
    SecretCommandProjection,
)
from tests.support.connections.fixtures import (
    OPENAI_CONNECTION_TYPE_ID,
    connection_record_projection,
)
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService
from tests.support.secrets.local_http import RecordingSecretVault

AUTHORIZATION = {"Authorization": "Bearer local-secret"}


IDEMPOTENCY = {"Idempotency-Key": "request-1"}


DEFAULT_VERIFIER = object()


def valid_secret_store_body() -> dict[str, str]:
    return {
        "secret_ref": "os:shared.openai",
        "secret_value": "raw-secret-sentinel",
    }


def valid_connection_onboard_body() -> dict[str, object]:
    return {
        "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
        "display_name": "OpenAI",
        "settings": {},
        "secret_values": {"api_key": "raw-secret-sentinel"},
        "explicit_secret_refs": {},
        "set_default": True,
    }


def secret_command_projection(
    *,
    result_state: str = "completed",
    secret_ref: str | None = "os:shared.openai",
    event_type: str | None = SECRET_STORED_EVENT_TYPE,
) -> SecretCommandProjection:
    return SecretCommandProjection(
        command_name="kernel.secrets.store",
        command_origin="local.http",
        result_state=result_state,
        result_reason="secret command completed.",
        idempotency_state="reserved",
        idempotency_reason="reserved idempotency key.",
        idempotency_record_state="completed",
        idempotency_failure_category=None,
        idempotency_failure_reason=None,
        secret_ref=secret_ref,
        namespace="os" if secret_ref is not None else None,
        event_type=event_type if result_state == "completed" else None,
    )


def onboarding_command_projection(
    *,
    result_state: str = "completed",
) -> ConnectionOnboardingCommandProjection:
    return ConnectionOnboardingCommandProjection(
        command_name="kernel.connections.onboard",
        command_origin="local.http",
        result_state=result_state,
        result_reason="connection onboarding completed.",
        idempotency_state="reserved",
        idempotency_reason="reserved idempotency key.",
        idempotency_record_state="completed",
        idempotency_failure_category=None,
        idempotency_failure_reason=None,
        event_type=CONNECTION_CREATED_EVENT_TYPE if result_state == "completed" else None,
        secret_event_types=(SECRET_STORED_EVENT_TYPE,),
        default_set=True,
        already_disabled=False,
        already_deleted=False,
        connection=(
            connection_record_projection(
                settings={},
                secret_refs={"api_key": "os:conn_0123456789abcdef0123456789abcdef.api_key"},
            )
            if result_state == "completed"
            else None
        ),
    )


def default_credential_status_projection() -> DefaultConnectionCredentialStatusProjection:
    return DefaultConnectionCredentialStatusProjection(
        schema_version=1,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        requirement_name="api_key",
        configured=True,
    )


def default_credential_command_projection(
    *,
    result_state: str = "completed",
) -> DefaultConnectionCredentialCommandProjection:
    completed = result_state == "completed"
    return DefaultConnectionCredentialCommandProjection(
        schema_version=2,
        command_name="kernel.connections.default_credential.configure",
        command_origin="local.http",
        result_state=result_state,
        result_reason=(
            "default connection credential command completed."
            if completed
            else "default connection credential outcome is unknown."
        ),
        idempotency_state="reserved" if completed else "duplicate_in_progress",
        idempotency_reason="reserved idempotency key.",
        idempotency_record_state="completed" if completed else "in_progress",
        idempotency_failure_category=None,
        idempotency_failure_reason=None,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID if completed else None,
        requirement_name="api_key" if completed else None,
        configured=True if completed else None,
        operation="created" if completed else None,
        managed_profile_reconciliation="not_applicable" if completed else None,
    )


def create_secret_route_app(
    *,
    command: object | None,
    verifier: object | None = DEFAULT_VERIFIER,
) -> object:
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=(
                FakeAuthorityVerifier() if verifier is DEFAULT_VERIFIER else verifier
            ),
            secret_command=command,
        )
    )


class FakeSecretCommand:
    def __init__(
        self,
        *,
        store_projection: SecretCommandProjection | None = None,
        default_credential_projection: DefaultConnectionCredentialCommandProjection | None = None,
    ) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.store_projection = store_projection
        self.default_credential_projection = default_credential_projection

    def inspect_default_connection_credential(
        self, **kwargs: Any
    ) -> DefaultConnectionCredentialStatusProjection:
        self.calls.append(("inspect_default_connection_credential", dict(kwargs)))
        return default_credential_status_projection()

    def configure_default_connection_credential(
        self, **kwargs: Any
    ) -> DefaultConnectionCredentialCommandProjection:
        self.calls.append(("configure_default_connection_credential", dict(kwargs)))
        return self.default_credential_projection or default_credential_command_projection()

    def store(self, **kwargs: Any) -> SecretCommandProjection:
        self.calls.append(("store", dict(kwargs)))
        return self.store_projection or secret_command_projection()

    def update(self, **kwargs: Any) -> SecretCommandProjection:
        self.calls.append(("update", dict(kwargs)))
        return secret_command_projection(event_type=SECRET_UPDATED_EVENT_TYPE)

    def delete(self, **kwargs: Any) -> SecretCommandProjection:
        self.calls.append(("delete", dict(kwargs)))
        return secret_command_projection(event_type=SECRET_DELETED_EVENT_TYPE)

    def onboard_connection(self, **kwargs: Any) -> ConnectionOnboardingCommandProjection:
        self.calls.append(("onboard_connection", dict(kwargs)))
        return onboarding_command_projection()


class ToggleUnavailableSecretVault(RecordingSecretVault):
    def __init__(self) -> None:
        super().__init__()
        self.unavailable = False

    def has_secret(self, secret_ref: SecretRef) -> bool:
        if self.unavailable:
            raise SecretBackendUnavailable("private vault detail")
        return super().has_secret(secret_ref)
