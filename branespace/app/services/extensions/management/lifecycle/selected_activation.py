"""Selected Core activation, with migrations confined to plugin-private storage."""

from dataclasses import asdict

from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.extensions.management.persistence.storage import (
    ValidatedConfigurationTransactions,
)
from branespace.app.services.governance.authorizations.registration.plugins import (
    PluginRegistrationUnavailable,
    publish_activated_registrations,
    validate_plugin_registration_declarations,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
)
from branespace.kernel.ports.external_authorizations.registrations import (
    RegistrationPersistenceUnavailable,
    RegistrationPublicationConflict,
)
from branespace.kernel.services.extensions.plugins.activation import (
    PluginActivationService,
    activation_candidate_for,
)


def activate_selected_plugin(
    *, home, plugin_id, plugin_source_roots, actor_id, expected_identity, storage_provider
):
    # These imports avoid a module cycle with the existing public command owner.
    from .commands import (
        PluginActivationCommandError,
        activation_migration_artifact_precondition_passes,
        activation_migration_phase_result,
        activation_runtime_artifact_phase_is_current,
        activation_runtime_artifact_phase_result,
        require_current_plugin_identity,
    )
    from .dtos import PluginActivationCommandResult

    app_home = resolve_home(home)
    plugin_source_roots = tuple(plugin_source_roots)
    discovery = discover_source_plugins(plugin_source_roots)
    candidates = discover_activation_manifest_candidates(discovery)
    candidate = activation_candidate_for(plugin_id, candidates)
    if candidate is not None and candidate.manifest is not None:
        try:
            validate_plugin_registration_declarations(candidate.manifest)
        except PluginRegistrationUnavailable:
            raise PluginActivationCommandError("plugin_registration_unavailable") from None

    def validate_current(session):
        require_current_plugin_identity(
            plugin_id=plugin_id,
            discovery=discovery,
            lifecycle_record=session.lifecycle.get(plugin_id),
            expected_identity=expected_identity,
        )

    with storage_provider.runtime_session(readonly=True) as session, session.read_snapshot():
        validate_current(session)
    # Immutable local artifact staging is a separate effect. Success is not an
    # activation receipt; the owner verifies it again under the Core write gate.
    phase = activation_runtime_artifact_phase_result(
        app_home=app_home,
        plugin_id=plugin_id,
        activation_candidates=candidates,
    )
    migration_phase = None
    if activation_migration_artifact_precondition_passes(
        app_home=app_home,
        plugin_id=plugin_id,
        activation_candidates=candidates,
        runtime_artifact_phase_result=phase,
        storage_provider=storage_provider,
    ):
        migration_phase = activation_migration_phase_result(
            app_home=app_home,
            plugin_id=plugin_id,
            activation_candidates=candidates,
            source_conflicts=discovery.conflicts,
            actor_id=actor_id,
            storage_provider=storage_provider,
            validate_current=validate_current,
            runtime_artifact_phase_result=phase,
        )
    with storage_provider.runtime_session() as session:
        owner = PluginActivationService(
            events=session.events,
            transactions=ValidatedConfigurationTransactions(
                session, lambda: validate_current(session)
            ),
        )
        result = owner.activate(
            plugin_id=plugin_id,
            read_lifecycle_records=session.lifecycle.list_records,
            activation_candidates=candidates,
            source_conflicts=discovery.conflicts,
            read_existing_activation_events=lambda: session.events.list_events_by_type(
                event_types=(
                    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                )
            ),
            actor_id=actor_id,
            migration_phase_result=migration_phase,
            runtime_artifact_phase_result=phase,
            runtime_artifact_phase_validator=lambda current: (
                activation_runtime_artifact_phase_is_current(
                    app_home=app_home,
                    phase=current,
                )
            ),
        )
        if result.activated and candidate is not None and candidate.manifest is not None:
            try:
                publish_activated_registrations(
                    storage=session,
                    plugin_source_roots=plugin_source_roots,
                    manifest=candidate.manifest,
                )
            except (
                PluginRegistrationUnavailable,
                RegistrationPersistenceUnavailable,
                RegistrationPublicationConflict,
            ):
                raise PluginActivationCommandError("plugin_registration_unavailable") from None
    return PluginActivationCommandResult(**asdict(result))


def registration_preflight_entries(entries, candidates):
    """Validate inert declarations before advertising an activation as eligible."""
    from dataclasses import replace

    from .dtos import PluginPreflightBlockerResult

    invalid = set()
    for candidate in candidates:
        if candidate.manifest is not None:
            try:
                validate_plugin_registration_declarations(candidate.manifest)
            except PluginRegistrationUnavailable:
                invalid.add(candidate.plugin_id)
    return tuple(
        replace(
            entry,
            preflight_state="blocked",
            blockers=(
                *entry.blockers,
                PluginPreflightBlockerResult(
                    code="plugin_registration_unavailable",
                    detail="Plugin authorization registration declarations are invalid.",
                ),
            ),
        )
        if entry.plugin_id in invalid and entry.preflight_state == "eligible"
        else entry
        for entry in entries
    )
