from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from branespace.app.runtime.plugins.registry_http import UrllibRegistryReadTransport
from branespace.app.services.extensions.registry import (
    REGISTRY_CATALOG_DEFAULT_PAGE_SIZE,
    REGISTRY_CATALOG_SNAPSHOT_PATH,
    REGISTRY_PROTOCOL_VERSION,
    PluginRegistryClient,
    RegistryCatalogItem,
    RegistryCatalogPage,
    RegistryClientError,
    RegistryDiscovery,
    RegistryReadTransport,
    RegistryTransportError,
    canonicalize_registry_base_url,
    require_catalog_page,
    require_catalog_page_size,
    sanitize_catalog_query,
)
from branespace.kernel.domain.extensions.registry_sources import (
    MAX_ACTIVE_PLUGIN_REGISTRY_SOURCES,
    PluginRegistrySourceRecord,
    PluginRegistrySourceStatus,
    PluginRegistrySourceValidationError,
    validate_plugin_registry_source_id,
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
from branespace.kernel.ports.substrate.transactions import TransactionError
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied

from .dtos import (
    PLUGIN_REGISTRY_ACQUISITION_UNAVAILABLE_REASON,
    PluginRegistryCatalogItemResult,
    PluginRegistryCatalogPageResult,
    PluginRegistryCompatibilityResult,
    PluginRegistryProbeResult,
    PluginRegistryPublicKeyResult,
    PluginRegistryPublisherResult,
    PluginRegistrySourceListResult,
    PluginRegistrySourceRecommendationResult,
    PluginRegistrySourceResult,
)
from .recommendations import official_plugin_registry_source_recommendation
from .storage import read_source, read_sources, source_storage_scope

PROBE_PLUGIN_REGISTRY_SOURCE_COMMAND = "kernel.plugin_registry_sources.probe"
LIST_PLUGIN_REGISTRY_CATALOG_COMMAND = "kernel.plugin_registry_sources.catalog_list"

_ALLOWED_ORIGINS = (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN)
PLUGIN_REGISTRY_SOURCE_EGRESS_POLICY = CommandPolicy(
    descriptors=tuple(
        CommandDescriptor(name=name, allowed_origins=_ALLOWED_ORIGINS)
        for name in (
            PROBE_PLUGIN_REGISTRY_SOURCE_COMMAND,
            LIST_PLUGIN_REGISTRY_CATALOG_COMMAND,
        )
    )
)


class PluginRegistrySourceQueryError(RuntimeError):
    """Base error for sanitized registry-source reads and explicit egress."""


class PluginRegistrySourceQueryNotFound(PluginRegistrySourceQueryError):
    pass


class PluginRegistrySourceQueryUnavailable(PluginRegistrySourceQueryError):
    pass


class PluginRegistrySourceIdentityMismatch(PluginRegistrySourceQueryError):
    pass


def recommend_plugin_registry_source() -> PluginRegistrySourceRecommendationResult:
    """Project the official recommendation without durable state or egress."""

    return official_plugin_registry_source_recommendation()


def probe_plugin_registry_source(
    *,
    base_url: str,
    allow_insecure_http: bool,
    command_origin: str | None,
    actor_id: str | None = None,
    transport: RegistryReadTransport | None = None,
) -> PluginRegistryProbeResult:
    _require_egress_command(
        PROBE_PLUGIN_REGISTRY_SOURCE_COMMAND,
        command_origin,
        actor_id,
    )
    try:
        base_url = canonicalize_registry_base_url(
            base_url,
            allow_insecure_http=allow_insecure_http,
        )
        if allow_insecure_http != base_url.startswith("http://"):
            raise PluginRegistrySourceQueryError(
                "allow_insecure_http must exactly acknowledge an HTTP registry source."
            )
        discovery = _discover_plugin_registry(
            base_url=base_url,
            allow_insecure_http=allow_insecure_http,
            transport=transport,
        )
    except RegistryTransportError:
        raise PluginRegistrySourceQueryUnavailable(
            "plugin registry discovery is unavailable."
        ) from None
    except RegistryClientError:
        raise PluginRegistrySourceQueryError("plugin registry discovery was rejected.") from None
    return probe_result(discovery)


def get_plugin_registry_source(
    *,
    home: Path | None,
    source_id: str,
    storage_provider: PluginConfigurationProvider | None = None,
) -> PluginRegistrySourceResult:
    try:
        source_id = validate_plugin_registry_source_id(source_id)
    except PluginRegistrySourceValidationError as exc:
        raise PluginRegistrySourceQueryError(str(exc)) from None
    with _selected_storage(home, storage_provider) as provider:
        try:
            record = read_source(provider, source_id)
        except (
            PluginRegistrySourceReadError,
            PluginRegistrySourceProjectionError,
            PluginRegistrySourceValidationError,
            PluginConfigurationStorageError,
            TransactionError,
            ValueError,
        ):
            raise PluginRegistrySourceQueryUnavailable(
                "plugin registry source state is unavailable."
            ) from None
        if record is None:
            raise PluginRegistrySourceQueryNotFound("plugin registry source was not found.")
        return _with_acquisition_state(provider, record, source_result(record))


def list_plugin_registry_sources(
    *,
    home: Path | None,
    recommendation: PluginRegistrySourceRecommendationResult | None = None,
    storage_provider: PluginConfigurationProvider | None = None,
) -> PluginRegistrySourceListResult:
    with _selected_storage(home, storage_provider) as provider:
        try:
            records = read_sources(provider, limit=MAX_ACTIVE_PLUGIN_REGISTRY_SOURCES + 1)
        except (
            PluginRegistrySourceReadError,
            PluginRegistrySourceProjectionError,
            PluginRegistrySourceValidationError,
            PluginConfigurationStorageError,
            TransactionError,
            ValueError,
        ):
            raise PluginRegistrySourceQueryUnavailable(
                "plugin registry source state is unavailable."
            ) from None
        if len(records) > MAX_ACTIVE_PLUGIN_REGISTRY_SOURCES:
            raise PluginRegistrySourceQueryUnavailable(
                "plugin registry source state exceeds its supported capacity."
            )
        ordered = tuple(
            sorted(
                records,
                key=lambda record: (record.document.priority, record.source_id),
            )
        )
        sources = tuple(
            _with_acquisition_state(provider, record, source_result(record)) for record in ordered
        )
        return PluginRegistrySourceListResult(
            recommended=recommendation or recommend_plugin_registry_source(),
            sources=sources,
            acquisition_available=any(source.acquisition_available for source in sources),
            acquisition_unavailable_reason=(PLUGIN_REGISTRY_ACQUISITION_UNAVAILABLE_REASON),
        )


def list_plugin_registry_catalog(
    *,
    home: Path | None,
    source_id: str,
    command_origin: str | None,
    actor_id: str | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = REGISTRY_CATALOG_DEFAULT_PAGE_SIZE,
    storage_provider: PluginConfigurationProvider | None = None,
    transport: RegistryReadTransport | None = None,
) -> PluginRegistryCatalogPageResult:
    _require_egress_command(
        LIST_PLUGIN_REGISTRY_CATALOG_COMMAND,
        command_origin,
        actor_id,
    )
    try:
        source_id = validate_plugin_registry_source_id(source_id)
        q = sanitize_catalog_query(q)
        page = require_catalog_page(page)
        page_size = require_catalog_page_size(page_size)
    except PluginRegistrySourceValidationError, RegistryClientError:
        raise PluginRegistrySourceQueryError(
            "plugin registry catalog request was rejected."
        ) from None
    with _selected_storage(home, storage_provider) as provider:
        record = _active_catalog_source(provider=provider, source_id=source_id)
        try:
            client = _registry_client(transport)
            discovery = client.discover(
                record.document.base_url,
                allow_insecure_http=record.document.allow_insecure_http,
            )
            _require_current_identity(record, discovery)
            _require_unchanged_source(provider, record)
            catalog = client.list_plugins(
                discovery,
                q=q,
                page=page,
                page_size=page_size,
                source_kind=record.document.kind,
            )
        except PluginRegistrySourceIdentityMismatch:
            raise
        except RegistryTransportError:
            raise PluginRegistrySourceQueryUnavailable(
                "plugin registry catalog is unavailable."
            ) from None
        except RegistryClientError:
            raise PluginRegistrySourceQueryError("plugin registry catalog was rejected.") from None
        _require_unchanged_source(provider, record)
        return _with_acquisition_state(provider, record, catalog_page_result(record, catalog))


def _active_catalog_source(
    *,
    provider: PluginConfigurationProvider,
    source_id: str,
) -> PluginRegistrySourceRecord:
    try:
        record = read_source(provider, source_id)
    except (
        PluginRegistrySourceReadError,
        PluginRegistrySourceProjectionError,
        PluginRegistrySourceValidationError,
        PluginConfigurationStorageError,
        TransactionError,
        ValueError,
    ):
        raise PluginRegistrySourceQueryUnavailable(
            "plugin registry source state is unavailable."
        ) from None
    if record is None:
        raise PluginRegistrySourceQueryNotFound("plugin registry source was not found.")
    if record.status is PluginRegistrySourceStatus.DELETED:
        raise PluginRegistrySourceQueryError("plugin registry source was deleted.")
    if not record.document.enabled:
        raise PluginRegistrySourceQueryError("plugin registry source is disabled.")
    if not record.document.anonymous_access:
        raise PluginRegistrySourceQueryError(
            "plugin registry source does not allow anonymous catalog reads."
        )
    return record


def _discover_plugin_registry(
    *,
    base_url: str,
    allow_insecure_http: bool,
    transport: RegistryReadTransport | None,
) -> RegistryDiscovery:
    return _registry_client(transport).discover(
        base_url,
        allow_insecure_http=allow_insecure_http,
    )


def _registry_client(transport: RegistryReadTransport | None) -> PluginRegistryClient:
    return PluginRegistryClient(
        transport if transport is not None else UrllibRegistryReadTransport()
    )


def _require_current_identity(
    record: PluginRegistrySourceRecord,
    discovery: RegistryDiscovery,
) -> None:
    document = record.document
    expected_keys = tuple(
        sorted(
            (
                key.key_id,
                key.algorithm,
                key.public_key,
                key.fingerprint,
                key.status.value,
            )
            for key in document.trusted_keys
        )
    )
    actual_keys = tuple(
        sorted(
            (
                key.key_id,
                key.algorithm,
                key.encoded_public_key,
                key.fingerprint,
                key.status,
            )
            for key in discovery.public_keys
        )
    )
    if (
        discovery.base_url != document.base_url
        or discovery.registry_id != document.registry_id
        or discovery.api_base_url != document.api_base_url
        or discovery.catalog_snapshot_url != document.base_url + REGISTRY_CATALOG_SNAPSHOT_PATH
        or discovery.anonymous_access != document.anonymous_access
        or discovery.identity_digest != document.identity_digest
        or actual_keys != expected_keys
    ):
        raise PluginRegistrySourceIdentityMismatch(
            "plugin registry identity no longer matches the configured source."
        )


def probe_result(discovery: RegistryDiscovery) -> PluginRegistryProbeResult:
    return PluginRegistryProbeResult(
        base_url=discovery.base_url,
        registry_id=discovery.registry_id,
        registry_name=discovery.name,
        protocol_version=REGISTRY_PROTOCOL_VERSION,
        identity_digest=discovery.identity_digest,
        api_base_url=discovery.api_base_url,
        catalog_snapshot_url=discovery.catalog_snapshot_url,
        public_keys=tuple(
            PluginRegistryPublicKeyResult(
                key_id=key.key_id,
                algorithm=key.algorithm,
                fingerprint=key.fingerprint,
                status=key.status,
            )
            for key in discovery.public_keys
        ),
        capabilities=discovery.capabilities,
        anonymous_access=discovery.anonymous_access,
        terms_url=discovery.terms_url,
        privacy_url=discovery.privacy_url,
        generated_at=discovery.generated_at,
        acquisition_ready=discovery.acquisition_ready,
        acquisition_available=False,
        acquisition_unavailable_reason=(PLUGIN_REGISTRY_ACQUISITION_UNAVAILABLE_REASON),
    )


def source_result(record: PluginRegistrySourceRecord) -> PluginRegistrySourceResult:
    document = record.document
    return PluginRegistrySourceResult(
        source_id=record.source_id,
        kind=document.kind.value,
        display_name=document.display_name,
        base_url=document.base_url,
        registry_id=document.registry_id,
        protocol_version=document.protocol_version,
        identity_digest=document.identity_digest,
        api_base_url=document.api_base_url,
        catalog_snapshot_url=document.base_url + REGISTRY_CATALOG_SNAPSHOT_PATH,
        public_keys=tuple(
            PluginRegistryPublicKeyResult(
                key_id=key.key_id,
                algorithm=key.algorithm,
                fingerprint=key.fingerprint,
                status=key.status.value,
            )
            for key in document.trusted_keys
        ),
        anonymous_access=document.anonymous_access,
        allow_insecure_http=document.allow_insecure_http,
        enabled=document.enabled,
        priority=document.priority,
        revision=record.revision,
        status=record.status.value,
        created_at=record.created_at,
        updated_at=record.updated_at,
        deleted_at=record.deleted_at,
        acquisition_ready=record.acquisition_ready,
        acquisition_available=False,
        acquisition_unavailable_reason=(PLUGIN_REGISTRY_ACQUISITION_UNAVAILABLE_REASON),
    )


def catalog_page_result(
    record: PluginRegistrySourceRecord,
    catalog: RegistryCatalogPage,
) -> PluginRegistryCatalogPageResult:
    return PluginRegistryCatalogPageResult(
        source_id=record.source_id,
        source_revision=record.revision,
        registry_id=record.document.registry_id,
        identity_digest=record.document.identity_digest,
        page=catalog.page,
        page_size=catalog.page_size,
        total=catalog.total,
        total_pages=catalog.total_pages,
        items=tuple(catalog_item_result(item) for item in catalog.items),
        acquisition_available=False,
        acquisition_unavailable_reason=(PLUGIN_REGISTRY_ACQUISITION_UNAVAILABLE_REASON),
    )


def catalog_item_result(item: RegistryCatalogItem) -> PluginRegistryCatalogItemResult:
    return PluginRegistryCatalogItemResult(
        plugin_id=item.plugin_id,
        slug=item.slug,
        display_name=item.display_name,
        summary=item.summary,
        publisher=PluginRegistryPublisherResult(
            publisher_id=item.publisher.publisher_id,
            slug=item.publisher.slug,
            display_name=item.publisher.display_name,
            description=item.publisher.description,
            claimed_verification=item.publisher.claimed_verification,
            website_url=item.publisher.website_url,
            source_profile_url=item.publisher.source_profile_url,
        ),
        current_version=item.current_version,
        claimed_release_channel=item.claimed_release_channel,
        claimed_trust_mode=item.claimed_trust_mode,
        claimed_verification=item.claimed_verification,
        categories=item.categories,
        tags=item.tags,
        icon_url=item.icon_url,
        license_spdx=item.license_spdx,
        source_repository_url=item.source_repository_url,
        documentation_url=item.documentation_url,
        compatibility=PluginRegistryCompatibilityResult(
            kernel=item.compatibility.kernel,
            frontend_sdk=item.compatibility.frontend_sdk,
            backend_sdk=item.compatibility.backend_sdk,
            platforms=item.compatibility.platforms,
        ),
        updated_at=item.updated_at,
        featured=item.featured,
        claims_official=item.claims_official,
        acquisition_available=False,
        acquisition_unavailable_reason=(PLUGIN_REGISTRY_ACQUISITION_UNAVAILABLE_REASON),
    )


def _require_egress_command(
    command_name: str,
    command_origin: str | None,
    actor_id: str | None,
) -> None:
    try:
        PLUGIN_REGISTRY_SOURCE_EGRESS_POLICY.require_allowed(
            CommandRequest(
                command_name=command_name,
                origin=command_origin,
                actor_id=actor_id,
            )
        )
    except (CommandValidationError, CommandPolicyDenied) as exc:
        raise PluginRegistrySourceQueryError(str(exc)) from exc


@contextmanager
def _selected_storage(home: Path | None, provider: PluginConfigurationProvider | None):
    try:
        with source_storage_scope(home, provider) as selected:
            yield selected
    except PluginConfigurationStorageError:
        raise PluginRegistrySourceQueryUnavailable(
            "Selected registry source storage is unavailable."
        ) from None


def _require_unchanged_source(
    provider: PluginConfigurationProvider, expected: PluginRegistrySourceRecord
) -> None:
    current = _active_catalog_source(provider=provider, source_id=expected.source_id)
    if current != expected:
        raise PluginRegistrySourceQueryUnavailable(
            "Plugin registry source changed; refetch before browsing."
        )


def _with_acquisition_state(provider, record, result):
    from branespace.kernel.services.extensions.registry_acquisition.facts import read_state

    try:
        with provider.session(readonly=True) as session, session.read_snapshot():
            current = session.registry_sources.get(record.source_id)
            if current != record:
                raise ValueError("Registry source changed during inspection.")
            state = read_state(session, current)
            history = session.history.current()
            available = (
                record.document.enabled
                and record.status.value == "active"
                and state.binding_id is not None
                and state.history_id == history.history_id
            )
    except ValueError, RuntimeError:
        raise PluginRegistrySourceQueryUnavailable(
            "Registry acquisition history is unavailable."
        ) from None
    return replace(
        result,
        acquisition_available=available,
        acquisition_unavailable_reason=(
            "Signed package trust is confirmed for this source."
            if available
            else PLUGIN_REGISTRY_ACQUISITION_UNAVAILABLE_REASON
        ),
    )
