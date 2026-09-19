from __future__ import annotations

from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from branespace.app.runtime.plugins.artifacts import (
    PluginRuntimeArtifactError,
    snapshot_plugin_runtime_artifact_stage,
    stage_plugin_runtime_artifacts,
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.extensions.management.skills.packages import validate_skill_artifacts
from branespace.app.services.extensions.views.assets import (
    PluginViewAssetValidationError,
    validate_plugin_view_artifact_snapshot,
)
from branespace.app.services.governance.authorizations.registration.plugins import (
    PluginRegistrationUnavailable,
    publish_activated_registrations,
    validate_plugin_registration_declarations,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.extensions.plugins.active_generation_fences import (
    MemoryActiveGenerationFenceUnavailable,
    acquire_memory_active_generation_exclusive_provider_fence,
)
from branespace.data_layer.sqlite.extensions.plugins.migrations import (
    PluginMigrationError,
    connect_plugin_database,
    load_plugin_migrations,
    plugin_database_path,
    run_plugin_migrations,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PLUGIN_MIGRATION_FAILED_EVENT_TYPE,
    PLUGIN_MIGRATION_SUCCEEDED_EVENT_TYPE,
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
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.extensions.plugins.activation import (
    PluginActivationError,
    PluginActivationService,
    PluginMigrationPhaseResult,
    PluginRuntimeArtifactPhaseResult,
    activation_candidate_for,
    manifest_contract_digest,
    preflight_record_for,
    runtime_artifact_revision_changed_for_release,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ActivationManifestCandidate,
    build_activation_preflight_report,
)
from branespace.kernel.services.extensions.plugins.lifecycle import PluginLifecycleService
from branespace.kernel.services.extensions.plugins.source_catalog import (
    SourceManifestConflict,
    SourcePluginDiscovery,
    SourcePluginRecord,
)

from .dtos import (
    PluginActivationCommandResult,
    PluginInstallResult,
    PluginLifecycleChangeResult,
    PluginLifecycleExpectedIdentity,
)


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


@dataclass(frozen=True)
class PluginActivationMigrationPlan:
    plugin_id: str
    name: str
    version: str
    manifest_path: str
    manifest_digest: str
    migration_paths: tuple[str, ...]


def install_plugin(
    *,
    home: Path | None,
    plugin_id: str,
    plugin_source_roots: Iterable[Path],
    command_origin: str | None,
    actor_id: str | None = None,
    expected_identity: PluginLifecycleExpectedIdentity | None = None,
) -> PluginInstallResult:
    require_plugin_command_allowed(
        PLUGIN_INSTALL_COMMAND,
        command_origin,
        actor_id,
        PluginInstallError,
    )
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        raise PluginInstallError("Branespace home is not initialized; run `branespace init` first.")

    discovery = discover_source_plugins(plugin_source_roots)
    try:
        with closing(connect_database(db_path)) as connection:
            lifecycle = SQLitePluginLifecycleStore(connection)
            require_current_plugin_identity(
                plugin_id=plugin_id,
                discovery=discovery,
                lifecycle_record=lifecycle.get(plugin_id),
                expected_identity=expected_identity,
            )
            service = PluginLifecycleService(
                lifecycle=lifecycle,
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            )
            outcome = service.install_from_source_catalog_with_outcome(
                plugin_id=plugin_id,
                source_catalog=discovery,
                actor_id=actor_id,
            )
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
    )


def disable_plugin(
    *,
    home: Path | None,
    plugin_id: str,
    command_origin: str | None,
    actor_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
    expected_identity: PluginLifecycleExpectedIdentity | None = None,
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
    )


def _change_plugin_lifecycle_state(
    *,
    home: Path | None,
    plugin_id: str,
    actor_id: str | None,
    target_state: PluginLifecycleState,
    plugin_source_roots: Iterable[Path],
    expected_identity: PluginLifecycleExpectedIdentity | None,
) -> PluginLifecycleChangeResult:
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        raise PluginLifecycleChangeError(
            "Branespace home is not initialized; run `branespace init` first."
        )

    discovery = (
        discover_source_plugins(plugin_source_roots)
        if expected_identity is not None
        else SourcePluginDiscovery()
    )
    try:
        with closing(connect_database(db_path)) as connection:
            lifecycle = SQLitePluginLifecycleStore(connection)
            before = lifecycle.get(plugin_id)
            require_current_plugin_identity(
                plugin_id=plugin_id,
                discovery=discovery,
                lifecycle_record=before,
                expected_identity=expected_identity,
            )
            service = PluginLifecycleService(
                lifecycle=lifecycle,
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            )
            if target_state is PluginLifecycleState.ENABLED:
                record = service.enable_plugin(plugin_id=plugin_id, actor_id=actor_id)
            elif target_state is PluginLifecycleState.DISABLED:
                record = service.disable_plugin(plugin_id=plugin_id, actor_id=actor_id)
            else:
                raise PluginLifecycleChangeError(
                    f"unsupported durable lifecycle target: {target_state.value}."
                )
    except PluginLifecycleValidationError as exc:
        raise PluginLifecycleChangeError(str(exc)) from exc

    return PluginLifecycleChangeResult(
        plugin_id=record.plugin_id,
        name=record.name,
        version=record.version,
        state=record.state.value,
        enabled=record.state is PluginLifecycleState.ENABLED,
        changed=before is not None and before.state is not record.state,
    )


def activate_plugin(
    *,
    home: Path | None,
    plugin_id: str,
    plugin_source_roots: Iterable[Path],
    command_origin: str | None,
    actor_id: str | None = None,
    expected_identity: PluginLifecycleExpectedIdentity | None = None,
) -> PluginActivationCommandResult:
    require_plugin_command_allowed(
        PLUGIN_ACTIVATE_COMMAND,
        command_origin,
        actor_id,
        PluginActivationCommandError,
    )
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        raise PluginActivationCommandError(
            "Branespace home is not initialized; run `branespace init` first."
        )

    plugin_source_roots = tuple(plugin_source_roots)
    discovery = discover_source_plugins(plugin_source_roots)
    with closing(connect_database(db_path)) as connection:
        require_current_plugin_identity(
            plugin_id=plugin_id,
            discovery=discovery,
            lifecycle_record=SQLitePluginLifecycleStore(connection).get(plugin_id),
            expected_identity=expected_identity,
        )
    activation_candidates = discover_activation_manifest_candidates(discovery)
    candidate = activation_candidate_for(plugin_id, activation_candidates)
    if candidate is not None and candidate.manifest is not None:
        try:
            validate_plugin_registration_declarations(candidate.manifest)
        except PluginRegistrationUnavailable:
            raise PluginActivationCommandError("plugin_registration_unavailable") from None
    runtime_artifact_phase_result = activation_runtime_artifact_phase_result(
        app_home=app_home,
        plugin_id=plugin_id,
        activation_candidates=activation_candidates,
    )
    migration_phase_result = None
    if activation_migration_artifact_precondition_passes(
        app_home=app_home,
        db_path=db_path,
        plugin_id=plugin_id,
        activation_candidates=activation_candidates,
        runtime_artifact_phase_result=runtime_artifact_phase_result,
    ):
        migration_phase_result = activation_migration_phase_result(
            app_home=app_home,
            db_path=db_path,
            plugin_id=plugin_id,
            activation_candidates=activation_candidates,
            source_conflicts=discovery.conflicts,
            actor_id=actor_id,
        )

    try:
        with closing(connect_database(db_path)) as connection:
            lifecycle = SQLitePluginLifecycleStore(connection)
            events = SQLiteEventStore(connection)
            service = PluginActivationService(
                events=events,
                transactions=SQLiteUnitOfWork(connection),
            )
            result = service.activate(
                plugin_id=plugin_id,
                read_lifecycle_records=lambda: lifecycle.list_records(),
                activation_candidates=activation_candidates,
                source_conflicts=discovery.conflicts,
                read_existing_activation_events=lambda: events.list_events_by_type(
                    event_types=(
                        PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                        PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                    ),
                ),
                actor_id=actor_id,
                migration_phase_result=migration_phase_result,
                runtime_artifact_phase_result=runtime_artifact_phase_result,
                runtime_artifact_phase_validator=lambda phase: (
                    activation_runtime_artifact_phase_is_current(
                        app_home=app_home,
                        phase=phase,
                    )
                ),
            )
            if result.activated and candidate is not None and candidate.manifest is not None:
                publish_activated_registrations(
                    database=connection,
                    plugin_source_roots=plugin_source_roots,
                    manifest=candidate.manifest,
                )
    except PluginRegistrationUnavailable:
        raise PluginActivationCommandError("plugin_registration_unavailable") from None
    except (PluginLifecycleValidationError, PluginActivationError) as exc:
        raise PluginActivationCommandError(str(exc)) from exc

    return PluginActivationCommandResult(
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


def activation_migration_artifact_precondition_passes(
    *,
    app_home: Path,
    db_path: Path,
    plugin_id: str,
    activation_candidates: tuple[ActivationManifestCandidate, ...],
    runtime_artifact_phase_result: PluginRuntimeArtifactPhaseResult | None,
) -> bool:
    candidate = activation_candidate_for(plugin_id, activation_candidates)
    if candidate is None or candidate.manifest is None or candidate.manifest_path is None:
        return False
    manifest = candidate.manifest
    if not manifest.runtime_artifacts:
        return True
    phase = runtime_artifact_phase_result
    manifest_digest = manifest_contract_digest(manifest)
    if (
        phase is None
        or not phase.succeeded
        or phase.plugin_id != manifest.id
        or phase.manifest_digest != manifest_digest
        or phase.artifact_paths != manifest.runtime_artifacts
        or phase.runtime_artifact_revision is None
        or not activation_runtime_artifact_phase_is_current(app_home=app_home, phase=phase)
    ):
        return False

    with closing(connect_database(db_path)) as connection:
        lifecycle = SQLitePluginLifecycleStore(connection)
        lifecycle_record = lifecycle.get(plugin_id)
        if lifecycle_record is None or lifecycle_record.state is not PluginLifecycleState.ENABLED:
            return False
        events = SQLiteEventStore(connection).list_events_by_type(
            event_types=(
                PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
            )
        )
    try:
        drifted = runtime_artifact_revision_changed_for_release(
            events=events,
            lifecycle_record=lifecycle_record,
            manifest_path=candidate.manifest_path,
            runtime_artifact_revision=phase.runtime_artifact_revision,
        )
    except KeyError, PluginActivationError, PluginLifecycleValidationError:
        return False
    return not drifted


def activation_migration_phase_result(
    *,
    app_home: Path,
    db_path: Path,
    plugin_id: str,
    activation_candidates: tuple[ActivationManifestCandidate, ...],
    source_conflicts: tuple[SourceManifestConflict, ...],
    actor_id: str | None,
) -> PluginMigrationPhaseResult | None:
    plan = activation_migration_plan(
        db_path=db_path,
        plugin_id=plugin_id,
        activation_candidates=activation_candidates,
        source_conflicts=source_conflicts,
    )
    if plan is None:
        return None

    try:
        generation_fence = acquire_memory_active_generation_exclusive_provider_fence(
            app_home=app_home,
            provider_plugin_id=plan.plugin_id,
        )
        try:
            # Provider-wide acquisition can wait behind any scoped preflight.
            # Re-resolve the lifecycle/source plan only after that wait, before
            # migration SQL is read or the provider-private database is opened.
            current_plan = activation_migration_plan(
                db_path=db_path,
                plugin_id=plugin_id,
                activation_candidates=activation_candidates,
                source_conflicts=source_conflicts,
            )
            if current_plan != plan:
                raise PluginMigrationError(
                    "plugin activation migration plan changed before execution"
                )
            migrations = load_plugin_migrations(
                plugin_root=Path(plan.manifest_path).parent,
                migration_paths=plan.migration_paths,
            )
            plugin_db_path = plugin_database_path(app_home, plugin_id=plan.plugin_id)
            with closing(connect_plugin_database(plugin_db_path)) as plugin_connection:
                applied_count = run_plugin_migrations(
                    plugin_connection,
                    plugin_id=plan.plugin_id,
                    plugin_version=plan.version,
                    manifest_digest=plan.manifest_digest,
                    migrations=migrations,
                )
        finally:
            generation_fence.release()
    except (MemoryActiveGenerationFenceUnavailable, PluginMigrationError) as exc:
        failure_detail = str(exc)
        append_plugin_migration_event(
            db_path=db_path,
            plan=plan,
            event_type=PLUGIN_MIGRATION_FAILED_EVENT_TYPE,
            actor_id=actor_id,
            payload_extra={"failure_detail": failure_detail},
        )
        return PluginMigrationPhaseResult.failed(
            plugin_id=plan.plugin_id,
            manifest_digest=plan.manifest_digest,
            failure_detail=failure_detail,
        )

    append_plugin_migration_success_event_if_required(
        db_path=db_path,
        plan=plan,
        actor_id=actor_id,
        applied_count=applied_count,
    )
    return PluginMigrationPhaseResult.succeeded(
        plugin_id=plan.plugin_id,
        manifest_digest=plan.manifest_digest,
    )


def activation_migration_plan(
    *,
    db_path: Path,
    plugin_id: str,
    activation_candidates: tuple[ActivationManifestCandidate, ...],
    source_conflicts: tuple[SourceManifestConflict, ...],
) -> PluginActivationMigrationPlan | None:
    with closing(connect_database(db_path)) as connection:
        lifecycle = SQLitePluginLifecycleStore(connection)
        lifecycle_records = lifecycle.list_records()
        lifecycle_record = lifecycle.get(plugin_id)
        if lifecycle_record is None or lifecycle_record.state is not PluginLifecycleState.ENABLED:
            return None

        preflight_report = build_activation_preflight_report(
            lifecycle_records=lifecycle_records,
            activation_candidates=activation_candidates,
            source_conflicts=source_conflicts,
        )
        preflight_record = preflight_record_for(plugin_id, preflight_report)
        if preflight_record.blockers:
            return None

        candidate = activation_candidate_for(plugin_id, activation_candidates)
        if candidate is None or candidate.manifest is None or candidate.manifest_path is None:
            return None
        if not candidate.manifest.migrations:
            return None

        return PluginActivationMigrationPlan(
            plugin_id=lifecycle_record.plugin_id,
            name=lifecycle_record.name,
            version=lifecycle_record.version,
            manifest_path=candidate.manifest_path,
            manifest_digest=manifest_contract_digest(candidate.manifest),
            migration_paths=candidate.manifest.migrations,
        )


def append_plugin_migration_event(
    *,
    db_path: Path,
    plan: PluginActivationMigrationPlan,
    event_type: str,
    actor_id: str | None,
    payload_extra: dict[str, object],
) -> None:
    with closing(connect_database(db_path)) as connection:
        events = SQLiteEventStore(connection)
        transactions = SQLiteUnitOfWork(connection)
        with transactions.transaction():
            events.append(
                event_type=event_type,
                actor_id=actor_id,
                source=PLUGIN_EVENT_SOURCE,
                payload={
                    "plugin_id": plan.plugin_id,
                    "name": plan.name,
                    "version": plan.version,
                    "manifest_path": plan.manifest_path,
                    "manifest_digest": plan.manifest_digest,
                    **payload_extra,
                },
            )


def append_plugin_migration_success_event_if_required(
    *,
    db_path: Path,
    plan: PluginActivationMigrationPlan,
    actor_id: str | None,
    applied_count: int,
) -> None:
    with closing(connect_database(db_path)) as connection:
        events = SQLiteEventStore(connection)
        transactions = SQLiteUnitOfWork(connection)
        with transactions.transaction():
            if (
                applied_count == 0
                and latest_exact_plugin_migration_phase_type(events=events, plan=plan)
                == PLUGIN_MIGRATION_SUCCEEDED_EVENT_TYPE
            ):
                return
            events.append(
                event_type=PLUGIN_MIGRATION_SUCCEEDED_EVENT_TYPE,
                actor_id=actor_id,
                source=PLUGIN_EVENT_SOURCE,
                payload={
                    "plugin_id": plan.plugin_id,
                    "name": plan.name,
                    "version": plan.version,
                    "manifest_path": plan.manifest_path,
                    "manifest_digest": plan.manifest_digest,
                    "applied_count": applied_count,
                },
            )


def latest_exact_plugin_migration_phase_type(
    *,
    events: SQLiteEventStore,
    plan: PluginActivationMigrationPlan,
) -> str | None:
    phase_events = events.list_events_by_type(
        event_types=(
            PLUGIN_MIGRATION_SUCCEEDED_EVENT_TYPE,
            PLUGIN_MIGRATION_FAILED_EVENT_TYPE,
        )
    )
    for event in reversed(phase_events):
        if (
            event.source == PLUGIN_EVENT_SOURCE
            and event.payload.get("plugin_id") == plan.plugin_id
            and event.payload.get("manifest_digest") == plan.manifest_digest
        ):
            return event.event_type
    return None
