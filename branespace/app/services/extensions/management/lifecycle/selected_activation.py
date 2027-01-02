"""Plugin activation through the selected instance storage contracts."""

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
from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable
from branespace.kernel.ports.external_authorizations.registrations import (
    RegistrationPersistenceUnavailable,
    RegistrationPublicationConflict,
)
from branespace.kernel.services.extensions.plugins.activation import (
    PluginActivationService,
    activation_candidate_for,
    manifest_contract_digest,
    preflight_record_for,
)
from branespace.kernel.services.extensions.plugins.activation_current import (
    ACTIVATION_HISTORY_EVENT_TYPES,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    build_activation_preflight_report,
)

from .managed_skills import ManagedSkillEvents


def activate_selected_plugin(
    *,
    home,
    plugin_id,
    plugin_source_roots,
    actor_id,
    expected_identity,
    storage_provider,
    require_managed_skill=False,
):
    # These imports avoid a module cycle with the existing public command owner.
    from .commands import (
        PluginActivationCommandError,
        PluginLifecycleIdentityConflict,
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
        preflight = preflight_record_for(
            plugin_id,
            build_activation_preflight_report(
                lifecycle_records=session.lifecycle.list_records(),
                activation_candidates=candidates,
                source_conflicts=discovery.conflicts,
            ),
        )
    # Only an eligible release may stage immutable local artifacts. This snapshot
    # is not activation authority: the owner repeats preflight under the write gate.
    phase = None
    if preflight.eligible and not preflight.skipped:
        phase = activation_runtime_artifact_phase_result(
            app_home=app_home,
            plugin_id=plugin_id,
            activation_candidates=candidates,
        )
    with storage_provider.runtime_session() as session:

        def verify_record_schema(request):
            fields = getattr(session, "record_fields", None)
            if fields is None:
                return False
            try:
                fields.require_prepared(request)
            except RecordSchemaUnavailable:
                return False
            return True

        events = ManagedSkillEvents(session, app_home, discovery, plugin_id)

        def validate_writer():
            validate_current(session)
            events.verify(required=require_managed_skill)
            if events.digest is not None and (
                candidate is None
                or candidate.manifest is None
                or manifest_contract_digest(candidate.manifest) != events.digest
            ):
                raise PluginLifecycleIdentityConflict("managed skill activation changed")

        owner = PluginActivationService(
            events=events,
            transactions=ValidatedConfigurationTransactions(session, validate_writer),
        )
        result = owner.activate(
            plugin_id=plugin_id,
            read_lifecycle_records=session.lifecycle.list_records,
            activation_candidates=candidates,
            source_conflicts=discovery.conflicts,
            read_existing_activation_events=lambda: session.events.list_events_by_type(
                event_types=ACTIVATION_HISTORY_EVENT_TYPES
            ),
            actor_id=actor_id,
            runtime_artifact_phase_result=phase,
            record_schema_validator=verify_record_schema,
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
    return PluginActivationCommandResult(
        **asdict(result),
        managed_skill_manifest_digest=(
            events.digest if result.activated and events.digest == result.manifest_digest else None
        ),
    )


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
