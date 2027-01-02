from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.runtime.plugins.artifacts import (
    PluginRuntimeArtifactError,
    snapshot_plugin_runtime_artifact_stage,
    stage_plugin_runtime_artifacts,
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.runtime.plugins.sources import (
    discover_source_plugins,
)
from branespace.app.runtime.storage.selection import (
    conversation_storage_scope,
    report_storage_cleanup_failure,
)
from branespace.app.services.extensions.management.persistence.storage import (
    ValidatedConfigurationTransactions,
    plugin_configuration_storage_scope,
)
from branespace.app.services.extensions.management.skills.packages import validate_skill_artifacts
from branespace.app.services.extensions.views.assets import (
    PluginViewAssetValidationError,
    validate_plugin_view_artifact_snapshot,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.extensions.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginLifecycleValidationError,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.extensions.configuration import (
    PluginConfigurationProvider,
    PluginConfigurationStorageError,
)
from branespace.kernel.ports.extensions.runtime_storage import PluginRuntimeStorageProvider
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.extensions.plugins.activation import (
    PluginActivationError,
    PluginRuntimeArtifactPhaseResult,
    activation_candidate_for,
    manifest_contract_digest,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ActivationManifestCandidate,
)
from branespace.kernel.services.extensions.plugins.lifecycle import PluginLifecycleService
from branespace.kernel.services.extensions.plugins.source_catalog import (
    SourcePluginDiscovery,
    SourcePluginRecord,
)

from .dtos import (
    PluginActivationCommandResult,
    PluginInstallResult,
    PluginLifecycleChangeResult,
    PluginLifecycleExpectedIdentity,
)
from .managed_skills import ManagedSkillEvents


class PluginInstallError(RuntimeError):
    """Raised when a plugin cannot be installed through application composition."""


class PluginLifecycleChangeError(RuntimeError):
    """Raised when a plugin lifecycle transition cannot be applied."""


class PluginActivationCommandError(RuntimeError):
    """Raised when a plugin activation command cannot be attempted."""


class PluginLifecycleIdentityConflict(RuntimeError):
    """Raised when a caller's exact catalog identity is no longer current."""


PLUGIN_INSTALL_COMMAND = "kernel.plugins.install"
PLUGIN_ENABLE_COMMAND = "kernel.plugins.enable"
PLUGIN_UNINSTALL_COMMAND = "kernel.plugins.uninstall"
PLUGIN_DISABLE_COMMAND = "kernel.plugins.disable"
PLUGIN_ACTIVATE_COMMAND = "kernel.plugins.activate"

PLUGIN_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=PLUGIN_INSTALL_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
        ),
        CommandDescriptor(
            name=PLUGIN_ENABLE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
        ),
        CommandDescriptor(
            name=PLUGIN_DISABLE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
        ),
        CommandDescriptor(
            name=PLUGIN_UNINSTALL_COMMAND,
            allowed_origins=(LOCAL_HTTP_COMMAND_ORIGIN,),
        ),
        CommandDescriptor(
            name=PLUGIN_ACTIVATE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
        ),
    )
)


def require_plugin_command_allowed(
    command_name: str,
    command_origin: str | None,
    actor_id: str | None,
    error_type: type[RuntimeError],
) -> None:
    try:
        PLUGIN_COMMAND_POLICY.require_allowed(
            CommandRequest(
                command_name=command_name,
                origin=command_origin,
                actor_id=actor_id,
            )
        )
    except (CommandValidationError, CommandPolicyDenied) as exc:
        raise error_type(str(exc)) from exc


def install_plugin(
    *,
    home: Path | None,
    plugin_id: str,
    plugin_source_roots: Iterable[Path],
    command_origin: str | None,
    actor_id: str | None = None,
    expected_identity: PluginLifecycleExpectedIdentity | None = None,
    storage_provider: PluginConfigurationProvider | None = None,
    previous_skill_manifest=None,
    require_managed_skill: bool = False,
) -> PluginInstallResult:
    require_plugin_command_allowed(
        PLUGIN_INSTALL_COMMAND,
        command_origin,
        actor_id,
        PluginInstallError,
    )
    app_home = resolve_home(home)
    discovery = discover_source_plugins(plugin_source_roots)
    outcome = None
    try:
        with (
            plugin_configuration_storage_scope(app_home, storage_provider) as provider,
            provider.session() as session,
        ):
            lifecycle = session.lifecycle
            events = ManagedSkillEvents(session, app_home, discovery, plugin_id)

            def validate_current():
                require_current_plugin_identity(
                    plugin_id=plugin_id,
                    discovery=discovery,
                    lifecycle_record=lifecycle.get(plugin_id),
                    expected_identity=expected_identity,
                )
                events.verify(required=require_managed_skill, previous=previous_skill_manifest)

            service = PluginLifecycleService(
                lifecycle=lifecycle,
                events=events,
                transactions=ValidatedConfigurationTransactions(session, validate_current),
            )
            outcome = service.install_from_source_catalog_with_outcome(
                plugin_id=plugin_id,
                source_catalog=discovery,
                actor_id=actor_id,
            )
    except PluginConfigurationStorageError as exc:
        if outcome is None:
            raise PluginInstallError("plugin configuration storage is unavailable.") from exc
        report_storage_cleanup_failure()
    except PluginLifecycleValidationError as exc:
        raise PluginInstallError(str(exc)) from exc

    record = outcome.record
    return PluginInstallResult(
        plugin_id=record.plugin_id,
        name=record.name,
        version=record.version,
        state=record.state.value,
        enabled=record.state is PluginLifecycleState.ENABLED,
        already_installed=outcome.already_installed,
        release_replaced=outcome.release_replaced,
    )


def enable_plugin(
    *,
    home: Path | None,
    plugin_id: str,
    command_origin: str | None,
    actor_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
    expected_identity: PluginLifecycleExpectedIdentity | None = None,
    storage_provider: PluginConfigurationProvider | None = None,
    require_managed_skill: bool = False,
) -> PluginLifecycleChangeResult:
    require_plugin_command_allowed(
        PLUGIN_ENABLE_COMMAND,
        command_origin,
        actor_id,
        PluginLifecycleChangeError,
    )
    return _change_plugin_lifecycle_state(
        home=home,
        plugin_id=plugin_id,
        actor_id=actor_id,
        target_state=PluginLifecycleState.ENABLED,
        plugin_source_roots=plugin_source_roots,
        expected_identity=expected_identity,
        require_managed_skill=require_managed_skill,
        storage_provider=storage_provider,
    )


def disable_plugin(
    *,
    home: Path | None,
    plugin_id: str,
    command_origin: str | None,
    actor_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
    expected_identity: PluginLifecycleExpectedIdentity | None = None,
    storage_provider: PluginConfigurationProvider | None = None,
) -> PluginLifecycleChangeResult:
    require_plugin_command_allowed(
        PLUGIN_DISABLE_COMMAND,
        command_origin,
        actor_id,
        PluginLifecycleChangeError,
    )
    return _change_plugin_lifecycle_state(
        home=home,
        plugin_id=plugin_id,
        actor_id=actor_id,
        target_state=PluginLifecycleState.DISABLED,
        plugin_source_roots=plugin_source_roots,
        expected_identity=expected_identity,
        storage_provider=storage_provider,
    )


def uninstall_plugin(
    *,
    home: Path | None,
    plugin_id: str,
    command_origin: str | None,
    actor_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
    expected_identity: PluginLifecycleExpectedIdentity | None = None,
    storage_provider: PluginConfigurationProvider | None = None,
) -> PluginLifecycleChangeResult:
    require_plugin_command_allowed(
        PLUGIN_UNINSTALL_COMMAND,
        command_origin,
        actor_id,
        PluginLifecycleChangeError,
    )
    return _change_plugin_lifecycle_state(
        home=home,
        plugin_id=plugin_id,
        actor_id=actor_id,
        target_state=None,
        plugin_source_roots=plugin_source_roots,
        expected_identity=expected_identity,
        storage_provider=storage_provider,
    )


def _change_plugin_lifecycle_state(
    *,
    home: Path | None,
    plugin_id: str,
    actor_id: str | None,
    target_state: PluginLifecycleState | None,
    plugin_source_roots: Iterable[Path],
    expected_identity: PluginLifecycleExpectedIdentity | None,
    storage_provider: PluginConfigurationProvider | None,
    require_managed_skill: bool = False,
) -> PluginLifecycleChangeResult:
    app_home = resolve_home(home)
    discovery = (
        discover_source_plugins(plugin_source_roots)
        if expected_identity is not None or plugin_id.startswith("local.skills.")
        else SourcePluginDiscovery()
    )
    record = None
    try:
        with (
            plugin_configuration_storage_scope(app_home, storage_provider) as provider,
            provider.session() as session,
        ):
            lifecycle = session.lifecycle
            events = ManagedSkillEvents(session, app_home, discovery, plugin_id)
            before = None

            def validate_current():
                nonlocal before
                before = lifecycle.get(plugin_id)
                require_current_plugin_identity(
                    plugin_id=plugin_id,
                    discovery=discovery,
                    lifecycle_record=before,
                    expected_identity=expected_identity,
                )
                events.verify(required=require_managed_skill)

            service = PluginLifecycleService(
                lifecycle=lifecycle,
                events=events,
                transactions=ValidatedConfigurationTransactions(session, validate_current),
            )
            if target_state is None:
                record = service.uninstall_plugin(plugin_id=plugin_id, actor_id=actor_id)
            elif target_state is PluginLifecycleState.ENABLED:
                record = service.enable_plugin(plugin_id=plugin_id, actor_id=actor_id)
            elif target_state is PluginLifecycleState.DISABLED:
                record = service.disable_plugin(plugin_id=plugin_id, actor_id=actor_id)
            else:
                raise PluginLifecycleChangeError(
                    f"unsupported durable lifecycle target: {target_state.value}."
                )
    except PluginConfigurationStorageError as exc:
        if record is None:
            raise PluginLifecycleChangeError(
                "plugin configuration storage is unavailable."
            ) from exc
        report_storage_cleanup_failure()
    except PluginLifecycleValidationError as exc:
        raise PluginLifecycleChangeError(str(exc)) from exc

    return PluginLifecycleChangeResult(
        plugin_id=record.plugin_id,
        name=record.name,
        version=record.version,
        state=None if target_state is None else record.state.value,
        enabled=target_state is not None and record.state is PluginLifecycleState.ENABLED,
        managed_skill_manifest_digest=events.digest,
        changed=target_state is None or (before is not None and before.state is not record.state),
    )


def activate_plugin(
    *,
    home: Path | None,
    plugin_id: str,
    plugin_source_roots: Iterable[Path],
    command_origin: str | None,
    actor_id: str | None = None,
    expected_identity: PluginLifecycleExpectedIdentity | None = None,
    storage_provider: PluginRuntimeStorageProvider | None = None,
    require_managed_skill: bool = False,
) -> PluginActivationCommandResult:
    require_plugin_command_allowed(
        PLUGIN_ACTIVATE_COMMAND,
        command_origin,
        actor_id,
        PluginActivationCommandError,
    )
    from .selected_activation import activate_selected_plugin

    result = None
    try:
        with conversation_storage_scope(resolve_home(home), storage_provider) as provider:
            if not callable(getattr(provider, "runtime_session", None)):
                raise PluginActivationCommandError(
                    "Plugin activation is unavailable through the configuration-only storage profile."
                )
            result = activate_selected_plugin(
                home=home,
                plugin_id=plugin_id,
                plugin_source_roots=plugin_source_roots,
                actor_id=actor_id,
                expected_identity=expected_identity,
                require_managed_skill=require_managed_skill,
                storage_provider=provider,
            )
    except (CoreStorageUnavailable, PluginConfigurationStorageError) as exc:
        if result is None:
            raise PluginActivationCommandError(
                "plugin configuration storage is unavailable."
            ) from exc
        report_storage_cleanup_failure()
    except (PluginLifecycleValidationError, PluginActivationError) as exc:
        raise PluginActivationCommandError(str(exc)) from exc
    return result


def require_current_plugin_identity(
    *,
    plugin_id: str,
    discovery: SourcePluginDiscovery,
    lifecycle_record: PluginLifecycleRecord | None,
    expected_identity: PluginLifecycleExpectedIdentity | None,
) -> None:
    if expected_identity is None:
        return
    if any(conflict.canonical_id == plugin_id for conflict in discovery.conflicts):
        raise PluginLifecycleIdentityConflict("plugin lifecycle identity conflict")
    source_record = source_record_for(plugin_id=plugin_id, discovery=discovery)
    current_identity = PluginLifecycleExpectedIdentity(
        source_version=None if source_record is None else source_record.manifest.version,
        source_manifest_digest=(
            None if source_record is None else manifest_contract_digest(source_record.manifest)
        ),
        lifecycle_version=None if lifecycle_record is None else lifecycle_record.version,
        lifecycle_state=None if lifecycle_record is None else lifecycle_record.state.value,
    )
    if current_identity != expected_identity:
        raise PluginLifecycleIdentityConflict("plugin lifecycle identity conflict")


def source_record_for(
    *,
    plugin_id: str,
    discovery: SourcePluginDiscovery,
) -> SourcePluginRecord | None:
    return next(
        (record for record in discovery.records if record.manifest.id == plugin_id),
        None,
    )


def activation_runtime_artifact_phase_result(
    *,
    app_home: Path,
    plugin_id: str,
    activation_candidates: tuple[ActivationManifestCandidate, ...],
) -> PluginRuntimeArtifactPhaseResult | None:
    candidate = activation_candidate_for(plugin_id, activation_candidates)
    if candidate is None or candidate.manifest is None or candidate.manifest_path is None:
        return None
    manifest = candidate.manifest
    if not manifest.runtime_artifacts:
        return None
    manifest_digest = manifest_contract_digest(manifest)
    try:
        staged = stage_plugin_runtime_artifacts(
            app_home=app_home,
            plugin_id=manifest.id,
            source_root=Path(candidate.manifest_path).parent,
            artifact_paths=manifest.runtime_artifacts,
        )
        if manifest.view_types:
            validate_plugin_view_artifact_snapshot(
                manifest=manifest,
                snapshot=snapshot_plugin_runtime_artifact_stage(
                    app_home=app_home,
                    plugin_id=manifest.id,
                    runtime_artifact_revision=staged.runtime_artifact_revision,
                ),
            )
        if manifest.skills:
            validate_skill_artifacts(
                manifest,
                dict(
                    snapshot_plugin_runtime_artifact_stage(
                        app_home=app_home,
                        plugin_id=manifest.id,
                        runtime_artifact_revision=staged.runtime_artifact_revision,
                    ).contents
                ),
            )
    except (PluginRuntimeArtifactError, PluginViewAssetValidationError, ValueError) as exc:
        return PluginRuntimeArtifactPhaseResult.failed(
            plugin_id=manifest.id,
            manifest_digest=manifest_digest,
            artifact_paths=manifest.runtime_artifacts,
            failure_detail=str(exc),
        )
    return PluginRuntimeArtifactPhaseResult.completed(
        plugin_id=manifest.id,
        manifest_digest=manifest_digest,
        artifact_paths=tuple(artifact.path for artifact in staged.artifacts),
        runtime_artifact_revision=staged.runtime_artifact_revision,
    )


def activation_runtime_artifact_phase_is_current(
    *,
    app_home: Path,
    phase: PluginRuntimeArtifactPhaseResult,
) -> bool:
    if not phase.succeeded or phase.runtime_artifact_revision is None:
        return False
    try:
        staged = verify_plugin_runtime_artifact_stage(
            app_home=app_home,
            plugin_id=phase.plugin_id,
            runtime_artifact_revision=phase.runtime_artifact_revision,
        )
    except PluginRuntimeArtifactError, ValueError:
        return False
    return tuple(artifact.path for artifact in staged.artifacts) == phase.artifact_paths
