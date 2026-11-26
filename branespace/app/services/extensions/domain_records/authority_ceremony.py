from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from branespace.app.services.extensions.domain_records.authority import (
    DomainRecordAuthorityUnavailable,
    core_local_record_storage,
    local_domain_record_authority_coordinate_digest,
    resolve_domain_record_authority,
)
from branespace.app.services.extensions.domain_records.catalog import (
    ActivatedDomainRecordType,
    DomainRecordCatalogUnavailable,
    list_activated_domain_record_types,
)
from branespace.app.services.extensions.management.settings import (
    PluginSettingsCommandValidationError,
    PluginSettingsRevisionConflictError,
    PluginSettingsSnapshotResult,
    PluginSettingsUnavailableError,
    PreparedPluginSettingsReplacement,
    prepare_plugin_settings_replacement,
    seal_domain_record_authority_settings_transition_admission,
)
from branespace.app.services.extensions.management.settings.commands import (
    PluginSettingsContractResolutionError,
    resolve_activated_plugin_settings_schema,
)
from branespace.app.services.extensions.management.settings.queries import (
    plugin_settings_snapshot_result,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.domain_records.external_authority import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCOPE_SCHEMA_ID,
    DomainRecordExternalAuthorityScope,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityKind,
    DomainRecordAuthorityModeDeclaration,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsValidationError,
    validate_plugin_settings_document,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import PermissionValidationError
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrantStatus,
    ScopedPermissionValidationError,
)
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    to_json_compatible,
)
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
    ConversationStorageProvider,
)
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.extensions.plugin_settings import PluginSettingsStore
from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.kernel.ports.substrate.transactions import (
    TransactionError,
    TransactionOutcomeUnknownError,
    TransactionScope,
)
from branespace.kernel.services.extensions.plugin_settings import (
    PluginSettingsPersistenceError,
    PluginSettingsSchemaDriftError,
    PluginSettingsService,
)
from branespace.kernel.services.extensions.plugin_settings import (
    PluginSettingsRevisionConflictError as KernelPluginSettingsRevisionConflictError,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService

DOMAIN_RECORD_AUTHORITY_DISCLOSURE_CODES = (
    "remote_canonical_ownership",
    "user_owned_remote_egress",
    "remote_record_mutation",
    "no_synchronization",
    "dataset_switch",
)

_ATOMIC_CEREMONY_ERRORS = (
    EventValidationError,
    PluginSettingsPersistenceError,
    PluginSettingsSchemaDriftError,
    PluginConfigurationStorageError,
    PluginSettingsValidationError,
    PermissionValidationError,
    ValueError,
    ScopedPermissionValidationError,
    TransactionError,
    ConversationStorageError,
    DomainRecordAuthorityUnavailable,
    ScopedPermissionGrantReadError,
)


class DomainRecordAuthorityCeremonyError(RuntimeError):
    pass


class DomainRecordAuthorityCeremonyNotFound(DomainRecordAuthorityCeremonyError):
    pass


class DomainRecordAuthorityCeremonyRejected(DomainRecordAuthorityCeremonyError):
    pass


class DomainRecordAuthorityCeremonyConflict(DomainRecordAuthorityCeremonyError):
    pass


class DomainRecordAuthorityCeremonyUnavailable(DomainRecordAuthorityCeremonyError):
    pass


@dataclass(frozen=True, slots=True)
class DomainRecordAuthorityModeInspection:
    mode_id: str
    kind: str
    selected: bool
    ready: bool
    blocker_codes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DomainRecordAuthorityInspection:
    plugin_id: str
    plugin_version: str
    manifest_digest: str
    settings_revision: str | None
    selected_mode_id: str
    record_type_ids: tuple[str, ...]
    disclosure_codes: tuple[str, ...]
    modes: tuple[DomainRecordAuthorityModeInspection, ...]
    authority_scope_digest: str | None = None


class ExternalDomainRecordRouteInspection(Protocol):
    ready: bool
    blocker_codes: tuple[str, ...]
    scope: DomainRecordExternalAuthorityScope | None


class ExternalDomainRecordRouteInspector(Protocol):
    def __call__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[Path],
        mounted_runtime: Any,
        declaring_plugin_id: str,
        authority_mode_id: str,
        settings_revision: str | None,
        vault: SecretVault,
    ) -> ExternalDomainRecordRouteInspection: ...


class DomainRecordAuthorityCeremony:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[Path],
        mounted_runtime: Any,
        storage_provider: ConversationStorageProvider,
        vault: SecretVault,
        route_inspector: ExternalDomainRecordRouteInspector,
    ) -> None:
        if storage_provider is None:
            raise ValueError("Core storage provider is required for authority selection.")
        self._app_home = resolve_home(app_home)
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._mounted_runtime = mounted_runtime
        self._storage_provider = storage_provider
        self._vault = vault
        self._route_inspector = route_inspector
        self._record_storage = None

    def list(self) -> tuple[DomainRecordAuthorityInspection, ...]:
        with self._inspection_snapshot() as session:
            grouped = self._authority_plugins(storage_session=session)
            return tuple(
                self._inspect_records(grouped[plugin_id], storage_session=session)
                for plugin_id in sorted(grouped)
            )

    def inspect(self, *, plugin_id: str) -> DomainRecordAuthorityInspection:
        with self._inspection_snapshot() as session:
            records = self._authority_plugins(
                include_implicit_local=True, storage_session=session
            ).get(plugin_id)
            if records is None:
                raise DomainRecordAuthorityCeremonyNotFound(
                    "Domain-record authority declaration was not found."
                )
            return self._inspect_records(records, storage_session=session)

    def _storage(self):
        if self._record_storage is None:
            self._record_storage = core_local_record_storage(
                self._app_home,
                provider=self._storage_provider,
                mounted_runtime=(
                    self._mounted_runtime
                    if type(self._mounted_runtime) is MountedPluginRuntime
                    else None
                ),
                source_roots=self._plugin_source_roots,
            )
        return self._record_storage

    @contextmanager
    def _inspection_snapshot(self):
        try:
            storage = self._storage()
            with storage.snapshot() as session:
                yield session
        except DomainRecordAuthorityUnavailable as exc:
            raise DomainRecordAuthorityCeremonyUnavailable(
                "Domain-record authority storage is unavailable."
            ) from exc

    @contextmanager
    def _selection_transaction(self):
        storage = self._storage()
        with (
            storage.open() as session,
            storage.transaction(session) as scope,
        ):
            yield session, scope

    def select_external(
        self,
        *,
        plugin_id: str,
        expected_settings_revision: str | None,
        mode_id: str,
        authorize_exact_scope: bool,
    ) -> DomainRecordAuthorityInspection:
        if authorize_exact_scope is not True:
            raise DomainRecordAuthorityCeremonyRejected(
                "Exact external domain-record authority was not authorized."
            )
        with self._inspection_snapshot() as session:
            records = self._require_records(plugin_id, storage_session=session)
            anchor = records[0]
            snapshot = self._settings(anchor, storage_session=session)
            current = resolve_domain_record_authority(
                app_home=self._app_home, activated=anchor, storage_session=session
            )
        mode = _mode(anchor, mode_id)
        if mode.kind is not DomainRecordAuthorityKind.EXTERNAL_PROVIDER:
            raise DomainRecordAuthorityCeremonyRejected(
                "The selected authority mode is not external."
            )
        current_revision = None if snapshot is None else snapshot.revision
        if current_revision != expected_settings_revision:
            raise DomainRecordAuthorityCeremonyConflict(
                "Domain-record authority settings revision conflicted."
            )
        try:
            proposed = _replace_selector(
                {} if snapshot is None else snapshot.settings,
                pointer=anchor.authority.selector_setting,
                value=mode.id,
                create_missing=snapshot is None,
            )
            self._validate_settings_candidate(anchor=anchor, settings=proposed)
        except DomainRecordAuthorityCeremonyUnavailable:
            raise
        except PluginSettingsValidationError as exc:
            raise DomainRecordAuthorityCeremonyRejected(
                "Plugin settings must be completed before external authority can be selected."
            ) from exc
        candidate = self._inspect_route(
            plugin_id=plugin_id,
            mode_id=mode.id,
            settings_revision=None,
        )
        if not candidate.ready:
            raise DomainRecordAuthorityCeremonyRejected(
                "External domain-record authority prerequisites are incomplete."
            )

        prepared = None
        if current.mode.id != mode.id:
            prepared = self._prepare_selection(
                anchor=anchor,
                current=current,
                snapshot=snapshot,
                proposed=proposed,
                mode_id=mode.id,
            )
        self._commit_external_selection(
            plugin_id=plugin_id,
            mode_id=mode.id,
            snapshot=snapshot,
            prepared=prepared,
        )
        return self.inspect(plugin_id=plugin_id)

    def select_local(
        self,
        *,
        plugin_id: str,
        expected_settings_revision: str | None,
    ) -> DomainRecordAuthorityInspection:
        with self._inspection_snapshot() as session:
            records = self._require_records(plugin_id, storage_session=session)
            anchor = records[0]
            snapshot = self._settings(anchor, storage_session=session)
            current = resolve_domain_record_authority(
                app_home=self._app_home, activated=anchor, storage_session=session
            )
        local = _local_mode(anchor)
        if local.kind is not DomainRecordAuthorityKind.CORE_LOCAL:
            raise DomainRecordAuthorityCeremonyUnavailable(
                "The selected local domain-record authority is unavailable."
            )
        current_revision = None if snapshot is None else snapshot.revision
        if current_revision != expected_settings_revision:
            raise DomainRecordAuthorityCeremonyConflict(
                "Domain-record authority settings revision conflicted."
            )
        prepared = None
        if current.mode.id != local.id:
            if snapshot is None:
                raise DomainRecordAuthorityCeremonyUnavailable(
                    "Domain-record authority settings are unavailable."
                )
            proposed = _replace_selector(
                snapshot.settings,
                pointer=anchor.authority.selector_setting,
                value=local.id,
            )
            prepared = self._prepare_selection(
                anchor=anchor,
                current=current,
                snapshot=snapshot,
                proposed=proposed,
                mode_id=local.id,
            )
        self._commit_local_selection(
            plugin_id=plugin_id,
            snapshot=snapshot,
            prepared=prepared,
        )
        return self.inspect(plugin_id=plugin_id)

    def _prepare_selection(self, *, anchor, current, snapshot, proposed, mode_id):
        revision = None if snapshot is None else snapshot.revision
        admission = seal_domain_record_authority_settings_transition_admission(
            plugin_id=anchor.declaring_plugin_id,
            plugin_version=_required(anchor.plugin_version),
            manifest_digest=_required(anchor.manifest_digest),
            authority_declaration_digest=_required(anchor.authority_digest),
            expected_revision=revision,
            from_mode_id=current.mode.id,
            to_mode_id=mode_id,
            proposed_settings=proposed,
        )
        try:
            return prepare_plugin_settings_replacement(
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                plugin_id=anchor.declaring_plugin_id,
                settings=proposed,
                expected_revision=revision,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                domain_record_authority_transition_admission=admission,
                storage_provider=self._storage().provider,
            )
        except PluginSettingsRevisionConflictError as exc:
            raise DomainRecordAuthorityCeremonyConflict(
                "Domain-record authority settings revision conflicted."
            ) from exc
        except PluginSettingsCommandValidationError as exc:
            raise DomainRecordAuthorityCeremonyRejected(
                "Domain-record authority selection was rejected."
            ) from exc
        except PluginSettingsUnavailableError as exc:
            raise DomainRecordAuthorityCeremonyUnavailable(
                "Domain-record authority settings are unavailable."
            ) from exc

    def _commit_external_selection(
        self,
        *,
        plugin_id: str,
        mode_id: str,
        snapshot: PluginSettingsSnapshotResult | None,
        prepared: PreparedPluginSettingsReplacement | None,
    ) -> None:
        try:
            with self._selection_transaction() as (session, scope):
                settings_store = session.settings
                settings_service = PluginSettingsService(
                    settings=settings_store,
                    events=session.events,
                    transactions=session.transactions,
                )
                grant_service = ScopedPermissionGrantService(
                    grants=session.scoped_permissions,
                    events=session.events,
                    transactions=session.transactions,
                )
                if prepared is None:
                    if snapshot is None:
                        raise DomainRecordAuthorityCeremonyUnavailable(
                            "External domain-record authority settings are unavailable."
                        )
                    _require_current_settings_snapshot(
                        settings_store=settings_store,
                        plugin_id=plugin_id,
                        expected=snapshot,
                    )
                    selected_revision = snapshot.revision
                else:
                    persisted = settings_service.replace_in_current_transaction(
                        scope=scope,
                        schema_artifact=prepared.schema_artifact,
                        document=prepared.document,
                        expected_revision=prepared.expected_revision,
                        actor_id=None,
                        current_schema_artifact=session.settings_schema_reader(
                            prepared.schema_current_resolver
                        ),
                    )
                    selected_revision = persisted.revision

                selected = self._inspect_route(
                    plugin_id=plugin_id,
                    mode_id=mode_id,
                    settings_revision=selected_revision,
                )
                if not selected.ready or selected.scope is None:
                    raise DomainRecordAuthorityCeremonyUnavailable(
                        "External domain-record authority could not be sealed after selection."
                    )
                grant_service.grant_in_current_transaction(
                    scope=scope,
                    caller_plugin_id=plugin_id,
                    capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
                    risk_class=DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
                    authority_scope_schema_id=selected.scope.schema_id,
                    authority_scope=selected.scope.payload,
                    authority_scope_digest=selected.scope.digest,
                    actor_id=None,
                )
                _revoke_external_grants_in_current_transaction(
                    grants=session.scoped_permissions,
                    service=grant_service,
                    scope=scope,
                    plugin_id=plugin_id,
                    keep_scope_digest=selected.scope.digest,
                )
        except KernelPluginSettingsRevisionConflictError as exc:
            raise DomainRecordAuthorityCeremonyConflict(
                "Domain-record authority settings revision conflicted."
            ) from exc
        except DomainRecordAuthorityCeremonyError:
            raise
        except TransactionOutcomeUnknownError:
            raise
        except _ATOMIC_CEREMONY_ERRORS as exc:
            raise DomainRecordAuthorityCeremonyUnavailable(
                "Domain-record authority selection could not be committed."
            ) from exc

    def _commit_local_selection(
        self,
        *,
        plugin_id: str,
        snapshot: PluginSettingsSnapshotResult | None,
        prepared: PreparedPluginSettingsReplacement | None,
    ) -> None:
        try:
            with self._selection_transaction() as (session, scope):
                settings_store = session.settings
                grant_service = ScopedPermissionGrantService(
                    grants=session.scoped_permissions,
                    events=session.events,
                    transactions=session.transactions,
                )
                if prepared is None:
                    _require_current_settings_snapshot(
                        settings_store=settings_store,
                        plugin_id=plugin_id,
                        expected=snapshot,
                    )
                else:
                    PluginSettingsService(
                        settings=settings_store,
                        events=session.events,
                        transactions=session.transactions,
                    ).replace_in_current_transaction(
                        scope=scope,
                        schema_artifact=prepared.schema_artifact,
                        document=prepared.document,
                        expected_revision=prepared.expected_revision,
                        actor_id=None,
                        current_schema_artifact=session.settings_schema_reader(
                            prepared.schema_current_resolver
                        ),
                    )
                _revoke_external_grants_in_current_transaction(
                    grants=session.scoped_permissions,
                    service=grant_service,
                    scope=scope,
                    plugin_id=plugin_id,
                    keep_scope_digest=None,
                )
        except KernelPluginSettingsRevisionConflictError as exc:
            raise DomainRecordAuthorityCeremonyConflict(
                "Domain-record authority settings revision conflicted."
            ) from exc
        except DomainRecordAuthorityCeremonyError:
            raise
        except TransactionOutcomeUnknownError:
            raise
        except _ATOMIC_CEREMONY_ERRORS as exc:
            raise DomainRecordAuthorityCeremonyUnavailable(
                "Domain-record authority selection could not be committed."
            ) from exc

    def _inspect_records(
        self,
        records: tuple[ActivatedDomainRecordType, ...],
        *,
        storage_session,
    ) -> DomainRecordAuthorityInspection:
        anchor = records[0]
        try:
            resolved = resolve_domain_record_authority(
                app_home=self._app_home, activated=anchor, storage_session=storage_session
            )
        except DomainRecordAuthorityUnavailable as exc:
            raise DomainRecordAuthorityCeremonyUnavailable(str(exc)) from exc
        if anchor.authority is None:
            return DomainRecordAuthorityInspection(
                plugin_id=anchor.declaring_plugin_id,
                plugin_version=_required(anchor.plugin_version),
                manifest_digest=_required(anchor.manifest_digest),
                settings_revision=None,
                selected_mode_id=resolved.mode.id,
                record_type_ids=tuple(record.declaration.record_type_id for record in records),
                disclosure_codes=DOMAIN_RECORD_AUTHORITY_DISCLOSURE_CODES,
                modes=(
                    DomainRecordAuthorityModeInspection(
                        mode_id=resolved.mode.id,
                        kind=resolved.mode.kind.value,
                        selected=True,
                        ready=True,
                        blocker_codes=(),
                    ),
                ),
                authority_scope_digest=local_domain_record_authority_coordinate_digest(
                    records,
                    selected=resolved,
                ),
            )
        settings = self._settings(anchor, storage_session=storage_session)
        modes: list[DomainRecordAuthorityModeInspection] = []
        scope_digest = (
            local_domain_record_authority_coordinate_digest(records, selected=resolved)
            if resolved.is_core_local
            else None
        )
        for mode in anchor.authority.modes:
            selected = mode.id == resolved.mode.id
            if mode.kind is DomainRecordAuthorityKind.CORE_LOCAL:
                modes.append(
                    DomainRecordAuthorityModeInspection(
                        mode_id=mode.id,
                        kind=mode.kind.value,
                        selected=selected,
                        ready=True,
                        blocker_codes=(),
                    )
                )
                continue
            if mode.kind is DomainRecordAuthorityKind.PLUGIN_LOCAL_PROVIDER:
                modes.append(
                    DomainRecordAuthorityModeInspection(
                        mode_id=mode.id,
                        kind=mode.kind.value,
                        selected=selected,
                        ready=False,
                        blocker_codes=("runtime_unavailable",),
                    )
                )
                continue
            route = self._inspect_route(
                plugin_id=anchor.declaring_plugin_id,
                mode_id=mode.id,
                settings_revision=(resolved.settings_revision if selected else None),
                storage_session=storage_session,
            )
            if selected and route.scope is not None:
                scope_digest = route.scope.digest
            blockers = list(_authority_readiness_blocker_codes(route.blocker_codes))
            if settings is None and not self._selector_only_settings_are_valid(
                anchor=anchor,
                mode_id=mode.id,
            ):
                blockers.append("settings_required")
            if (
                selected
                and route.scope is not None
                and not self._scope_is_active(
                    plugin_id=anchor.declaring_plugin_id,
                    scope=route.scope,
                    storage_session=storage_session,
                )
            ):
                blockers.append("authorization_required")
            modes.append(
                DomainRecordAuthorityModeInspection(
                    mode_id=mode.id,
                    kind=mode.kind.value,
                    selected=selected,
                    ready=not blockers,
                    blocker_codes=tuple(dict.fromkeys(blockers)),
                )
            )
        return DomainRecordAuthorityInspection(
            plugin_id=anchor.declaring_plugin_id,
            plugin_version=_required(anchor.plugin_version),
            manifest_digest=_required(anchor.manifest_digest),
            settings_revision=None if settings is None else settings.revision,
            selected_mode_id=resolved.mode.id,
            record_type_ids=tuple(record.declaration.record_type_id for record in records),
            disclosure_codes=DOMAIN_RECORD_AUTHORITY_DISCLOSURE_CODES,
            modes=tuple(modes),
            authority_scope_digest=scope_digest,
        )

    def _authority_plugins(
        self,
        *,
        include_implicit_local: bool = False,
        storage_session,
    ) -> dict[str, tuple[ActivatedDomainRecordType, ...]]:
        try:
            publication = None
            if type(self._mounted_runtime) is MountedPluginRuntime:
                publication = self._mounted_runtime.loading_result_for_host(
                    app_home=self._app_home,
                    source_roots=self._plugin_source_roots,
                )._publication_metadata
                if (
                    publication is not None
                    and publication.storage_provider is not self._storage().provider
                ):
                    raise DomainRecordCatalogUnavailable("Record storage owner changed.")
            catalog = list_activated_domain_record_types(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                storage_session=storage_session,
                publication=publication,
            )
        except DomainRecordCatalogUnavailable as exc:
            raise DomainRecordAuthorityCeremonyUnavailable(
                "Activated domain-record authority declarations are unavailable."
            ) from exc
        grouped: dict[str, list[ActivatedDomainRecordType]] = {}
        for record in catalog:
            if record.authority is not None or include_implicit_local:
                grouped.setdefault(record.declaring_plugin_id, []).append(record)
        return {
            plugin_id: tuple(sorted(records, key=lambda item: item.declaration.record_type_id))
            for plugin_id, records in grouped.items()
        }

    def _require_records(
        self, plugin_id: str, *, storage_session
    ) -> tuple[ActivatedDomainRecordType, ...]:
        records = self._authority_plugins(storage_session=storage_session).get(plugin_id)
        if records is None:
            raise DomainRecordAuthorityCeremonyNotFound(
                "Domain-record authority declaration was not found."
            )
        return records

    def _settings(self, anchor: ActivatedDomainRecordType, *, storage_session):
        try:
            current = storage_session.settings.get(plugin_id=anchor.declaring_plugin_id)
            snapshot = None if current is None else plugin_settings_snapshot_result(current)
        except (PluginConfigurationStorageError, ConversationStorageError, ValueError) as exc:
            raise DomainRecordAuthorityCeremonyUnavailable(
                "Domain-record authority settings are unavailable."
            ) from exc
        if snapshot is None:
            return None
        if (
            snapshot.plugin_version != anchor.plugin_version
            or snapshot.manifest_digest != anchor.manifest_digest
        ):
            raise DomainRecordAuthorityCeremonyUnavailable(
                "Domain-record authority settings do not match the activated release."
            )
        return snapshot

    def _validate_settings_candidate(
        self,
        *,
        anchor: ActivatedDomainRecordType,
        settings: Mapping[str, Any],
    ) -> None:
        try:
            artifact = resolve_activated_plugin_settings_schema(
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                plugin_id=anchor.declaring_plugin_id,
                storage_provider=self._storage().provider,
            )
        except PluginSettingsContractResolutionError as exc:
            raise DomainRecordAuthorityCeremonyUnavailable(
                "Domain-record authority settings contract is unavailable."
            ) from exc
        if (
            artifact.plugin_version != anchor.plugin_version
            or artifact.manifest_digest != anchor.manifest_digest
        ):
            raise DomainRecordAuthorityCeremonyUnavailable(
                "Domain-record authority settings do not match the activated release."
            )
        validate_plugin_settings_document(settings, artifact.schema)

    def _selector_only_settings_are_valid(
        self,
        *,
        anchor: ActivatedDomainRecordType,
        mode_id: str,
    ) -> bool:
        try:
            proposed = _replace_selector(
                {},
                pointer=anchor.authority.selector_setting,
                value=mode_id,
                create_missing=True,
            )
            self._validate_settings_candidate(anchor=anchor, settings=proposed)
        except PluginSettingsValidationError:
            return False
        return True

    def _inspect_route(
        self,
        *,
        plugin_id: str,
        mode_id: str,
        settings_revision: str | None,
        storage_session=None,
    ) -> ExternalDomainRecordRouteInspection:
        try:
            from .external_authority import inspect_external_domain_record_route

            selected = (
                {"storage_session": storage_session, "_record_storage": self._storage()}
                if (
                    storage_session is not None
                    and self._route_inspector is inspect_external_domain_record_route
                )
                else {}
            )
            return self._route_inspector(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                mounted_runtime=self._mounted_runtime,
                declaring_plugin_id=plugin_id,
                authority_mode_id=mode_id,
                settings_revision=settings_revision,
                vault=self._vault,
                **selected,
            )
        except Exception as exc:
            raise DomainRecordAuthorityCeremonyUnavailable(
                "External domain-record authority route is unavailable."
            ) from exc

    def _scope_is_active(
        self,
        *,
        plugin_id: str,
        scope: DomainRecordExternalAuthorityScope,
        storage_session,
    ) -> bool:
        try:
            grant, _ = storage_session.scoped_permissions.get_current_with_event_revision(
                caller_plugin_id=plugin_id,
                capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
                risk_class=DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
                authority_scope_schema_id=scope.schema_id,
                authority_scope_digest=scope.digest,
            )
        except ScopedPermissionGrantReadError as exc:
            raise DomainRecordAuthorityCeremonyUnavailable(
                "External domain-record authority grant is unavailable."
            ) from exc
        return (
            grant is not None
            and grant.status is ScopedPermissionGrantStatus.ACTIVE
            and grant.authority_scope == scope.payload
        )


def _require_current_settings_snapshot(
    *,
    settings_store: PluginSettingsStore,
    plugin_id: str,
    expected: PluginSettingsSnapshotResult | None,
) -> None:
    current = settings_store.get(plugin_id=plugin_id)
    expected_revision = None if expected is None else expected.revision
    current_revision = None if current is None else current.revision
    if current_revision != expected_revision:
        raise KernelPluginSettingsRevisionConflictError(
            "plugin settings revision is no longer current."
        )
    if expected is None:
        return
    if current is None or (
        current.plugin_id != expected.plugin_id
        or current.plugin_version != expected.plugin_version
        or current.manifest_digest != expected.manifest_digest
        or current.settings != expected.settings
    ):
        raise PluginSettingsPersistenceError(
            "plugin settings projection no longer matches its revision."
        )


def _revoke_external_grants_in_current_transaction(
    *,
    grants: Any,
    service: ScopedPermissionGrantService,
    scope: TransactionScope,
    plugin_id: str,
    keep_scope_digest: str | None,
) -> None:
    # Revoke bounded pages inside the same writer. The exact schema predicate
    # precedes LIMIT, so unrelated grants cannot hide a later eligible page.
    while True:
        active = grants.list_current_grants(
            caller_plugin_id=plugin_id,
            capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
            risk_class=DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCOPE_SCHEMA_ID,
            status=ScopedPermissionGrantStatus.ACTIVE,
            limit=128,
        )
        for grant in active:
            if grant.authority_scope_digest == keep_scope_digest:
                continue
            service.revoke_in_current_transaction(
                scope=scope,
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                authority_scope_schema_id=grant.authority_scope_schema_id,
                authority_scope_digest=grant.authority_scope_digest,
                actor_id=None,
            )
        if len(active) < 128:
            return


def _mode(
    anchor: ActivatedDomainRecordType,
    mode_id: str,
) -> DomainRecordAuthorityModeDeclaration:
    matches = tuple(mode for mode in anchor.authority.modes if mode.id == mode_id)
    if len(matches) != 1:
        raise DomainRecordAuthorityCeremonyRejected("Domain-record authority mode was not found.")
    return matches[0]


def _local_mode(anchor: ActivatedDomainRecordType) -> DomainRecordAuthorityModeDeclaration:
    matches = tuple(
        mode
        for mode in anchor.authority.modes
        if mode.kind
        in {
            DomainRecordAuthorityKind.CORE_LOCAL,
            DomainRecordAuthorityKind.PLUGIN_LOCAL_PROVIDER,
        }
    )
    if len(matches) != 1:
        raise DomainRecordAuthorityCeremonyUnavailable(
            "Local domain-record authority mode is unavailable."
        )
    return matches[0]


def _replace_selector(
    settings: Mapping[str, Any],
    *,
    pointer: str,
    value: str,
    create_missing: bool = False,
) -> Mapping[str, Any]:
    try:
        compatible = to_json_compatible(settings)
    except JsonValueValidationError as exc:
        raise DomainRecordAuthorityCeremonyUnavailable(
            "Domain-record authority settings are invalid."
        ) from exc
    if not isinstance(compatible, dict):
        raise DomainRecordAuthorityCeremonyUnavailable(
            "Domain-record authority settings are invalid."
        )
    if not pointer.startswith("/"):
        raise DomainRecordAuthorityCeremonyUnavailable(
            "Domain-record authority selector is invalid."
        )
    tokens = tuple(token.replace("~1", "/").replace("~0", "~") for token in pointer[1:].split("/"))
    if not tokens or any(not token for token in tokens):
        raise DomainRecordAuthorityCeremonyUnavailable(
            "Domain-record authority selector is invalid."
        )
    cursor = compatible
    for token in tokens[:-1]:
        nested = cursor.get(token)
        if nested is None and create_missing:
            nested = {}
            cursor[token] = nested
        if not isinstance(nested, dict):
            raise DomainRecordAuthorityCeremonyUnavailable(
                "Domain-record authority selector is unavailable."
            )
        cursor = nested
    if tokens[-1] not in cursor and not create_missing:
        raise DomainRecordAuthorityCeremonyUnavailable(
            "Domain-record authority selector is unavailable."
        )
    cursor[tokens[-1]] = value
    return compatible


def _required(value: str | None) -> str:
    if not isinstance(value, str) or not value:
        raise DomainRecordAuthorityCeremonyUnavailable(
            "Activated domain-record authority identity is unavailable."
        )
    return value


def _authority_readiness_blocker_codes(codes: Iterable[str]) -> tuple[str, ...]:
    public_codes = {
        "activation": "runtime_unavailable",
        "authority_mode": "release_mismatch",
        "runtime_route": "runtime_unavailable",
        "runtime_descriptor": "release_mismatch",
        "connection": "connection_unavailable",
        "required_secret": "credential_required",
        "settings_revision": "release_mismatch",
        "scope": "runtime_unavailable",
    }
    return tuple(dict.fromkeys(public_codes.get(code, code) for code in codes))


__all__ = tuple(name for name in globals() if name.startswith("DomainRecordAuthority"))
