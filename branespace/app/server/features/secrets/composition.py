from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from branespace.app.server.features.connections.composition import (
    connection_record_projection_from_result,
)
from branespace.app.services.connections import (
    CONNECTION_ONBOARD_COMMAND,
    ConnectionCommandError,
    ConnectionOnboardingResult,
)
from branespace.app.services.local_access.http_secrets import (
    LocalHttpSecretCommandResult,
    delete_secret_from_local_http,
    onboard_connection_from_local_http,
    store_secret_from_local_http,
    update_secret_from_local_http,
)
from branespace.app.services.secrets import SecretCommandError, SecretCommandResult
from branespace.surfaces.http.features.secrets.contracts import (
    ConnectionOnboardingCommandProjection,
    SecretCommandProjection,
    SecretCommandRejected,
)


class AppSecretCommand:
    def __init__(
        self,
        *,
        app_home: Path | None,
        plugin_source_roots: Iterable[Path],
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)

    def store(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        secret_ref: str,
        secret_value: str,
    ) -> SecretCommandProjection:
        try:
            result = store_secret_from_local_http(
                home=self._app_home,
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
                secret_ref=secret_ref,
                secret_value=secret_value,
            )
        except SecretCommandError as exc:
            raise SecretCommandRejected(str(exc)) from None
        projection = secret_command_projection_from_result(result)
        return require_secret_command_projection(projection)

    def update(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        secret_ref: str,
        secret_value: str,
    ) -> SecretCommandProjection:
        try:
            result = update_secret_from_local_http(
                home=self._app_home,
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
                secret_ref=secret_ref,
                secret_value=secret_value,
            )
        except SecretCommandError as exc:
            raise SecretCommandRejected(str(exc)) from None
        projection = secret_command_projection_from_result(result)
        return require_secret_command_projection(projection)

    def delete(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        secret_ref: str,
    ) -> SecretCommandProjection:
        try:
            result = delete_secret_from_local_http(
                home=self._app_home,
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
                secret_ref=secret_ref,
            )
        except SecretCommandError as exc:
            raise SecretCommandRejected(str(exc)) from None
        projection = secret_command_projection_from_result(result)
        return require_secret_command_projection(projection)

    def onboard_connection(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        connection_type_id: str,
        display_name: str,
        settings: Mapping[str, Any],
        secret_values: Mapping[str, str],
        explicit_secret_refs: Mapping[str, str],
        set_default: bool,
    ) -> ConnectionOnboardingCommandProjection:
        try:
            result = onboard_connection_from_local_http(
                home=self._app_home,
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
                plugin_source_roots=self._plugin_source_roots,
                connection_type_id=connection_type_id,
                display_name=display_name,
                settings=settings,
                secret_values=secret_values,
                explicit_secret_refs=explicit_secret_refs,
                set_default=set_default,
            )
        except (ConnectionCommandError, SecretCommandError) as exc:
            raise SecretCommandRejected(str(exc)) from None
        projection = secret_command_projection_from_result(result)
        return require_connection_onboarding_command_projection(projection)


def secret_command_projection_from_result(
    result: LocalHttpSecretCommandResult,
) -> SecretCommandProjection | ConnectionOnboardingCommandProjection:
    if result.command_name == CONNECTION_ONBOARD_COMMAND:
        onboarding = (
            result.onboarding if isinstance(result.onboarding, ConnectionOnboardingResult) else None
        )
        return ConnectionOnboardingCommandProjection(
            command_name=result.command_name,
            command_origin=result.command_origin,
            result_state=result.result_state,
            result_reason=result.result_reason,
            idempotency_state=result.idempotency_state,
            idempotency_reason=result.idempotency_reason,
            idempotency_record_state=result.idempotency_record_state,
            idempotency_failure_category=result.idempotency_failure_category,
            idempotency_failure_reason=result.idempotency_failure_reason,
            event_type=onboarding.event_type if onboarding is not None else None,
            secret_event_types=(onboarding.secret_event_types if onboarding is not None else ()),
            default_set=onboarding.default_set if onboarding is not None else None,
            already_disabled=(onboarding.already_disabled if onboarding is not None else None),
            already_deleted=(onboarding.already_deleted if onboarding is not None else None),
            connection=(
                connection_record_projection_from_result(onboarding)
                if onboarding is not None
                else None
            ),
        )

    secret = result.secret if isinstance(result.secret, SecretCommandResult) else None
    return SecretCommandProjection(
        command_name=result.command_name,
        command_origin=result.command_origin,
        result_state=result.result_state,
        result_reason=result.result_reason,
        idempotency_state=result.idempotency_state,
        idempotency_reason=result.idempotency_reason,
        idempotency_record_state=result.idempotency_record_state,
        idempotency_failure_category=result.idempotency_failure_category,
        idempotency_failure_reason=result.idempotency_failure_reason,
        secret_ref=secret.secret_ref if secret is not None else None,
        namespace=secret.namespace if secret is not None else None,
        event_type=secret.event_type if secret is not None else None,
    )


def require_secret_command_projection(
    projection: SecretCommandProjection | ConnectionOnboardingCommandProjection,
) -> SecretCommandProjection:
    if not isinstance(projection, SecretCommandProjection):
        raise TypeError("expected secret command projection.")
    return projection


def require_connection_onboarding_command_projection(
    projection: SecretCommandProjection | ConnectionOnboardingCommandProjection,
) -> ConnectionOnboardingCommandProjection:
    if not isinstance(projection, ConnectionOnboardingCommandProjection):
        raise TypeError("expected connection onboarding command projection.")
    return projection
