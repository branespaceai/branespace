from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.governance.secrets import (
    SecretCommandError,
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
from branespace.kernel.ports.substrate.secrets import SecretNotFound, SecretVault, SecretVaultError
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.secrets.service import SecretService

from .commands import ConnectionCommandError
from .contract_resolution import (
    ConnectionContractResolutionError,
    ConnectionContractResolutionUnavailable,
    ResolvedConnectionType,
    resolve_activated_connection_type,
    validate_connection_settings_against_schema,
)
from .dtos import (
    DefaultConnectionCredentialConfigureResult,
    DefaultConnectionCredentialStatusResult,
)
from .onboarding import READ_ONLY_SECRET_NAMESPACES, onboard_connection
from .queries import ConnectionQueryError, resolve_global_default_connection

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


def inspect_default_connection_credential(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    connection_type_id: str,
    requirement_name: str,
    vault: SecretVault,
) -> DefaultConnectionCredentialStatusResult:
    resolved, normalized_requirement = resolve_default_connection_credential_contract(
        home=home,
        plugin_source_roots=plugin_source_roots,
        connection_type_id=connection_type_id,
        requirement_name=requirement_name,
    )
    app_home = resolve_home(home)
    default = _resolve_default(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        connection_type_id=resolved.connection_type_id,
    )
    configured = False
    if default.available and default.connection is not None:
        raw_ref = default.connection.secret_refs.get(normalized_requirement)
        if isinstance(raw_ref, str):
            try:
                secret_ref = SecretRef.parse(raw_ref)
                configured = SecretService(vault=vault).has_secret(secret_ref)
            except SecretRefValidationError, SecretNotFound:
                configured = False
            except SecretVaultError:
                raise DefaultConnectionCredentialUnavailable(
                    "default connection credential status is unavailable."
                ) from None

    return DefaultConnectionCredentialStatusResult(
        connection_type_id=resolved.connection_type_id,
        requirement_name=normalized_requirement,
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
    actor_id: str | None = None,
) -> DefaultConnectionCredentialConfigureResult:
    require_default_connection_credential_command_allowed(
        DEFAULT_CONNECTION_CREDENTIAL_CONFIGURE_COMMAND,
        command_origin,
        actor_id,
    )
    resolved, normalized_requirement = resolve_default_connection_credential_contract(
        home=home,
        plugin_source_roots=plugin_source_roots,
        connection_type_id=connection_type_id,
        requirement_name=requirement_name,
    )
    app_home = resolve_home(home)
    normalized_value = _normalize_secret_value(secret_value)
    default = _resolve_default(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        connection_type_id=resolved.connection_type_id,
    )
    if not default.available:
        if default.default_connection_id is not None:
            raise DefaultConnectionCredentialError(
                "default connection is unavailable and must be repaired explicitly."
            )
        _require_automatic_connection_creation_supported(
            resolved=resolved,
            requirement_name=normalized_requirement,
        )
        try:
            onboard_connection(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                connection_type_id=resolved.connection_type_id,
                display_name=resolved.display_name or resolved.connection_type_id,
                settings={},
                secret_values={normalized_requirement: normalized_value.reveal()},
                explicit_secret_refs={},
                set_default=True,
                command_origin=command_origin,
                actor_id=actor_id,
                vault=vault,
            )
        except ConnectionCommandError, SecretCommandError:
            raise DefaultConnectionCredentialOutcomeUnknown(
                "default connection credential outcome is unknown."
            ) from None
        return DefaultConnectionCredentialConfigureResult(
            connection_type_id=resolved.connection_type_id,
            requirement_name=normalized_requirement,
            configured=True,
            operation="created",
        )

    if default.connection is None:
        raise DefaultConnectionCredentialError(
            "default connection is unavailable and must be repaired explicitly."
        )
    raw_ref = default.connection.secret_refs.get(normalized_requirement)
    try:
        secret_ref = SecretRef.parse(raw_ref)
    except SecretRefValidationError, TypeError:
        raise DefaultConnectionCredentialError(
            "default connection credential metadata is unavailable."
        ) from None
    if secret_ref.namespace in READ_ONLY_SECRET_NAMESPACES:
        raise DefaultConnectionCredentialError(
            "default connection credential uses a read-only secret source."
        )

    service = SecretService(vault=vault)
    try:
        exists = service.has_secret(secret_ref)
    except SecretVaultError:
        raise DefaultConnectionCredentialUnavailable(
            "default connection credential service is unavailable."
        ) from None

    try:
        if exists:
            update_secret(
                home=app_home,
                secret_ref=str(secret_ref),
                secret_value=normalized_value,
                command_origin=command_origin,
                vault=vault,
                actor_id=actor_id,
            )
            operation = "rotated"
        else:
            store_secret(
                home=app_home,
                secret_ref=str(secret_ref),
                secret_value=normalized_value,
                command_origin=command_origin,
                vault=vault,
                actor_id=actor_id,
            )
            operation = "created"
    except SecretCommandError:
        raise DefaultConnectionCredentialOutcomeUnknown(
            "default connection credential outcome is unknown."
        ) from None

    return DefaultConnectionCredentialConfigureResult(
        connection_type_id=resolved.connection_type_id,
        requirement_name=normalized_requirement,
        configured=True,
        operation=operation,
    )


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
) -> tuple[ResolvedConnectionType, str]:
    """Resolve the exact activated type and its declared required credential."""

    return _resolve_required_credential_contract(
        app_home=resolve_home(home),
        plugin_source_roots=plugin_source_roots,
        connection_type_id=connection_type_id,
        requirement_name=requirement_name,
    )


def _resolve_required_credential_contract(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    connection_type_id: str,
    requirement_name: str,
) -> tuple[ResolvedConnectionType, str]:
    try:
        resolved = resolve_activated_connection_type(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            connection_type_id=connection_type_id,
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


def _resolve_default(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    connection_type_id: str,
):
    try:
        return resolve_global_default_connection(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            connection_type_id=connection_type_id,
        )
    except ConnectionQueryError:
        raise DefaultConnectionCredentialUnavailable(
            "default connection credential status is unavailable."
        ) from None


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
