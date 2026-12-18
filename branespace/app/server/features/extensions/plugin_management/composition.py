from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.server.application.update_preparation import ServerUpdatePreparationUnavailable
from branespace.app.services.extensions.management.activated_contracts import (
    ActivatedPluginContractCatalogResult,
    list_activated_plugin_contracts,
)
from branespace.app.services.extensions.management.contract_inspection import (
    PluginContractCatalogResult,
    PluginContractProjectionLimitExceeded,
    list_plugin_contracts,
)
from branespace.app.services.extensions.management.lifecycle import (
    PluginActivationCommandError,
    PluginActivationCommandResult,
    PluginInstallError,
    PluginInstallResult,
    PluginLifecycleChangeError,
    PluginLifecycleChangeResult,
    PluginLifecycleExpectedIdentity,
    PluginListResult,
    PluginPreflightResult,
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
    preflight_plugins,
    uninstall_plugin,
)
from branespace.app.services.extensions.management.lifecycle import (
    PluginLifecycleIdentityConflict as AppPluginLifecycleIdentityConflict,
)
from branespace.app.services.extensions.management.lifecycle.activity import (
    selected_agent_activity_reader,
)
from branespace.app.services.extensions.management.lifecycle.admission import (
    PluginLifecycleAdmission,
    PluginLifecycleAdmissionUnavailable,
    PluginLifecycleAgentActivity,
)
from branespace.app.services.extensions.management.lifecycle.preview import read_plugin_preview
from branespace.app.services.extensions.management.lifecycle.queries import (
    configuration_facts_for_home,
    project_plugin_list,
)
from branespace.app.services.extensions.management.lifecycle.record_preparation import (
    RecordPreparationRecoveryUnsupported,
)
from branespace.app.services.extensions.management.settings import (
    PluginSettingsCommandValidationError,
    PluginSettingsNotFoundError,
    PluginSettingsQueryError,
    PluginSettingsReleaseReviewError,
    PluginSettingsRevisionConflictError,
    PluginSettingsSnapshotResult,
    PluginSettingsUnavailableError,
    get_plugin_settings,
    list_plugin_settings,
    replace_plugin_settings,
)
from branespace.app.services.extensions.registry_acquisition import sources as registry_sources
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadState,
    current_runtime_loading_result,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable
from branespace.kernel.domain.extensions.plugins import PluginLifecycleRecord
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.ports.extensions.configuration import PluginConfigurationProvider
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.extensions.plugins.activation import (
    ACTIVATION_RECORD_SCHEMA_REQUIRED,
    manifest_contract_digest,
)
from branespace.surfaces.http.features.extensions.plugin_management.contracts import (
    ActivatedCapabilityDeclarationProjection,
    ActivatedContractSourceConflictProjection,
    ActivatedContractSourceErrorProjection,
    ActivatedPluginConnectionTypeProjection,
    ActivatedPluginContractCatalogProjection,
    ActivatedPluginContractDeclarationProjection,
    ActivatedPluginProjection,
    ActivatedPluginSettingsSchemaProjection,
    CapabilityContractDiagnosticProjection,
    CapabilityContractPackageProjection,
    CapabilityContractReferenceProjection,
    PluginActivationCommandProjection,
    PluginContractCatalogProjection,
    PluginContractCatalogProjectionLimitExceeded,
    PluginContractDeclarationProjection,
    PluginContractSourceConflictProjection,
    PluginContractSourceErrorProjection,
    PluginInstallCommandProjection,
    PluginLifecycleAgentActivityRejected,
    PluginLifecycleChangeProjection,
    PluginLifecycleCommandRejected,
    PluginLifecycleIdentityConflict,
    PluginListEntryProjection,
    PluginListProjection,
    PluginPreflightBlockerProjection,
    PluginPreflightEntryProjection,
    PluginPreflightProjection,
    PluginPreviewContentProjection,
    PluginPreviewProjection,
    PluginRecordPreparationProjection,
    PluginSettingsListProjection,
    PluginSettingsNotFound,
    PluginSettingsOutcomeUnknown,
    PluginSettingsProjection,
    PluginSettingsReleaseReviewRequired,
    PluginSettingsRevisionConflict,
    PluginSettingsUnavailable,
    PluginSettingsValidationRejected,
    PluginSourceConflictProjection,
    PluginSourceErrorProjection,
)

LOCAL_HTTP_PLUGIN_LIFECYCLE_ACTOR_ID = "local.node.operator"


class AppActivatedPluginContractReader:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        storage_provider: PluginConfigurationProvider | None = None,
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._storage_provider = storage_provider

    def list_activated_plugin_contracts(self) -> ActivatedPluginContractCatalogProjection:
        return activated_plugin_contract_catalog_projection_from_result(
            list_activated_plugin_contracts(
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                storage_provider=self._storage_provider,
            )
        )


def activated_plugin_contract_catalog_projection_from_result(
    result: ActivatedPluginContractCatalogResult,
) -> ActivatedPluginContractCatalogProjection:
    return ActivatedPluginContractCatalogProjection(
        source_roots=tuple(str(root) for root in result.source_roots),
        source_discovered_count=result.source_discovered_count,
        source_error_count=result.source_error_count,
        source_conflict_count=result.source_conflict_count,
        source_errors=tuple(
            ActivatedContractSourceErrorProjection(
                manifest_path=error.manifest_path,
                message=error.message,
            )
            for error in result.source_errors
        ),
        source_conflicts=tuple(
            ActivatedContractSourceConflictProjection(
                canonical_id=conflict.canonical_id,
                manifest_paths=conflict.manifest_paths,
            )
            for conflict in result.source_conflicts
        ),
        lifecycle_record_count=result.lifecycle_record_count,
        lifecycle_error=result.lifecycle_error,
        activation_error=result.activation_error,
        activated_plugin_count=result.activated_plugin_count,
        activated_plugins=tuple(
            ActivatedPluginProjection(
                plugin_id=plugin.plugin_id,
                name=plugin.name,
                version=plugin.version,
                manifest_path=plugin.manifest_path,
                manifest_digest=plugin.manifest_digest,
            )
            for plugin in result.activated_plugins
        ),
        declared_contract_count=result.declared_contract_count,
        brane_type_count=result.brane_type_count,
        relation_type_count=result.relation_type_count,
        event_type_count=result.event_type_count,
        projection_count=result.projection_count,
        stream_count=result.stream_count,
        contracts=tuple(
            ActivatedPluginContractDeclarationProjection(
                kind=contract.kind,
                contract_name=contract.contract_name,
                plugin_id=contract.plugin_id,
            )
            for contract in result.contracts
        ),
        capability_declared_count=result.capability_declared_count,
        capability_provided_count=result.capability_provided_count,
        capability_required_count=result.capability_required_count,
        capabilities=tuple(
            ActivatedCapabilityDeclarationProjection(
                capability_name=capability.capability_name,
                plugin_id=capability.plugin_id,
                direction=capability.direction,
                risk_class=capability.risk_class,
            )
            for capability in result.capabilities
        ),
        settings_schema_count=result.settings_schema_count,
        settings_schemas=tuple(
            ActivatedPluginSettingsSchemaProjection(
                plugin_id=schema.plugin_id,
                schema=schema.schema,
            )
            for schema in result.settings_schemas
        ),
        connection_type_count=result.connection_type_count,
        connection_types=tuple(
            ActivatedPluginConnectionTypeProjection(
                plugin_id=connection_type.plugin_id,
                connection_type_id=connection_type.connection_type_id,
                display_name=connection_type.display_name,
                aliases=connection_type.aliases,
                settings_schema=connection_type.settings_schema,
                secret_requirements=connection_type.secret_requirements,
                advertised_roles=connection_type.advertised_roles,
                default_recommended=connection_type.default_recommended,
                digest=connection_type.digest,
            )
            for connection_type in result.connection_types
        ),
    )


class AppPluginContractCatalogReader:
    def __init__(
        self,
        *,
        plugin_source_roots: Iterable[str | Path],
    ) -> None:
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)

    def list_plugin_contracts(self) -> PluginContractCatalogProjection:
        try:
            result = list_plugin_contracts(plugin_source_roots=self._plugin_source_roots)
        except PluginContractProjectionLimitExceeded as exc:
            raise PluginContractCatalogProjectionLimitExceeded(str(exc)) from exc
        return plugin_contract_catalog_projection_from_result(result)


def plugin_contract_catalog_projection_from_result(
    result: PluginContractCatalogResult,
) -> PluginContractCatalogProjection:
    return PluginContractCatalogProjection(
        source_roots=tuple(str(root) for root in result.source_roots),
        source_discovered_count=result.source_discovered_count,
        source_error_count=result.source_error_count,
        source_conflict_count=result.source_conflict_count,
        source_errors=tuple(
            PluginContractSourceErrorProjection(
                manifest_path=error.manifest_path,
                message=error.message,
            )
            for error in result.source_errors
        ),
        source_conflicts=tuple(
            PluginContractSourceConflictProjection(
                canonical_id=conflict.canonical_id,
                manifest_paths=conflict.manifest_paths,
            )
            for conflict in result.source_conflicts
        ),
        declared_count=result.declared_count,
        brane_type_count=result.brane_type_count,
        relation_type_count=result.relation_type_count,
        event_type_count=result.event_type_count,
        projection_count=result.projection_count,
        stream_count=result.stream_count,
        declarations=tuple(
            PluginContractDeclarationProjection(
                kind=declaration.kind,
                contract_name=declaration.contract_name,
                plugin_id=declaration.plugin_id,
            )
            for declaration in result.declarations
        ),
        capability_contract_package_count=result.capability_contract_package_count,
        capability_contract_packages=tuple(
            CapabilityContractPackageProjection(
                source_root=package.source_root,
                manifest_path=package.manifest_path,
                declared_steward_plugin_id=package.declared_steward_plugin_id,
                contract_id=package.contract_id,
                capability_name=package.capability_name,
                contract_digest=package.contract_digest,
                profile_id=package.profile_id,
                media_type=package.media_type,
                semantic_profile_digest=package.semantic_profile_digest,
                request_schema_id=package.request_schema_id,
                request_schema_language=package.request_schema_language,
                request_schema_digest=package.request_schema_digest,
                response_schema_id=package.response_schema_id,
                response_schema_language=package.response_schema_language,
                response_schema_digest=package.response_schema_digest,
            )
            for package in result.capability_contract_packages
        ),
        capability_contract_reference_count=result.capability_contract_reference_count,
        capability_contract_references=tuple(
            CapabilityContractReferenceProjection(
                source_root=reference.source_root,
                manifest_path=reference.manifest_path,
                declaring_plugin_id=reference.declaring_plugin_id,
                direction=reference.direction,
                capability_name=reference.capability_name,
                declared_steward_plugin_id=reference.declared_steward_plugin_id,
                contract_id=reference.contract_id,
                declared_contract_digest=reference.declared_contract_digest,
                available_contract_digest=reference.available_contract_digest,
                reference_resolved=reference.reference_resolved,
                failure_codes=reference.failure_codes,
            )
            for reference in result.capability_contract_references
        ),
        capability_contract_diagnostic_count=result.capability_contract_diagnostic_count,
        capability_contract_diagnostics=tuple(
            CapabilityContractDiagnosticProjection(
                code=diagnostic.code,
                declared_steward_plugin_id=diagnostic.declared_steward_plugin_id,
                component_role=diagnostic.component_role,
                component_id=diagnostic.component_id,
                affected_contract_ids=diagnostic.affected_contract_ids,
                detail=diagnostic.detail,
            )
            for diagnostic in result.capability_contract_diagnostics
        ),
        capability_contract_catalog_structurally_valid=(
            result.capability_contract_catalog_structurally_valid
        ),
        capability_contract_all_references_resolved=(
            result.capability_contract_all_references_resolved
        ),
    )


class AppPluginListReader:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        runtime_loaded_plugin_ids: Iterable[str] = (),
        mounted_runtime: MountedPluginRuntime | None = None,
        storage_provider: PluginConfigurationProvider,
    ) -> None:
        if storage_provider is None:
            raise TypeError("Plugin inspection requires selected storage.")
        self._storage_provider = storage_provider
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_loaded_plugin_ids = tuple(runtime_loaded_plugin_ids)
        self._mounted_runtime = mounted_runtime

    def read_plugin_preview(
        self, *, plugin_id: str, descriptor_digest: str
    ) -> PluginPreviewContentProjection | None:
        """Read one bound preview from the configured sources, without storage or runtime."""
        image = read_plugin_preview(
            plugin_source_roots=self._plugin_source_roots,
            plugin_id=plugin_id,
            descriptor_digest=descriptor_digest,
        )
        if image is None:
            return None
        return PluginPreviewContentProjection(content=image.content, media_type=image.media_type)

    def list_plugins(self) -> PluginListProjection:
        """Project one configuration observation, including runtime reconciliation."""
        runtime_ids = frozenset(self._current_runtime_loaded_plugin_ids())
        (records, lifecycle_error), (activations, activation_error) = configuration_facts_for_home(
            self._app_home, storage_provider=self._storage_provider
        )
        projection = plugin_list_projection_from_result(
            project_plugin_list(
                app_home=resolve_home(self._app_home),
                source_roots=self._plugin_source_roots,
                discovery=discover_source_plugins(self._plugin_source_roots),
                lifecycle_records=records,
                lifecycle_error=lifecycle_error,
                activation_statuses=activations,
                activation_error=activation_error,
                runtime_loaded_plugin_ids=runtime_ids,
            ),
            records,
        )
        if self._mounted_runtime is None or activation_error or lifecycle_error:
            return projection
        return self._with_runtime_reconciliation(projection, activations)

    def _with_runtime_reconciliation(self, projection, activations):
        entries = []
        for entry in projection.entries:
            activation = activations.get(entry.plugin_id)
            if (
                entry.activated
                and activation is not None
                and activation.activated
                and activation.version == entry.lifecycle_version == entry.source_version
                and activation.manifest_digest == entry.source_manifest_digest
                and activation.manifest_path == entry.manifest_path
            ):
                entry = replace(
                    entry,
                    runtime_reconciliation_required=(
                        _activated_release_is_unmounted(activation, self._mounted_runtime)
                    ),
                )
            entries.append(entry)
        return replace(projection, entries=tuple(entries))

    def _current_runtime_loaded_plugin_ids(self) -> tuple[str, ...]:
        if self._mounted_runtime is None:
            return self._runtime_loaded_plugin_ids
        return tuple(
            result.plugin_id
            for result in self._mounted_runtime.loading_result.plugin_results
            if result.state is PluginRuntimeLoadState.LOADED
        )


class AppPluginLifecycleCommand:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        lifecycle_admission: PluginLifecycleAdmission | None = None,
        mounted_runtime: MountedPluginRuntime | None = None,
        record_preparation=None,
        storage_provider: PluginConfigurationProvider,
    ) -> None:
        if storage_provider is None:
            raise TypeError("Plugin lifecycle requires selected storage.")
        self._storage_provider = storage_provider
        self._lifecycle_admission = lifecycle_admission or PluginLifecycleAdmission(
            has_pending_activity=selected_agent_activity_reader(
                app_home, storage_provider=storage_provider
            ),
        )
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._mounted_runtime = mounted_runtime
        self._record_preparation = record_preparation

    def install(
        self,
        *,
        plugin_id: str,
        expected_source_version: str | None,
        expected_source_manifest_digest: str | None,
        expected_lifecycle_version: str | None,
        expected_lifecycle_state: str | None,
    ) -> PluginInstallCommandProjection:
        try:
            result = self._lifecycle_admission.change_plugin(
                install_plugin,
                storage_provider=self._storage_provider,
                home=self._app_home,
                plugin_id=plugin_id,
                plugin_source_roots=self._plugin_source_roots,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                actor_id=LOCAL_HTTP_PLUGIN_LIFECYCLE_ACTOR_ID,
                expected_identity=plugin_lifecycle_expected_identity(
                    source_version=expected_source_version,
                    source_manifest_digest=expected_source_manifest_digest,
                    lifecycle_version=expected_lifecycle_version,
                    lifecycle_state=expected_lifecycle_state,
                ),
            )
        except PluginLifecycleAdmissionUnavailable:
            raise PluginLifecycleCommandRejected from None
        except PluginLifecycleAgentActivity:
            raise PluginLifecycleAgentActivityRejected from None
        except AppPluginLifecycleIdentityConflict:
            raise PluginLifecycleIdentityConflict from None
        except PluginInstallError:
            raise PluginLifecycleCommandRejected from None
        return plugin_install_command_projection(result)

    def enable(
        self,
        *,
        plugin_id: str,
        expected_source_version: str | None,
        expected_source_manifest_digest: str | None,
        expected_lifecycle_version: str | None,
        expected_lifecycle_state: str | None,
    ) -> PluginLifecycleChangeProjection:
        return self._change(
            command=enable_plugin,
            plugin_id=plugin_id,
            expected_source_version=expected_source_version,
            expected_source_manifest_digest=expected_source_manifest_digest,
            expected_lifecycle_version=expected_lifecycle_version,
            expected_lifecycle_state=expected_lifecycle_state,
        )

    def disable(
        self,
        *,
        plugin_id: str,
        expected_source_version: str | None,
        expected_source_manifest_digest: str | None,
        expected_lifecycle_version: str | None,
        expected_lifecycle_state: str | None,
    ) -> PluginLifecycleChangeProjection:
        return self._change(
            command=disable_plugin,
            plugin_id=plugin_id,
            expected_source_version=expected_source_version,
            expected_source_manifest_digest=expected_source_manifest_digest,
            expected_lifecycle_version=expected_lifecycle_version,
            expected_lifecycle_state=expected_lifecycle_state,
        )

    def uninstall(
        self,
        *,
        plugin_id: str,
        expected_source_version: str | None,
        expected_source_manifest_digest: str | None,
        expected_lifecycle_version: str | None,
        expected_lifecycle_state: str | None,
    ) -> PluginLifecycleChangeProjection:
        return self._change(
            command=uninstall_plugin,
            plugin_id=plugin_id,
            expected_source_version=expected_source_version,
            expected_source_manifest_digest=expected_source_manifest_digest,
            expected_lifecycle_version=expected_lifecycle_version,
            expected_lifecycle_state=expected_lifecycle_state,
        )

    def _change(
        self,
        *,
        command,
        plugin_id: str,
        expected_source_version: str | None,
        expected_source_manifest_digest: str | None,
        expected_lifecycle_version: str | None,
        expected_lifecycle_state: str | None,
    ) -> PluginLifecycleChangeProjection:
        try:
            result = self._lifecycle_admission.change_plugin(
                command,
                storage_provider=self._storage_provider,
                home=self._app_home,
                plugin_id=plugin_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                actor_id=LOCAL_HTTP_PLUGIN_LIFECYCLE_ACTOR_ID,
                plugin_source_roots=self._plugin_source_roots,
                expected_identity=plugin_lifecycle_expected_identity(
                    source_version=expected_source_version,
                    source_manifest_digest=expected_source_manifest_digest,
                    lifecycle_version=expected_lifecycle_version,
                    lifecycle_state=expected_lifecycle_state,
                ),
            )
        except PluginLifecycleAdmissionUnavailable:
            raise PluginLifecycleCommandRejected from None
        except PluginLifecycleAgentActivity:
            raise PluginLifecycleAgentActivityRejected from None
        except AppPluginLifecycleIdentityConflict:
            raise PluginLifecycleIdentityConflict from None
        except PluginLifecycleChangeError:
            raise PluginLifecycleCommandRejected from None
        return plugin_lifecycle_change_projection(result)

    def activate(
        self,
        *,
        plugin_id: str,
        expected_source_version: str | None,
        expected_source_manifest_digest: str | None,
        expected_lifecycle_version: str | None,
        expected_lifecycle_state: str | None,
        monitor_token: str | None = None,
    ) -> PluginActivationCommandProjection | PluginRecordPreparationProjection:
        try:
            with self._lifecycle_admission.plugin_change():
                result = activate_plugin(
                    storage_provider=self._storage_provider,
                    home=self._app_home,
                    plugin_id=plugin_id,
                    plugin_source_roots=self._plugin_source_roots,
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    actor_id=LOCAL_HTTP_PLUGIN_LIFECYCLE_ACTOR_ID,
                    expected_identity=plugin_lifecycle_expected_identity(
                        source_version=expected_source_version,
                        source_manifest_digest=expected_source_manifest_digest,
                        lifecycle_version=expected_lifecycle_version,
                        lifecycle_state=expected_lifecycle_state,
                    ),
                )
                reconcile = _activated_release_is_unmounted(result, self._mounted_runtime)
            # Release the process-local change lock before idle reservation waits
            # on the same admission owner. New work racing here causes refusal.
            if (
                result.failure_code == ACTIVATION_RECORD_SCHEMA_REQUIRED
                and self._record_preparation is not None
            ):
                return self._record_preparation.prepare(
                    monitor_token=monitor_token,
                    home=self._app_home,
                    plugin_source_roots=self._plugin_source_roots,
                    result=result,
                    actor_id=LOCAL_HTTP_PLUGIN_LIFECYCLE_ACTOR_ID,
                )
        except RecordPreparationRecoveryUnsupported as exc:
            return replace(
                plugin_activation_command_projection(result),
                runtime_artifact_revision=None,
                failure_detail=str(exc),
            )
        except RecordSchemaUnavailable, ServerUpdatePreparationUnavailable:
            raise PluginLifecycleCommandRejected from None
        except PluginLifecycleAdmissionUnavailable:
            raise PluginLifecycleCommandRejected from None
        except PluginLifecycleAgentActivity:
            raise PluginLifecycleAgentActivityRejected from None
        except AppPluginLifecycleIdentityConflict:
            raise PluginLifecycleIdentityConflict from None
        except PluginActivationCommandError:
            raise PluginLifecycleCommandRejected from None
        projection = plugin_activation_command_projection(result)
        if result.failure_code == ACTIVATION_RECORD_SCHEMA_REQUIRED:
            projection = replace(
                projection,
                # Failed HTTP responses retain their existing public contract;
                # the verified pin belongs to the pending native intent instead.
                runtime_artifact_revision=None,
                failure_detail=(
                    "This launch cannot prepare the database automatically. Stop this runtime, "
                    "activate the plugin with the native Branespace CLI, then reopen Branespace."
                ),
            )
        return replace(projection, runtime_reconciliation_required=reconcile is True)


def _activated_release_is_unmounted(
    result, mounted_runtime: MountedPluginRuntime | None
) -> bool | None:
    """Only exact canonical activation readback can request stale-generation repair."""
    if not result.activated or mounted_runtime is None:
        return None
    runtime = mounted_runtime.loading_result
    matches = tuple(
        item for item in runtime.activated_manifest_digests if item.plugin_id == result.plugin_id
    )
    if len(matches) > 1:
        return None
    if not matches and (publication := runtime._publication_metadata) is not None:
        # First-run expansion loads only runtime-bearing participants. Its exact
        # activation namespace also captures inert declarations, which require
        # no registration callback and must not appear as missing runtimes.
        declared = tuple(
            item for item in publication.activation_namespace if item[0] == result.plugin_id
        )
        if len(declared) > 1:
            return None
        if declared == (
            (result.plugin_id, result.manifest_digest, result.runtime_artifact_revision),
        ):
            candidates = tuple(
                item
                for item in publication.materialize_activation_candidates()
                if item.plugin_id == result.plugin_id
            )
            if (
                len(candidates) != 1
                or candidates[0].manifest is None
                or manifest_contract_digest(candidates[0].manifest) != result.manifest_digest
            ):
                return None
            return candidates[0].manifest.entrypoints.get("python") is not None
    return not any(
        item.manifest_digest == result.manifest_digest
        and item.runtime_artifact_revision == result.runtime_artifact_revision
        for item in matches
    )


def plugin_lifecycle_expected_identity(
    *,
    source_version: str | None,
    source_manifest_digest: str | None,
    lifecycle_version: str | None,
    lifecycle_state: str | None,
) -> PluginLifecycleExpectedIdentity:
    return PluginLifecycleExpectedIdentity(
        source_version=source_version,
        source_manifest_digest=source_manifest_digest,
        lifecycle_version=lifecycle_version,
        lifecycle_state=lifecycle_state,
    )


def plugin_install_command_projection(
    result: PluginInstallResult,
) -> PluginInstallCommandProjection:
    return PluginInstallCommandProjection(
        plugin_id=result.plugin_id,
        name=result.name,
        version=result.version,
        state=result.state,
        enabled=result.enabled,
        already_installed=result.already_installed,
        release_replaced=result.release_replaced,
    )


def plugin_lifecycle_change_projection(
    result: PluginLifecycleChangeResult,
) -> PluginLifecycleChangeProjection:
    return PluginLifecycleChangeProjection(
        plugin_id=result.plugin_id,
        name=result.name,
        version=result.version,
        state=result.state,
        enabled=result.enabled,
        changed=result.changed,
    )


def plugin_activation_command_projection(
    result: PluginActivationCommandResult,
) -> PluginActivationCommandProjection:
    return PluginActivationCommandProjection(
        plugin_id=result.plugin_id,
        name=result.name,
        version=result.version,
        activated=result.activated,
        already_activated=result.already_activated,
        event_appended=result.event_appended,
        manifest_path=result.manifest_path,
        manifest_digest=result.manifest_digest,
        runtime_artifact_revision=result.runtime_artifact_revision,
        failure_code=result.failure_code,
        failure_detail=result.failure_detail,
    )


def plugin_list_projection_from_result(
    result: PluginListResult,
    records: Iterable[PluginLifecycleRecord],
) -> PluginListProjection:
    starters = {
        (record.plugin_id, record.version, record.manifest_path, baseline.manifest_contract_digest)
        for record in records
        if (baseline := registry_sources.is_starter_candidate(record)) is not None
    }
    return PluginListProjection(
        app_home=str(result.app_home),
        source_roots=tuple(str(root) for root in result.source_roots),
        source_discovered_count=result.source_discovered_count,
        source_error_count=result.source_error_count,
        source_conflict_count=result.source_conflict_count,
        source_errors=tuple(
            PluginSourceErrorProjection(
                manifest_path=error.manifest_path,
                message=error.message,
            )
            for error in result.source_errors
        ),
        source_conflicts=tuple(
            PluginSourceConflictProjection(
                canonical_id=conflict.canonical_id,
                manifest_paths=conflict.manifest_paths,
            )
            for conflict in result.source_conflicts
        ),
        lifecycle_record_count=result.lifecycle_record_count,
        lifecycle_error=result.lifecycle_error,
        activation_error=result.activation_error,
        entries=tuple(
            PluginListEntryProjection(
                summary=entry.summary,
                description=entry.description,
                plugin_id=entry.plugin_id,
                name=entry.name,
                version=entry.version,
                source_discovered=entry.source_discovered,
                manifest_path=entry.manifest_path,
                source_version=entry.source_version,
                source_manifest_digest=entry.source_manifest_digest,
                installed=entry.installed,
                lifecycle_version=entry.lifecycle_version,
                lifecycle_state=entry.lifecycle_state,
                enabled=entry.enabled,
                activated=entry.activated,
                installed_release_activated=entry.installed_release_activated,
                runtime_loaded=entry.runtime_loaded,
                source_only=entry.source_only,
                bundled_starter=(
                    entry.plugin_id,
                    entry.source_version,
                    entry.manifest_path,
                    entry.source_manifest_digest,
                )
                in starters,
                preview=(
                    None
                    if entry.preview is None
                    else PluginPreviewProjection(
                        alt=entry.preview.alt,
                        descriptor_digest=entry.preview.descriptor_digest,
                    )
                ),
            )
            for entry in result.entries
        ),
    )


class AppPluginPreflightReader:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        storage_provider: PluginConfigurationProvider,
    ) -> None:
        if storage_provider is None:
            raise TypeError("Plugin preflight requires selected storage.")
        self._storage_provider = storage_provider
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)

    def preflight(self) -> PluginPreflightProjection:
        return plugin_preflight_projection_from_result(
            preflight_plugins(
                storage_provider=self._storage_provider,
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
            )
        )


def plugin_preflight_projection_from_result(
    result: PluginPreflightResult,
) -> PluginPreflightProjection:
    return PluginPreflightProjection(
        app_home=str(result.app_home),
        source_roots=tuple(str(root) for root in result.source_roots),
        source_discovered_count=result.source_discovered_count,
        source_error_count=result.source_error_count,
        source_conflict_count=result.source_conflict_count,
        source_errors=tuple(
            PluginSourceErrorProjection(
                manifest_path=error.manifest_path,
                message=error.message,
            )
            for error in result.source_errors
        ),
        source_conflicts=tuple(
            PluginSourceConflictProjection(
                canonical_id=conflict.canonical_id,
                manifest_paths=conflict.manifest_paths,
            )
            for conflict in result.source_conflicts
        ),
        lifecycle_record_count=result.lifecycle_record_count,
        lifecycle_error=result.lifecycle_error,
        eligible_count=result.eligible_count,
        blocked_count=result.blocked_count,
        skipped_count=result.skipped_count,
        entries=tuple(
            PluginPreflightEntryProjection(
                plugin_id=entry.plugin_id,
                name=entry.name,
                lifecycle_state=entry.lifecycle_state,
                lifecycle_version=entry.lifecycle_version,
                preflight_state=entry.preflight_state,
                manifest_version=entry.manifest_version,
                manifest_path=entry.manifest_path,
                blockers=tuple(
                    PluginPreflightBlockerProjection(
                        code=blocker.code,
                        detail=blocker.detail,
                    )
                    for blocker in entry.blockers
                ),
            )
            for entry in result.entries
        ),
    )


class AppPluginSettingsService:
    def __init__(
        self,
        *,
        app_home: Path | None,
        plugin_source_roots: Iterable[str | Path],
        runtime_snapshot: PluginRuntimeLoadingResult | MountedPluginRuntime,
        storage_provider: PluginConfigurationProvider,
    ) -> None:
        self._storage_provider = storage_provider
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_snapshot = runtime_snapshot

    def list_plugin_settings(self, *, limit: int) -> PluginSettingsListProjection:
        try:
            result = list_plugin_settings(
                home=self._app_home,
                storage_provider=self._storage_provider,
                limit=limit,
            )
        except PluginSettingsQueryError:
            raise PluginSettingsUnavailable from None
        return PluginSettingsListProjection(
            limit=result.limit,
            returned_count=result.returned_count,
            snapshots=tuple(plugin_settings_projection(snapshot) for snapshot in result.snapshots),
        )

    def get_plugin_settings(self, *, plugin_id: str) -> PluginSettingsProjection:
        try:
            result = get_plugin_settings(
                home=self._app_home, plugin_id=plugin_id, storage_provider=self._storage_provider
            )
        except PluginSettingsNotFoundError:
            raise PluginSettingsNotFound from None
        except PluginSettingsQueryError:
            raise PluginSettingsUnavailable from None
        return plugin_settings_projection(result.snapshot)

    def replace_plugin_settings(
        self,
        *,
        plugin_id: str,
        expected_revision: str | None,
        expected_manifest_digest: str | None = None,
        settings: Mapping[str, Any],
    ) -> PluginSettingsProjection:
        try:
            result = replace_plugin_settings(
                home=self._app_home,
                storage_provider=self._storage_provider,
                plugin_source_roots=self._plugin_source_roots,
                plugin_id=plugin_id,
                settings=settings,
                expected_revision=expected_revision,
                expected_manifest_digest=expected_manifest_digest,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                actor_id=None,
                runtime_snapshot=current_runtime_loading_result(self._runtime_snapshot),
            )
        except TransactionOutcomeUnknownError:
            raise PluginSettingsOutcomeUnknown from None
        except PluginSettingsRevisionConflictError:
            raise PluginSettingsRevisionConflict from None
        except PluginSettingsCommandValidationError:
            raise PluginSettingsValidationRejected from None
        except PluginSettingsReleaseReviewError:
            raise PluginSettingsReleaseReviewRequired from None
        except PluginSettingsUnavailableError:
            raise PluginSettingsUnavailable from None
        return plugin_settings_projection(result)


def plugin_settings_projection(
    result: PluginSettingsSnapshotResult,
) -> PluginSettingsProjection:
    return PluginSettingsProjection(
        plugin_id=result.plugin_id,
        plugin_version=result.plugin_version,
        manifest_digest=result.manifest_digest,
        revision=result.revision,
        settings=result.settings,
        created_at=result.created_at,
        updated_at=result.updated_at,
    )
