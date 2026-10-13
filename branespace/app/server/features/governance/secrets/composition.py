from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from branespace.app.server.features.governance.connections.composition import (
    connection_record_projection_from_result,
)
from branespace.app.services.agents.sequential_presets.storage import SequentialProfileStorage
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.governance.connections import (
    CONNECTION_ONBOARD_COMMAND,
    DEFAULT_CONNECTION_CREDENTIAL_CONFIGURE_COMMAND,
    ConnectionCommandError,
    ConnectionOnboardingResult,
    DefaultConnectionCredentialConfigureResult,
    DefaultConnectionCredentialError,
    DefaultConnectionCredentialUnavailable,
    inspect_default_connection_credential,
)
from branespace.app.services.governance.local_access.http_secrets import (
    LocalHttpSecretCommandResult,
    configure_default_connection_credential_from_local_http,
    delete_secret_from_local_http,
    onboard_connection_from_local_http,
    store_secret_from_local_http,
    update_secret_from_local_http,
)
from branespace.app.services.governance.secrets import SecretCommandError, SecretCommandResult
from branespace.app.services.governance.secrets.commands import (
    SecretMetadataUnavailable,
    SecretStoragePreconditionUnavailable,
)
from branespace.app.services.onboarding.runtime_reconciliation import (
    reconcile_standard_sequential_preset_resource_state,
)
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.surfaces.http.features.governance.secrets.contracts import (
    DEFAULT_CONNECTION_CREDENTIAL_COMMAND_SCHEMA_VERSION,
    DEFAULT_CONNECTION_CREDENTIAL_SCHEMA_VERSION,
    ConnectionOnboardingCommandProjection,
    DefaultConnectionCredentialCommandProjection,
    DefaultConnectionCredentialStatusProjection,
    ManagedProfileReconciliationState,
    SecretCommandProjection,
    SecretCommandRejected,
    SecretCommandUnavailable,
)


class AppSecretCommand:
    def __init__(
        self,
        *,
        app_home: Path | None,
        storage_provider: ConversationStorageProvider,
        plugin_source_roots: Iterable[Path],
        mounted_runtime: MountedPluginRuntime | None = None,
        vault: SecretVault | None = None,
        profile_storage_context: SequentialProfileStorage | None = None,
    ) -> None:
        if storage_provider is None:
            raise TypeError("HTTP commands require a storage provider.")
        self._storage_provider = storage_provider
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._mounted_runtime = mounted_runtime
        self._vault = vault
        self._profile_storage_context = (
            SequentialProfileStorage(storage_provider)
            if profile_storage_context is None
            else profile_storage_context
        )

    def inspect_default_connection_credential(
        self,
        *,
        connection_type_id: str,
        requirement_name: str,
    ) -> DefaultConnectionCredentialStatusProjection:
        try:
            result = inspect_default_connection_credential(
                storage_provider=self._storage_provider,
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                connection_type_id=connection_type_id,
                requirement_name=requirement_name,
                vault=self._secret_vault(),
            )
        except DefaultConnectionCredentialUnavailable:
            raise SecretCommandUnavailable(
                "Default connection credential service is unavailable."
            ) from None
        except DefaultConnectionCredentialError as exc:
            raise SecretCommandRejected(str(exc)) from None
        return DefaultConnectionCredentialStatusProjection(
            schema_version=DEFAULT_CONNECTION_CREDENTIAL_SCHEMA_VERSION,
            connection_type_id=result.connection_type_id,
            requirement_name=result.requirement_name,
            configured=result.configured,
        )

    def configure_default_connection_credential(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        connection_type_id: str,
        requirement_name: str,
        secret_value: str,
    ) -> DefaultConnectionCredentialCommandProjection:
        vault = self._secret_vault()
        try:
            result = configure_default_connection_credential_from_local_http(
                storage_provider=self._storage_provider,
                home=self._app_home,
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
                plugin_source_roots=self._plugin_source_roots,
                connection_type_id=connection_type_id,
                requirement_name=requirement_name,
                secret_value=secret_value,
                vault=vault,
            )
        except DefaultConnectionCredentialUnavailable:
            raise SecretCommandUnavailable(
                "Default connection credential service is unavailable."
            ) from None
        except DefaultConnectionCredentialError as exc:
            raise SecretCommandRejected(str(exc)) from None
        managed_profile_reconciliation = None
        if (
            result.result_state == "completed"
            and isinstance(
                result.default_credential,
                DefaultConnectionCredentialConfigureResult,
            )
            and result.default_credential.configured
        ):
            managed_profile_reconciliation = self._reconcile_managed_profile(
                vault=vault,
            )
        projection = secret_command_projection_from_result(
            result,
            managed_profile_reconciliation=managed_profile_reconciliation,
        )
        return require_default_connection_credential_command_projection(projection)

    def _reconcile_managed_profile(
        self,
        *,
        vault: SecretVault,
    ) -> ManagedProfileReconciliationState:
        mounted_runtime = self._mounted_runtime
        if mounted_runtime is None:
            return "not_applicable"
        try:
            state = reconcile_standard_sequential_preset_resource_state(
                storage_context=self._profile_storage_context,
                home=self._app_home,
                mounted_runtime=mounted_runtime,
                plugin_source_roots=self._plugin_source_roots,
                vault=vault,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )
        except Exception:
            return "required"
        if state == "changed":
            return "completed"
        if state in {"current", "not_managed"}:
            return "not_applicable"
        return "required"

    def _secret_vault(self) -> SecretVault:
        return self._vault if self._vault is not None else default_secret_vault_registry()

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
                vault=self._secret_vault(),
                storage_provider=self._storage_provider,
                home=self._app_home,
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
                secret_ref=secret_ref,
                secret_value=secret_value,
            )
        except SecretMetadataUnavailable, SecretStoragePreconditionUnavailable:
            raise SecretCommandUnavailable("Secret service is unavailable.") from None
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
                vault=self._secret_vault(),
                storage_provider=self._storage_provider,
                home=self._app_home,
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
                secret_ref=secret_ref,
                secret_value=secret_value,
            )
        except SecretMetadataUnavailable, SecretStoragePreconditionUnavailable:
            raise SecretCommandUnavailable("Secret service is unavailable.") from None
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
                vault=self._secret_vault(),
                storage_provider=self._storage_provider,
                home=self._app_home,
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
                secret_ref=secret_ref,
            )
        except SecretMetadataUnavailable, SecretStoragePreconditionUnavailable:
            raise SecretCommandUnavailable("Secret service is unavailable.") from None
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
                vault=self._secret_vault(),
                storage_provider=self._storage_provider,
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
        except SecretMetadataUnavailable, SecretStoragePreconditionUnavailable:
            raise SecretCommandUnavailable("Secret service is unavailable.") from None
        except (ConnectionCommandError, SecretCommandError) as exc:
            raise SecretCommandRejected(str(exc)) from None
        projection = secret_command_projection_from_result(result)
        return require_connection_onboarding_command_projection(projection)


def secret_command_projection_from_result(
    result: LocalHttpSecretCommandResult,
    *,
    managed_profile_reconciliation: ManagedProfileReconciliationState | None = None,
) -> (
    SecretCommandProjection
    | ConnectionOnboardingCommandProjection
    | DefaultConnectionCredentialCommandProjection
):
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

    if result.command_name == DEFAULT_CONNECTION_CREDENTIAL_CONFIGURE_COMMAND:
        credential = (
            result.default_credential
            if isinstance(
                result.default_credential,
                DefaultConnectionCredentialConfigureResult,
            )
            else None
        )
        return DefaultConnectionCredentialCommandProjection(
            schema_version=DEFAULT_CONNECTION_CREDENTIAL_COMMAND_SCHEMA_VERSION,
            command_name=result.command_name,
            command_origin=result.command_origin,
            result_state=result.result_state,
            result_reason=result.result_reason,
            idempotency_state=result.idempotency_state,
            idempotency_reason=result.idempotency_reason,
            idempotency_record_state=result.idempotency_record_state,
            idempotency_failure_category=result.idempotency_failure_category,
            idempotency_failure_reason=result.idempotency_failure_reason,
            connection_type_id=(credential.connection_type_id if credential is not None else None),
            requirement_name=(credential.requirement_name if credential is not None else None),
            configured=credential.configured if credential is not None else None,
            operation=credential.operation if credential is not None else None,
            managed_profile_reconciliation=managed_profile_reconciliation,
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
    projection: (
        SecretCommandProjection
        | ConnectionOnboardingCommandProjection
        | DefaultConnectionCredentialCommandProjection
    ),
) -> SecretCommandProjection:
    if not isinstance(projection, SecretCommandProjection):
        raise TypeError("expected secret command projection.")
    return projection


def require_connection_onboarding_command_projection(
    projection: (
        SecretCommandProjection
        | ConnectionOnboardingCommandProjection
        | DefaultConnectionCredentialCommandProjection
    ),
) -> ConnectionOnboardingCommandProjection:
    if not isinstance(projection, ConnectionOnboardingCommandProjection):
        raise TypeError("expected connection onboarding command projection.")
    return projection


def require_default_connection_credential_command_projection(
    projection: (
        SecretCommandProjection
        | ConnectionOnboardingCommandProjection
        | DefaultConnectionCredentialCommandProjection
    ),
) -> DefaultConnectionCredentialCommandProjection:
    if not isinstance(projection, DefaultConnectionCredentialCommandProjection):
        raise TypeError("expected default connection credential command projection.")
    return projection
