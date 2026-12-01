from __future__ import annotations

from pathlib import Path

from branespace.app.services.extensions.registry import RegistryReadTransport
from branespace.app.services.extensions.registry_sources import (
    PluginRegistryCatalogItemResult,
    PluginRegistryCatalogPageResult,
    PluginRegistryProbeResult,
    PluginRegistryPublicKeyResult,
    PluginRegistrySourceCommandConflict,
    PluginRegistrySourceCommandError,
    PluginRegistrySourceCommandNotFound,
    PluginRegistrySourceCommandOutcomeUnknown,
    PluginRegistrySourceCommandUnavailable,
    PluginRegistrySourceListResult,
    PluginRegistrySourceMutationResult,
    PluginRegistrySourceQueryError,
    PluginRegistrySourceQueryNotFound,
    PluginRegistrySourceQueryUnavailable,
    PluginRegistrySourceRecommendationResult,
    PluginRegistrySourceResult,
    create_plugin_registry_source,
    delete_plugin_registry_source,
    get_plugin_registry_source,
    list_plugin_registry_catalog,
    list_plugin_registry_sources,
    probe_plugin_registry_source,
    recommend_plugin_registry_source,
    replace_plugin_registry_source,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.ports.extensions.configuration import PluginConfigurationProvider
from branespace.surfaces.http.features.extensions.plugin_registry_sources.contracts import (
    PluginRegistryCatalogItemProjection,
    PluginRegistryCatalogProjection,
    PluginRegistryProbeProjection,
    PluginRegistryRecommendedSourceProjection,
    PluginRegistrySourceEndpointConflict,
    PluginRegistrySourceEndpointNotFound,
    PluginRegistrySourceEndpointOutcomeUnknown,
    PluginRegistrySourceEndpointRejected,
    PluginRegistrySourceEndpointUnavailable,
    PluginRegistrySourceListProjection,
    PluginRegistrySourceMutationProjection,
    PluginRegistrySourceProjection,
    PluginRegistryTrustedKeyProjection,
)

LOCAL_OPERATOR_ACTOR_ID = "local.node.operator"


class AppPluginRegistrySourceEndpoint:
    def __init__(
        self,
        *,
        app_home: Path | None,
        recommendation: PluginRegistrySourceRecommendationResult | None = None,
        transport: RegistryReadTransport | None = None,
        storage_provider: PluginConfigurationProvider | None = None,
        acquisition_storage_provider: PluginConfigurationProvider | None = None,
        lifecycle_admission=None,
    ) -> None:
        self._app_home = app_home
        self._recommendation = recommendation or recommend_plugin_registry_source()
        self._transport = transport
        self._storage_provider = storage_provider
        self._acquisition_storage_provider = acquisition_storage_provider or storage_provider
        self._lifecycle_admission = lifecycle_admission

    def acquisition(self, *, operation: str, source_id: str, **values) -> dict:
        from branespace.app.runtime.registry_acquisition.profile import (
            RegistryInstallSourceConflict,
        )
        from branespace.app.services.extensions.registry_acquisition.commands import (
            acquire_plugin,
            probe_acquisition,
            reconcile_install,
            trust_acquisition,
        )
        from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
        from branespace.kernel.services.extensions.registry_acquisition.facts import (
            AcquisitionAuthorityError,
        )

        operations = {
            "probe": probe_acquisition,
            "trust": trust_acquisition,
            "install": acquire_plugin,
            "reconcile": reconcile_install,
        }
        if operation not in operations:
            raise PluginRegistrySourceEndpointRejected("Unknown acquisition operation.")
        if operation in {"install", "reconcile"}:
            if self._lifecycle_admission is None:
                raise PluginRegistrySourceEndpointUnavailable(
                    "Plugin lifecycle admission is unavailable."
                )
            values["lifecycle_admission"] = self._lifecycle_admission
        try:
            return operations[operation](
                home=self._app_home,
                source_id=source_id,
                storage_provider=self._acquisition_storage_provider,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                actor_id=LOCAL_OPERATOR_ACTOR_ID,
                **values,
            )
        except TransactionOutcomeUnknownError:
            raise PluginRegistrySourceEndpointOutcomeUnknown(
                "Inspect acquisition state before retrying."
            ) from None
        except AcquisitionAuthorityError:
            raise PluginRegistrySourceEndpointConflict(
                "Registry acquisition authority changed."
            ) from None
        except RegistryInstallSourceConflict as exc:
            raise PluginRegistrySourceEndpointRejected(str(exc)) from None
        except ValueError:
            raise PluginRegistrySourceEndpointRejected(
                "Registry signing, compatibility or package verification failed."
            ) from None
        except RuntimeError, OSError:
            raise PluginRegistrySourceEndpointUnavailable(
                "Registry acquisition is unavailable."
            ) from None

    def list_sources(self) -> PluginRegistrySourceListProjection:
        try:
            result = list_plugin_registry_sources(
                home=self._app_home,
                storage_provider=self._storage_provider,
                recommendation=self._recommendation,
            )
        except PluginRegistrySourceQueryError:
            raise PluginRegistrySourceEndpointUnavailable(
                "plugin registry source state is unavailable."
            ) from None
        return _list_projection(result)

    def get_source(self, *, source_id: str) -> PluginRegistrySourceProjection:
        try:
            result = get_plugin_registry_source(
                home=self._app_home,
                storage_provider=self._storage_provider,
                source_id=source_id,
            )
        except PluginRegistrySourceQueryNotFound:
            raise PluginRegistrySourceEndpointNotFound(
                "plugin registry source was not found."
            ) from None
        except PluginRegistrySourceQueryError:
            raise PluginRegistrySourceEndpointUnavailable(
                "plugin registry source state is unavailable."
            ) from None
        return _source_projection(result)

    def probe_source(
        self,
        *,
        base_url: str,
        allow_insecure_http: bool,
    ) -> PluginRegistryProbeProjection:
        try:
            result = probe_plugin_registry_source(
                base_url=base_url,
                allow_insecure_http=allow_insecure_http,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                actor_id=LOCAL_OPERATOR_ACTOR_ID,
                transport=self._transport,
            )
        except PluginRegistrySourceQueryUnavailable:
            raise PluginRegistrySourceEndpointUnavailable(
                "plugin registry is unavailable."
            ) from None
        except PluginRegistrySourceQueryError:
            raise PluginRegistrySourceEndpointRejected(
                "plugin registry probe was rejected."
            ) from None
        return _probe_projection(result)

    def create_source(
        self,
        *,
        kind: str,
        base_url: str,
        allow_insecure_http: bool,
        display_name: str,
        enabled: bool,
        priority: int,
        expected_registry_id: str,
        expected_identity_digest: str,
    ) -> PluginRegistrySourceMutationProjection:
        return self._run_mutation(
            lambda: create_plugin_registry_source(
                home=self._app_home,
                storage_provider=self._storage_provider,
                kind=kind,
                base_url=base_url,
                allow_insecure_http=allow_insecure_http,
                display_name=display_name,
                enabled=enabled,
                priority=priority,
                expected_registry_id=expected_registry_id,
                expected_identity_digest=expected_identity_digest,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                actor_id=LOCAL_OPERATOR_ACTOR_ID,
                transport=self._transport,
            )
        )

    def replace_source(
        self,
        *,
        source_id: str,
        expected_revision: str,
        display_name: str,
        enabled: bool,
        priority: int,
    ) -> PluginRegistrySourceMutationProjection:
        return self._run_mutation(
            lambda: replace_plugin_registry_source(
                home=self._app_home,
                storage_provider=self._storage_provider,
                source_id=source_id,
                expected_revision=expected_revision,
                display_name=display_name,
                enabled=enabled,
                priority=priority,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                actor_id=LOCAL_OPERATOR_ACTOR_ID,
            )
        )

    def delete_source(
        self,
        *,
        source_id: str,
        expected_revision: str,
    ) -> PluginRegistrySourceMutationProjection:
        return self._run_mutation(
            lambda: delete_plugin_registry_source(
                home=self._app_home,
                storage_provider=self._storage_provider,
                source_id=source_id,
                expected_revision=expected_revision,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                actor_id=LOCAL_OPERATOR_ACTOR_ID,
            )
        )

    def list_catalog(
        self,
        *,
        source_id: str,
        q: str | None,
        page: int,
        page_size: int,
    ) -> PluginRegistryCatalogProjection:
        try:
            result = list_plugin_registry_catalog(
                home=self._app_home,
                storage_provider=self._storage_provider,
                source_id=source_id,
                q=q,
                page=page,
                page_size=page_size,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                actor_id=LOCAL_OPERATOR_ACTOR_ID,
                transport=self._transport,
            )
        except PluginRegistrySourceQueryNotFound:
            raise PluginRegistrySourceEndpointNotFound(
                "plugin registry source was not found."
            ) from None
        except PluginRegistrySourceQueryUnavailable:
            raise PluginRegistrySourceEndpointUnavailable(
                "plugin registry catalog is unavailable."
            ) from None
        except PluginRegistrySourceQueryError:
            raise PluginRegistrySourceEndpointRejected(
                "plugin registry catalog request was rejected."
            ) from None
        return _catalog_projection(result)

    @staticmethod
    def _run_mutation(operation) -> PluginRegistrySourceMutationProjection:
        try:
            result = operation()
        except PluginRegistrySourceCommandOutcomeUnknown:
            raise PluginRegistrySourceEndpointOutcomeUnknown(
                "plugin registry source outcome is unknown."
            ) from None
        except PluginRegistrySourceCommandConflict:
            raise PluginRegistrySourceEndpointConflict(
                "plugin registry source identity or revision conflict."
            ) from None
        except PluginRegistrySourceCommandNotFound:
            raise PluginRegistrySourceEndpointNotFound(
                "plugin registry source was not found."
            ) from None
        except PluginRegistrySourceCommandUnavailable:
            raise PluginRegistrySourceEndpointUnavailable(
                "plugin registry source service is unavailable."
            ) from None
        except PluginRegistrySourceCommandError:
            raise PluginRegistrySourceEndpointRejected(
                "plugin registry source command was rejected."
            ) from None
        return _mutation_projection(result)


def _list_projection(
    result: PluginRegistrySourceListResult,
) -> PluginRegistrySourceListProjection:
    return PluginRegistrySourceListProjection(
        recommended=PluginRegistryRecommendedSourceProjection(
            kind=result.recommended.kind,
            display_name=result.recommended.display_name,
            base_url=result.recommended.base_url,
            allow_insecure_http=result.recommended.allow_insecure_http,
        ),
        acquisition_available=result.acquisition_available,
        acquisition_unavailable_reason=result.acquisition_unavailable_reason,
        sources=tuple(_source_projection(source) for source in result.sources),
    )


def _probe_projection(result: PluginRegistryProbeResult) -> PluginRegistryProbeProjection:
    return PluginRegistryProbeProjection(
        registry_id=result.registry_id,
        registry_name=result.registry_name,
        base_url=result.base_url,
        api_base_url=result.api_base_url,
        protocol_version=result.protocol_version,
        anonymous_access=result.anonymous_access,
        identity_digest=result.identity_digest,
        acquisition_ready=result.acquisition_ready,
        acquisition_available=result.acquisition_available,
        acquisition_unavailable_reason=result.acquisition_unavailable_reason,
        trusted_keys=tuple(_trusted_key_projection(key) for key in result.public_keys),
    )


def _mutation_projection(
    result: PluginRegistrySourceMutationResult,
) -> PluginRegistrySourceMutationProjection:
    return PluginRegistrySourceMutationProjection(
        source=_source_projection(result.source),
        changed=result.changed,
    )


def _source_projection(
    result: PluginRegistrySourceResult,
) -> PluginRegistrySourceProjection:
    return PluginRegistrySourceProjection(
        source_id=result.source_id,
        kind=result.kind,
        registry_id=result.registry_id,
        display_name=result.display_name,
        base_url=result.base_url,
        api_base_url=result.api_base_url,
        protocol_version=result.protocol_version,
        anonymous_access=result.anonymous_access,
        enabled=result.enabled,
        priority=result.priority,
        allow_insecure_http=result.allow_insecure_http,
        identity_digest=result.identity_digest,
        revision=result.revision,
        status=result.status,
        created_at=result.created_at,
        updated_at=result.updated_at,
        deleted_at=result.deleted_at,
        acquisition_ready=result.acquisition_ready,
        acquisition_available=result.acquisition_available,
        acquisition_unavailable_reason=result.acquisition_unavailable_reason,
        trusted_keys=tuple(_trusted_key_projection(key) for key in result.public_keys),
    )


def _trusted_key_projection(
    result: PluginRegistryPublicKeyResult,
) -> PluginRegistryTrustedKeyProjection:
    return PluginRegistryTrustedKeyProjection(
        key_id=result.key_id,
        algorithm=result.algorithm,
        fingerprint=result.fingerprint,
        status=result.status,
    )


def _catalog_projection(
    result: PluginRegistryCatalogPageResult,
) -> PluginRegistryCatalogProjection:
    return PluginRegistryCatalogProjection(
        source_id=result.source_id,
        registry_id=result.registry_id,
        page=result.page,
        page_size=result.page_size,
        total=result.total,
        total_pages=result.total_pages,
        acquisition_available=result.acquisition_available,
        items=tuple(_catalog_item_projection(item) for item in result.items),
    )


def _catalog_item_projection(
    result: PluginRegistryCatalogItemResult,
) -> PluginRegistryCatalogItemProjection:
    return PluginRegistryCatalogItemProjection(
        plugin_id=result.plugin_id,
        display_name=result.display_name,
        summary=result.summary,
        current_version=result.current_version,
        release_channel=result.claimed_release_channel,
        publisher_id=result.publisher.publisher_id,
        publisher_name=result.publisher.display_name,
        publisher_verification=result.publisher.claimed_verification,
        trust_mode=result.claimed_trust_mode,
        verification=result.claimed_verification,
        categories=result.categories,
    )
