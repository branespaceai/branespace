from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    resolve_activated_connection_type_in_session,
)
from branespace.app.services.governance.connections.lifecycle.queries import (
    resolve_global_default_connection_in_session,
)
from branespace.app.services.governance.secrets import (
    SecretCommandError,
    SecretStoragePreconditionUnavailable,
    store_secret,
    update_secret,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.substrate.connections import (
    ConnectionValidationError,
    validate_secret_requirement_name,
)
from branespace.kernel.domain.substrate.secrets import (
    SecretLifecycleValidationError,
    SecretRef,
    SecretRefValidationError,
    SecretValue,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.substrate.secrets import SecretNotFound, SecretVault
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.secrets.service import SecretService

from .commands import ConnectionCommandError
from .contract_resolution import (
    ConnectionContractResolutionError,
    ConnectionContractResolutionUnavailable,
    ResolvedConnectionType,
    validate_connection_settings_against_schema,
)
from .dtos import (
    ConnectionDefaultResolutionResult,
    DefaultConnectionCredentialConfigureResult,
    DefaultConnectionCredentialStatusResult,
)
from .onboarding import READ_ONLY_SECRET_NAMESPACES, onboard_connection

DEFAULT_CONNECTION_CREDENTIAL_CONFIGURE_COMMAND = "kernel.connections.default_credential.configure"
DEFAULT_CONNECTION_CREDENTIAL_ALLOWED_ORIGINS = (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
DEFAULT_CONNECTION_CREDENTIAL_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=DEFAULT_CONNECTION_CREDENTIAL_CONFIGURE_COMMAND,
            allowed_origins=DEFAULT_CONNECTION_CREDENTIAL_ALLOWED_ORIGINS,
        ),
    )
)


class DefaultConnectionCredentialError(RuntimeError):
    """Raised when an exact default-connection credential cannot be managed."""


class DefaultConnectionCredentialUnavailable(DefaultConnectionCredentialError):
    """Raised when credential infrastructure cannot provide a definite result."""


class DefaultConnectionCredentialOutcomeUnknown(DefaultConnectionCredentialError):
    """Raised after a credential effect starts without a provable final outcome."""


@dataclass(frozen=True, slots=True, repr=False)
class _CredentialSnapshot:
    resolved: ResolvedConnectionType
    requirement: str
    default: ConnectionDefaultResolutionResult
    history: CoreHistoryAdmission


def inspect_default_connection_credential(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    connection_type_id: str,
    requirement_name: str,
    vault: SecretVault,
    storage_provider: ConversationStorageProvider,
) -> DefaultConnectionCredentialStatusResult:
    arguments = dict(
        home=home,
        plugin_source_roots=tuple(plugin_source_roots),
        connection_type_id=connection_type_id,
        requirement_name=requirement_name,
        storage_provider=storage_provider,
    )
    snapshot = _credential_snapshot(**arguments)
    default = snapshot.default
    configured = False
    if default.available and default.connection is not None:
        raw_ref = default.connection.secret_refs.get(snapshot.requirement)
        if isinstance(raw_ref, str):
            try:
                configured = SecretService(vault=vault).has_secret(SecretRef.parse(raw_ref))
            except SecretRefValidationError, SecretNotFound:
                configured = False
            except Exception:
                raise DefaultConnectionCredentialUnavailable(
                    "default connection credential status is unavailable."
                ) from None
    _require_same_credential_snapshot(snapshot, arguments)
    return DefaultConnectionCredentialStatusResult(
        connection_type_id=snapshot.resolved.connection_type_id,
        requirement_name=snapshot.requirement,
        configured=configured,
    )


def configure_default_connection_credential(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    connection_type_id: str,
    requirement_name: str,
    secret_value: str,
    command_origin: str | None,
    vault: SecretVault,
    storage_provider: ConversationStorageProvider,
    actor_id: str | None = None,
    expected_history: CoreHistoryAdmission | None = None,
) -> DefaultConnectionCredentialConfigureResult:
    require_default_connection_credential_command_allowed(
        DEFAULT_CONNECTION_CREDENTIAL_CONFIGURE_COMMAND,
        command_origin,
        actor_id,
    )
    normalized_value = _normalize_secret_value(secret_value)
    arguments = dict(
        home=home,
        plugin_source_roots=tuple(plugin_source_roots),
        connection_type_id=connection_type_id,
        requirement_name=requirement_name,
        storage_provider=storage_provider,
    )
    snapshot = _credential_snapshot(**arguments, expected_history=expected_history)
    resolved, requirement, default = snapshot.resolved, snapshot.requirement, snapshot.default
    if not default.available:
        if default.default_connection_id is not None:
            raise DefaultConnectionCredentialError(
                "default connection is unavailable and must be repaired explicitly."
            )
        _require_automatic_connection_creation_supported(
            resolved=resolved, requirement_name=requirement
        )
        try:
            created = onboard_connection(
                home=home,
                storage_provider=storage_provider,
                expected_history=snapshot.history,
                plugin_source_roots=arguments["plugin_source_roots"],
                connection_type_id=resolved.connection_type_id,
                display_name=resolved.display_name or resolved.connection_type_id,
                settings={},
                secret_values={requirement: normalized_value.reveal()},
                explicit_secret_refs={},
                set_default=True,
                _require_default_absent=True,
                command_origin=command_origin,
                actor_id=actor_id,
                vault=vault,
            )
        except SecretStoragePreconditionUnavailable:
            raise DefaultConnectionCredentialUnavailable(
                "default connection credential service is unavailable."
            ) from None
        except ConnectionCommandError, SecretCommandError:
            raise DefaultConnectionCredentialOutcomeUnknown(
                "default connection credential outcome is unknown."
            ) from None
        try:
            current = _credential_snapshot(**arguments, expected_history=snapshot.history)
            if (
                current.resolved != resolved
                or not current.default.available
                or current.default.default_connection_id != created.connection_id
                or current.default.connection.secret_refs != created.secret_refs
            ):
                raise DefaultConnectionCredentialUnavailable("credential selection changed.")
        except Exception:
            raise DefaultConnectionCredentialOutcomeUnknown(
                "default connection credential outcome is unknown."
            ) from None
        operation = "created"
    else:
        if default.connection is None:
            raise DefaultConnectionCredentialError(
                "default connection is unavailable and must be repaired explicitly."
            )
        try:
            secret_ref = SecretRef.parse(default.connection.secret_refs.get(requirement))
        except SecretRefValidationError, TypeError:
            raise DefaultConnectionCredentialError(
                "default connection credential metadata is unavailable."
            ) from None
        if secret_ref.namespace in READ_ONLY_SECRET_NAMESPACES:
            raise DefaultConnectionCredentialError(
                "default connection credential uses a read-only secret source."
            )
        try:
            exists = SecretService(vault=vault).has_secret(secret_ref)
        except Exception:
            raise DefaultConnectionCredentialUnavailable(
                "default connection credential service is unavailable."
            ) from None
        _require_same_credential_snapshot(snapshot, arguments)
        mutate = update_secret if exists else store_secret
        try:
            mutate(
                home=home,
                secret_ref=str(secret_ref),
                secret_value=normalized_value,
                command_origin=command_origin,
                vault=vault,
                actor_id=actor_id,
                storage_provider=storage_provider,
                expected_history=snapshot.history,
            )
        except SecretStoragePreconditionUnavailable:
            raise DefaultConnectionCredentialUnavailable(
                "default connection credential service is unavailable."
            ) from None
        except SecretCommandError:
            raise DefaultConnectionCredentialOutcomeUnknown(
                "default connection credential outcome is unknown."
            ) from None
        try:
            _require_same_credential_snapshot(snapshot, arguments)
        except Exception:
            raise DefaultConnectionCredentialOutcomeUnknown(
                "default connection credential outcome is unknown."
            ) from None
        operation = "rotated" if exists else "created"
    return DefaultConnectionCredentialConfigureResult(
        connection_type_id=resolved.connection_type_id,
        requirement_name=requirement,
        configured=True,
        operation=operation,
    )


def _require_same_credential_snapshot(snapshot, arguments):
    current = _credential_snapshot(**arguments, expected_history=snapshot.history)
    if current != snapshot:
        raise DefaultConnectionCredentialUnavailable(
            "default connection credential selection changed."
        )


def _credential_snapshot(
    *,
    home,
    plugin_source_roots,
    connection_type_id,
    requirement_name,
    storage_provider,
    expected_history=None,
):
    if storage_provider is None:
        raise TypeError("default credential commands require a storage provider.")
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            history = (
                session.history.current()
                if expected_history is None
                else session.history.require_current(expected_history)
            )
            resolved, requirement = _resolve_required_credential_contract(
                app_home=resolve_home(home),
                plugin_source_roots=plugin_source_roots,
                connection_type_id=connection_type_id,
                requirement_name=requirement_name,
                storage_session=session,
            )
            default = resolve_global_default_connection_in_session(
                home=home,
                plugin_source_roots=plugin_source_roots,
                connection_type_id=resolved.connection_type_id,
                _resolved_connection_type=resolved,
                storage_session=session,
            )
        return _CredentialSnapshot(resolved, requirement, default, history)
    except DefaultConnectionCredentialError:
        raise
    except Exception:
        raise DefaultConnectionCredentialUnavailable(
            "default connection credential service is unavailable."
        ) from None


def require_default_connection_credential_command_allowed(
    command_name: str,
    command_origin: str | None,
    actor_id: str | None,
) -> None:
    origin = command_origin if command_origin is not None else "<missing>"
    try:
        DEFAULT_CONNECTION_CREDENTIAL_COMMAND_POLICY.require_allowed(
            CommandRequest(
                command_name=command_name,
                origin=origin,
                actor_id=actor_id,
            )
        )
    except CommandValidationError, CommandPolicyDenied:
        raise DefaultConnectionCredentialError(
            "default connection credential command is not allowed from this origin."
        ) from None


def resolve_default_connection_credential_contract(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    connection_type_id: str,
    requirement_name: str,
    storage_provider: ConversationStorageProvider,
) -> tuple[ResolvedConnectionType, str]:
    """Resolve the exact activated type and its declared required credential."""
    if storage_provider is None:
        raise TypeError("default credential commands require a storage provider.")
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            return _resolve_required_credential_contract(
                app_home=resolve_home(home),
                plugin_source_roots=plugin_source_roots,
                connection_type_id=connection_type_id,
                requirement_name=requirement_name,
                storage_session=session,
            )
    except DefaultConnectionCredentialError:
        raise
    except Exception:
        raise DefaultConnectionCredentialUnavailable(
            "default connection credential service is unavailable."
        ) from None


def _resolve_required_credential_contract(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    connection_type_id: str,
    requirement_name: str,
    storage_session,
) -> tuple[ResolvedConnectionType, str]:
    try:
        resolved = resolve_activated_connection_type_in_session(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            connection_type_id=connection_type_id,
            storage_session=storage_session,
        )
        normalized_requirement = validate_secret_requirement_name(requirement_name)
    except ConnectionContractResolutionUnavailable:
        raise DefaultConnectionCredentialUnavailable(
            "default connection credential service is unavailable."
        ) from None
    except ConnectionContractResolutionError, ConnectionValidationError:
        raise DefaultConnectionCredentialError(
            "default connection credential contract is invalid."
        ) from None
    if normalized_requirement not in resolved.required_secret_names:
        raise DefaultConnectionCredentialError(
            "credential requirement is not declared as required by the activated connection type."
        )
    return resolved, normalized_requirement


def _normalize_secret_value(value: str) -> SecretValue:
    try:
        return SecretValue(value)
    except SecretLifecycleValidationError:
        raise DefaultConnectionCredentialError("secret value is invalid.") from None


def _require_automatic_connection_creation_supported(
    *,
    resolved: ResolvedConnectionType,
    requirement_name: str,
) -> None:
    if resolved.required_secret_names != frozenset({requirement_name}):
        raise DefaultConnectionCredentialError(
            "connection type requires additional credentials and cannot be created here."
        )
    try:
        validate_connection_settings_against_schema({}, resolved.settings_schema)
    except ConnectionContractResolutionError:
        raise DefaultConnectionCredentialError(
            "connection type requires explicit non-secret settings and cannot be created here."
        ) from None
