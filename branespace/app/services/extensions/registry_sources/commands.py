from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from branespace.app.runtime.storage.selection import report_storage_cleanup_failure
from branespace.app.services.extensions.registry import (
    REGISTRY_PROTOCOL_VERSION,
    RegistryClientError,
    RegistryDiscovery,
    RegistryReadTransport,
    RegistryTransportError,
    canonicalize_registry_base_url,
)
from branespace.kernel.domain.extensions.registry_sources import (
    PluginRegistrySourceDocument,
    PluginRegistrySourceValidationError,
    PluginRegistryTrustedKey,
    new_plugin_registry_source_id,
    plugin_registry_source_identity_digest,
    validate_plugin_registry_display_name,
    validate_plugin_registry_enabled,
    validate_plugin_registry_id,
    validate_plugin_registry_priority,
    validate_plugin_registry_source_id,
    validate_plugin_registry_source_kind,
    validate_plugin_registry_source_revision,
    validate_sha256_digest,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.ports.extensions.configuration import (
    PluginConfigurationProvider,
    PluginConfigurationStorageError,
)
from branespace.kernel.ports.extensions.plugin_registry_sources import (
    PluginRegistrySourceProjectionError,
    PluginRegistrySourceReadError,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionError,
    TransactionOutcomeUnknownError,
)
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.extensions.plugin_registry_sources import (
    PluginRegistrySourceCapacityExceeded,
    PluginRegistrySourceDeleted,
    PluginRegistrySourceIdentityChanged,
    PluginRegistrySourceNotFound,
    PluginRegistrySourceRevisionConflict,
    PluginRegistrySourceService,
    PluginRegistrySourceUniquenessConflict,
)
from branespace.kernel.services.extensions.plugin_registry_sources import (
    PluginRegistrySourceError as KernelPluginRegistrySourceError,
)

from .dtos import PluginRegistrySourceMutationResult
from .queries import (
    _discover_plugin_registry,
    source_result,
)
from .recommendations import (
    OFFICIAL_PLUGIN_REGISTRY_BASE_URL,
    OFFICIAL_PLUGIN_REGISTRY_ID,
)
from .storage import read_source, source_storage_scope

CREATE_PLUGIN_REGISTRY_SOURCE_COMMAND = "kernel.plugin_registry_sources.create"
REPLACE_PLUGIN_REGISTRY_SOURCE_COMMAND = "kernel.plugin_registry_sources.replace"
DELETE_PLUGIN_REGISTRY_SOURCE_COMMAND = "kernel.plugin_registry_sources.delete"

_ALLOWED_ORIGINS = (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN)
PLUGIN_REGISTRY_SOURCE_COMMAND_POLICY = CommandPolicy(
    descriptors=tuple(
        CommandDescriptor(name=name, allowed_origins=_ALLOWED_ORIGINS)
        for name in (
            CREATE_PLUGIN_REGISTRY_SOURCE_COMMAND,
            REPLACE_PLUGIN_REGISTRY_SOURCE_COMMAND,
            DELETE_PLUGIN_REGISTRY_SOURCE_COMMAND,
        )
    )
)


class PluginRegistrySourceError(RuntimeError):
    """Base error for sanitized registry-source application failures."""


class PluginRegistrySourceCommandError(PluginRegistrySourceError):
    pass


class PluginRegistrySourceCommandConflict(PluginRegistrySourceCommandError):
    pass


class PluginRegistrySourceCommandNotFound(PluginRegistrySourceCommandError):
    pass


class PluginRegistrySourceCommandUnavailable(PluginRegistrySourceCommandError):
    pass


class PluginRegistrySourceCommandOutcomeUnknown(PluginRegistrySourceCommandUnavailable):
    def __init__(
        self, message: str, *, storage_provider: PluginConfigurationProvider | None = None
    ) -> None:
        super().__init__(message)
        self.storage_provider = storage_provider


def _utc_now() -> datetime:
    return datetime.now(UTC)


def create_plugin_registry_source(
    *,
    home: Path | None,
    kind: str,
    base_url: str,
    display_name: str,
    enabled: bool,
    priority: int,
    allow_insecure_http: bool,
    expected_registry_id: str,
    expected_identity_digest: str,
    command_origin: str | None,
    actor_id: str | None = None,
    transport: RegistryReadTransport | None = None,
    source_id_factory: Callable[[], str] = new_plugin_registry_source_id,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider: PluginConfigurationProvider | None = None,
) -> PluginRegistrySourceMutationResult:
    _require_command(
        CREATE_PLUGIN_REGISTRY_SOURCE_COMMAND,
        command_origin,
        actor_id,
    )
    (
        kind,
        base_url,
        display_name,
        enabled,
        priority,
        allow_insecure_http,
        expected_registry_id,
        expected_identity_digest,
    ) = _validate_create_input(
        kind=kind,
        base_url=base_url,
        display_name=display_name,
        enabled=enabled,
        priority=priority,
        allow_insecure_http=allow_insecure_http,
        expected_registry_id=expected_registry_id,
        expected_identity_digest=expected_identity_digest,
    )

    def operation(provider):
        try:
            discovery = _discover_plugin_registry(
                base_url=base_url,
                allow_insecure_http=allow_insecure_http,
                transport=transport,
            )
        except RegistryTransportError:
            raise PluginRegistrySourceCommandUnavailable(
                "plugin registry discovery is unavailable."
            ) from None
        except RegistryClientError:
            raise PluginRegistrySourceCommandError(
                "plugin registry discovery was rejected."
            ) from None
        if not discovery.anonymous_access:
            raise PluginRegistrySourceCommandError(
                "plugin registry does not allow the required anonymous read access."
            )
        if allow_insecure_http != discovery.base_url.startswith("http://"):
            raise PluginRegistrySourceCommandError(
                "allow_insecure_http must exactly acknowledge an HTTP registry source."
            )
        _require_curated_kind(
            kind=kind,
            base_url=discovery.base_url,
            registry_id=discovery.registry_id,
            allow_insecure_http=allow_insecure_http,
        )
        if (
            discovery.registry_id != expected_registry_id
            or discovery.identity_digest != expected_identity_digest
        ):
            raise PluginRegistrySourceCommandConflict(
                "plugin registry identity did not match the explicitly confirmed identity."
            )
        document = _document_from_discovery(
            discovery=discovery,
            kind=kind,
            display_name=display_name,
            enabled=enabled,
            priority=priority,
            allow_insecure_http=allow_insecure_http,
        )
        return _apply_mutation(
            provider=provider,
            operation=lambda service: service.create(
                source_id=source_id_factory(),
                document=document,
                timestamp=_timestamp(clock),
                command_origin=command_origin,
                actor_id=actor_id,
            ),
        )

    return _selected_storage(home, storage_provider, operation)


def replace_plugin_registry_source(
    *,
    home: Path | None,
    source_id: str,
    expected_revision: str,
    display_name: str,
    enabled: bool,
    priority: int,
    command_origin: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider: PluginConfigurationProvider | None = None,
) -> PluginRegistrySourceMutationResult:
    _require_command(
        REPLACE_PLUGIN_REGISTRY_SOURCE_COMMAND,
        command_origin,
        actor_id,
    )
    try:
        source_id = validate_plugin_registry_source_id(source_id)
        expected_revision = validate_plugin_registry_source_revision(expected_revision)
        display_name = validate_plugin_registry_display_name(display_name)
        enabled = validate_plugin_registry_enabled(enabled)
        priority = validate_plugin_registry_priority(priority)
    except PluginRegistrySourceValidationError as exc:
        raise PluginRegistrySourceCommandError(str(exc)) from None

    def operation(provider):
        try:
            existing = read_source(provider, source_id)
        except (
            PluginRegistrySourceReadError,
            PluginRegistrySourceProjectionError,
            PluginConfigurationStorageError,
            TransactionError,
            ValueError,
        ):
            raise PluginRegistrySourceCommandUnavailable(
                "plugin registry source state is unavailable."
            ) from None
        if existing is None:
            raise PluginRegistrySourceCommandNotFound("plugin registry source was not found.")
        current = existing.document
        try:
            document = PluginRegistrySourceDocument(
                kind=current.kind,
                registry_id=current.registry_id,
                display_name=display_name,
                base_url=current.base_url,
                api_base_url=current.api_base_url,
                protocol_version=current.protocol_version,
                anonymous_access=current.anonymous_access,
                enabled=enabled,
                priority=priority,
                allow_insecure_http=current.allow_insecure_http,
                identity_digest=current.identity_digest,
                trusted_keys=current.trusted_keys,
            )
        except PluginRegistrySourceValidationError as exc:
            raise PluginRegistrySourceCommandError(str(exc)) from exc
        return _apply_mutation(
            provider=provider,
            operation=lambda service: service.replace(
                source_id=source_id,
                expected_revision=expected_revision,
                document=document,
                timestamp=_timestamp(clock),
                command_origin=command_origin,
                actor_id=actor_id,
            ),
        )

    return _selected_storage(home, storage_provider, operation)


def delete_plugin_registry_source(
    *,
    home: Path | None,
    source_id: str,
    expected_revision: str,
    command_origin: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider: PluginConfigurationProvider | None = None,
) -> PluginRegistrySourceMutationResult:
    _require_command(
        DELETE_PLUGIN_REGISTRY_SOURCE_COMMAND,
        command_origin,
        actor_id,
    )
    try:
        source_id = validate_plugin_registry_source_id(source_id)
        expected_revision = validate_plugin_registry_source_revision(expected_revision)
    except PluginRegistrySourceValidationError as exc:
        raise PluginRegistrySourceCommandError(str(exc)) from None

    def operation(provider):
        return _apply_mutation(
            provider=provider,
            operation=lambda service: service.delete(
                source_id=source_id,
                expected_revision=expected_revision,
                timestamp=_timestamp(clock),
                command_origin=command_origin,
                actor_id=actor_id,
            ),
        )

    return _selected_storage(home, storage_provider, operation)


def _document_from_discovery(
    *,
    discovery: RegistryDiscovery,
    kind: str,
    display_name: str,
    enabled: bool,
    priority: int,
    allow_insecure_http: bool,
) -> PluginRegistrySourceDocument:
    try:
        trusted_keys = tuple(
            PluginRegistryTrustedKey(
                key_id=key.key_id,
                algorithm=key.algorithm,
                public_key=key.encoded_public_key,
                fingerprint=key.fingerprint,
                status=key.status,
            )
            for key in discovery.public_keys
        )
        identity_digest = plugin_registry_source_identity_digest(
            registry_id=discovery.registry_id,
            base_url=discovery.base_url,
            api_base_url=discovery.api_base_url,
            anonymous_access=discovery.anonymous_access,
            trusted_keys=trusted_keys,
        )
        if identity_digest != discovery.identity_digest:
            raise PluginRegistrySourceCommandUnavailable(
                "plugin registry identity could not be verified."
            )
        return PluginRegistrySourceDocument(
            kind=kind,
            registry_id=discovery.registry_id,
            display_name=display_name,
            base_url=discovery.base_url,
            api_base_url=discovery.api_base_url,
            protocol_version=REGISTRY_PROTOCOL_VERSION,
            anonymous_access=discovery.anonymous_access,
            enabled=enabled,
            priority=priority,
            allow_insecure_http=allow_insecure_http,
            identity_digest=identity_digest,
            trusted_keys=trusted_keys,
        )
    except PluginRegistrySourceValidationError as exc:
        raise PluginRegistrySourceCommandError(str(exc)) from exc


def _validate_create_input(
    *,
    kind: str,
    base_url: str,
    display_name: str,
    enabled: bool,
    priority: int,
    allow_insecure_http: bool,
    expected_registry_id: str,
    expected_identity_digest: str,
) -> tuple[str, str, str, bool, int, bool, str, str]:
    try:
        validated_kind = validate_plugin_registry_source_kind(kind).value
        validated_base_url = canonicalize_registry_base_url(
            base_url,
            allow_insecure_http=allow_insecure_http,
        )
        validated_display_name = validate_plugin_registry_display_name(display_name)
        validated_enabled = validate_plugin_registry_enabled(enabled)
        validated_priority = validate_plugin_registry_priority(priority)
        validated_registry_id = validate_plugin_registry_id(expected_registry_id)
        validated_identity_digest = validate_sha256_digest(
            "expected_identity_digest",
            expected_identity_digest,
        )
    except (PluginRegistrySourceValidationError, RegistryClientError) as exc:
        raise PluginRegistrySourceCommandError(str(exc)) from None
    if allow_insecure_http != validated_base_url.startswith("http://"):
        raise PluginRegistrySourceCommandError(
            "allow_insecure_http must exactly acknowledge an HTTP registry source."
        )
    if validated_kind == "official" and (
        validated_base_url != OFFICIAL_PLUGIN_REGISTRY_BASE_URL
        or validated_registry_id != OFFICIAL_PLUGIN_REGISTRY_ID
    ):
        raise PluginRegistrySourceCommandError(
            "official kind is reserved for the exact host-curated registry coordinate."
        )
    if validated_kind == "custom" and (
        validated_base_url == OFFICIAL_PLUGIN_REGISTRY_BASE_URL
        or validated_registry_id == OFFICIAL_PLUGIN_REGISTRY_ID
    ):
        raise PluginRegistrySourceCommandError(
            "the host-curated official registry coordinate cannot be labeled custom."
        )
    return (
        validated_kind,
        validated_base_url,
        validated_display_name,
        validated_enabled,
        validated_priority,
        allow_insecure_http,
        validated_registry_id,
        validated_identity_digest,
    )


def _require_curated_kind(
    *,
    kind: str,
    base_url: str,
    registry_id: str,
    allow_insecure_http: bool,
) -> None:
    official_coordinate = (
        base_url == OFFICIAL_PLUGIN_REGISTRY_BASE_URL
        and registry_id == OFFICIAL_PLUGIN_REGISTRY_ID
        and not allow_insecure_http
    )
    if kind == "official" and not official_coordinate:
        raise PluginRegistrySourceCommandError(
            "official kind is reserved for the exact host-curated registry coordinate."
        )
    if kind == "custom" and (
        base_url == OFFICIAL_PLUGIN_REGISTRY_BASE_URL or registry_id == OFFICIAL_PLUGIN_REGISTRY_ID
    ):
        raise PluginRegistrySourceCommandError(
            "the host-curated official registry coordinate cannot be labeled custom."
        )


def _apply_mutation(
    *, provider: PluginConfigurationProvider, operation
) -> PluginRegistrySourceMutationResult:
    result = None
    try:
        with provider.session() as session:
            service = PluginRegistrySourceService(
                sources=session.registry_sources,
                events=session.events,
                transactions=session,
            )
            result = operation(service)
    except BaseException as exc:
        if result is not None:
            # The service returns only after its transaction completed. Later
            # session cleanup cannot revoke that acknowledged result.
            report_storage_cleanup_failure()
        elif isinstance(
            exc,
            (
                PluginRegistrySourceRevisionConflict,
                PluginRegistrySourceIdentityChanged,
                PluginRegistrySourceUniquenessConflict,
                PluginRegistrySourceCapacityExceeded,
            ),
        ):
            raise PluginRegistrySourceCommandConflict(str(exc)) from exc
        elif isinstance(exc, TransactionOutcomeUnknownError):
            raise PluginRegistrySourceCommandOutcomeUnknown(
                "plugin registry source outcome is unknown; refetch before another command.",
                storage_provider=provider,
            ) from exc
        elif isinstance(exc, PluginRegistrySourceNotFound):
            raise PluginRegistrySourceCommandNotFound(
                "plugin registry source was not found."
            ) from exc
        elif isinstance(
            exc,
            (
                PluginRegistrySourceDeleted,
                KernelPluginRegistrySourceError,
                PluginRegistrySourceValidationError,
            ),
        ):
            raise PluginRegistrySourceCommandError(str(exc)) from exc
        elif isinstance(
            exc,
            (
                PluginRegistrySourceProjectionError,
                PluginRegistrySourceReadError,
                PluginConfigurationStorageError,
                TransactionError,
            ),
        ):
            raise PluginRegistrySourceCommandUnavailable(
                "plugin registry source state is unavailable."
            ) from exc
        else:
            raise
    return PluginRegistrySourceMutationResult(
        source=source_result(result.record),
        changed=result.changed,
    )


def _require_command(
    command_name: str,
    command_origin: str | None,
    actor_id: str | None,
) -> None:
    try:
        PLUGIN_REGISTRY_SOURCE_COMMAND_POLICY.require_allowed(
            CommandRequest(
                command_name=command_name,
                origin=command_origin,
                actor_id=actor_id,
            )
        )
    except (CommandValidationError, CommandPolicyDenied) as exc:
        raise PluginRegistrySourceCommandError(str(exc)) from exc


def _selected_storage(home: Path | None, provider: PluginConfigurationProvider | None, operation):
    result = None
    try:
        with source_storage_scope(home, provider) as selected:
            result = operation(selected)
    except PluginRegistrySourceCommandOutcomeUnknown as error:
        # Borrowed CLI/HTTP owners can support an exact pinned refetch. A
        # standalone-owned facet has now closed and must never invite home
        # reselection or pretend to remain usable after an uncertain outcome.
        if provider is None:
            error.storage_provider = None
        raise
    except BaseException as error:
        if result is not None:
            report_storage_cleanup_failure()
        elif isinstance(error, PluginConfigurationStorageError):
            raise PluginRegistrySourceCommandUnavailable(
                "Selected registry source storage is unavailable."
            ) from None
        else:
            raise
    return result


def _timestamp(clock: Callable[[], datetime]) -> str:
    value = clock()
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise PluginRegistrySourceCommandError("clock must return an aware datetime.")
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
