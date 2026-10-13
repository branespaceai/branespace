from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.domain_records.authority_ceremony import (
    DomainRecordAuthorityCeremony,
    DomainRecordAuthorityCeremonyConflict,
    DomainRecordAuthorityCeremonyNotFound,
    DomainRecordAuthorityCeremonyRejected,
    DomainRecordAuthorityCeremonyUnavailable,
    DomainRecordAuthorityInspection,
)
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.surfaces.http.features.extensions.domain_record_authorities.contracts import (
    DomainRecordAuthorityEndpointConflict,
    DomainRecordAuthorityEndpointNotFound,
    DomainRecordAuthorityEndpointOutcomeUnknown,
    DomainRecordAuthorityEndpointRejected,
    DomainRecordAuthorityEndpointUnavailable,
    DomainRecordAuthorityListProjection,
    DomainRecordAuthorityModeProjection,
    DomainRecordAuthorityProjection,
)


class AppDomainRecordAuthorityEndpoint:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[Path],
        mounted_runtime: Any,
        storage_provider: ConversationStorageProvider,
        vault: SecretVault | None = None,
        route_inspector: Any | None = None,
    ) -> None:
        if route_inspector is None:
            from branespace.app.services.extensions.domain_records.external_authority import (
                inspect_external_domain_record_route,
            )

            route_inspector = inspect_external_domain_record_route
        self._ceremony = DomainRecordAuthorityCeremony(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            storage_provider=storage_provider,
            vault=vault if vault is not None else default_secret_vault_registry(),
            route_inspector=route_inspector,
        )

    def list_authorities(self) -> DomainRecordAuthorityListProjection:
        try:
            inspections = self._ceremony.list()
        except DomainRecordAuthorityCeremonyUnavailable as exc:
            raise DomainRecordAuthorityEndpointUnavailable(str(exc)) from None
        return DomainRecordAuthorityListProjection(
            authorities=tuple(_projection(inspection) for inspection in inspections)
        )

    def inspect(self, *, plugin_id: str) -> DomainRecordAuthorityProjection:
        return self._call(lambda: self._ceremony.inspect(plugin_id=plugin_id))

    def select_external(
        self,
        *,
        plugin_id: str,
        expected_settings_revision: str | None,
        mode_id: str,
        authorize_exact_scope: bool,
    ) -> DomainRecordAuthorityProjection:
        return self._call(
            lambda: self._ceremony.select_external(
                plugin_id=plugin_id,
                expected_settings_revision=expected_settings_revision,
                mode_id=mode_id,
                authorize_exact_scope=authorize_exact_scope,
            )
        )

    def select_local(
        self,
        *,
        plugin_id: str,
        expected_settings_revision: str | None,
    ) -> DomainRecordAuthorityProjection:
        return self._call(
            lambda: self._ceremony.select_local(
                plugin_id=plugin_id,
                expected_settings_revision=expected_settings_revision,
            )
        )

    def _call(self, operation) -> DomainRecordAuthorityProjection:
        try:
            return _projection(operation())
        except TransactionOutcomeUnknownError:
            raise DomainRecordAuthorityEndpointOutcomeUnknown from None
        except DomainRecordAuthorityCeremonyNotFound as exc:
            raise DomainRecordAuthorityEndpointNotFound(str(exc)) from None
        except DomainRecordAuthorityCeremonyRejected as exc:
            raise DomainRecordAuthorityEndpointRejected(str(exc)) from None
        except DomainRecordAuthorityCeremonyConflict as exc:
            raise DomainRecordAuthorityEndpointConflict(str(exc)) from None
        except DomainRecordAuthorityCeremonyUnavailable as exc:
            raise DomainRecordAuthorityEndpointUnavailable(str(exc)) from None


def _projection(
    inspection: DomainRecordAuthorityInspection,
) -> DomainRecordAuthorityProjection:
    return DomainRecordAuthorityProjection(
        plugin_id=inspection.plugin_id,
        plugin_version=inspection.plugin_version,
        manifest_digest=inspection.manifest_digest,
        settings_revision=inspection.settings_revision,
        authority_scope_digest=inspection.authority_scope_digest,
        selected_mode_id=inspection.selected_mode_id,
        record_type_ids=inspection.record_type_ids,
        disclosure_codes=inspection.disclosure_codes,
        modes=tuple(
            DomainRecordAuthorityModeProjection(
                mode_id=mode.mode_id,
                kind=mode.kind,
                selected=mode.selected,
                ready=mode.ready,
                blocker_codes=mode.blocker_codes,
            )
            for mode in inspection.modes
        ),
    )


__all__ = ("AppDomainRecordAuthorityEndpoint",)
