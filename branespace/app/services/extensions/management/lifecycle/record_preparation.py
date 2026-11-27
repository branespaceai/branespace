"""Prepare one installed record schema under existing exclusive setup custody.

The installed lifecycle coordinator may invoke this while Core is stopped. It is
not an HTTP DDL endpoint or an extra user-facing maintenance command.
"""

from contextlib import nullcontext

from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.runtime.storage.personal_history import (
    prepare_with_checkpoints,
    supports_recoverable_preparation,
)
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.bootstrap.home.paths import resolve_home
from branespace.bootstrap.storage.runtime import require_storage_maintenance
from branespace.kernel.domain.domain_records.storage import (
    RecordSchemaApprovalChanged,
    RecordSchemaPreparationInputs,
    RecordSchemaRequest,
    RecordSchemaUnavailable,
)
from branespace.kernel.services.extensions.plugins.activation import (
    activation_candidate_for,
    manifest_contract_digest,
    preflight_record_for,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    build_activation_preflight_report,
)


class RecordPreparationRecoveryUnsupported(RecordSchemaUnavailable):
    """The selected storage package cannot prove a safe supervised recovery."""


def prepare_record_schema_under_maintenance(
    *,
    home,
    plugin_id,
    plugin_source_roots,
    custody,
    vault=None,
    expected_request=None,
    selected_storage=None,
    expected_intent=None,
    progress=None,
    explicit_resume=False,
):
    home = resolve_home(home)
    require_storage_maintenance(custody, home)
    if explicit_resume and expected_intent is None:
        raise RecordSchemaUnavailable("Resuming requires the original approved plugin update.")
    with (
        nullcontext(selected_storage)
        if selected_storage is not None
        else select_core_storage(home, vault=vault)
    ) as selected:
        if expected_intent is not None:
            from .record_handoff import RecordPreparationIntent

            if type(expected_intent) is not RecordPreparationIntent:
                raise RecordSchemaUnavailable("The approved preparation is unavailable.")
            expected_intent.require_binding(selected)
        port = selected.record_schema_maintenance()
        if port is None:
            raise RecordSchemaUnavailable(
                "The selected adapter cannot prepare native record schemas."
            )
        inputs = (
            port.inspect_preparation_inputs(
                plugin_id, activation_failure_event_id=expected_intent.activation_failure_event_id
            )
            if expected_intent is not None
            else port.inspect_preparation_inputs(plugin_id)
        )
        if (
            type(inputs) is not RecordSchemaPreparationInputs
            or inputs.plugin_id != plugin_id
            or inputs.revision != selected.binding.admitted_revision
        ):
            raise RecordSchemaApprovalChanged("Record preparation input selection differs.")
        request = inspect_record_schema_preparation(
            home=home,
            plugin_id=plugin_id,
            plugin_source_roots=plugin_source_roots,
            selected=selected,
            maintenance_inputs=inputs,
        )
        if expected_intent is not None:
            from .preparation_decision import preparation_decision_from_inputs

            if (
                not expected_intent.matches_request(request)
                or preparation_decision_from_inputs(inputs, expected_intent) != "resumable"
            ):
                raise RecordSchemaApprovalChanged("The approved preparation decision changed.")
        if expected_request is not None and request != expected_request:
            raise RecordSchemaApprovalChanged(
                "The plugin changed before record schema preparation."
            )
        if request is None:
            return None
        # This receipt is not activation. Activation repeats current candidate and
        # artifact admission and verifies this exact native receipt in its writer.
        operation = getattr(port, "resume", port.prepare) if explicit_resume else port.prepare
        return prepare_with_checkpoints(
            operation, request, expected_inputs=inputs, progress=progress
        )


def inspect_record_schema_preparation(
    *, home, plugin_id, plugin_source_roots, selected, maintenance_inputs=None
):
    """Capture the exact installed release without requiring runtime admission during recovery."""
    if maintenance_inputs is None:
        with (
            selected.conversation_storage().runtime_session(readonly=True) as session,
            session.read_snapshot(),
        ):
            lifecycle = session.lifecycle.list_records()
            pending = session.plugin_activity.has_pending_agent_activity()
    else:
        record = maintenance_inputs.lifecycle_record
        lifecycle = () if record is None else (record,)
        pending = maintenance_inputs.has_pending_agent_activity
    return _preparation_request(home, plugin_id, plugin_source_roots, selected, lifecycle, pending)


def inspect_web_preparation(*, home, plugin_source_roots, selected, result, actor_id):
    """Capture lifecycle, the initiating decision and pending work in one runtime snapshot."""
    from .preparation_decision import preparation_decision_id

    if not supports_recoverable_preparation(selected.record_schema_maintenance()):
        raise RecordPreparationRecoveryUnsupported(
            "Update the selected storage adapter to enable recoverable plugin updates."
        )
    with (
        selected.conversation_storage().runtime_session(readonly=True) as session,
        session.read_snapshot(),
    ):
        lifecycle = session.lifecycle.list_records()
        pending = session.plugin_activity.has_pending_agent_activity()
        history_id = session.admitted_history.history_id
        decision_id = preparation_decision_id(
            session=session,
            plugin_id=result.plugin_id,
            version=result.version,
            manifest_digest=result.manifest_digest,
            runtime_artifact_revision=result.runtime_artifact_revision,
            actor_id=actor_id,
        )
    return (
        _preparation_request(
            home, result.plugin_id, plugin_source_roots, selected, lifecycle, pending
        ),
        decision_id,
        history_id,
    )


def _preparation_request(home, plugin_id, plugin_source_roots, selected, lifecycle, pending):
    from .commands import (
        activation_runtime_artifact_phase_is_current,
        activation_runtime_artifact_phase_result,
    )

    discovery = discover_source_plugins(tuple(plugin_source_roots))
    candidates = discover_activation_manifest_candidates(discovery)
    candidate = activation_candidate_for(plugin_id, candidates)
    if candidate is None or candidate.manifest is None:
        raise RecordSchemaApprovalChanged(
            "Record preparation requires an exact installed candidate."
        )
    manifest = candidate.manifest
    if not manifest.domain_record_types:
        return None
    preflight = preflight_record_for(
        plugin_id,
        build_activation_preflight_report(
            lifecycle_records=lifecycle,
            activation_candidates=candidates,
            source_conflicts=discovery.conflicts,
        ),
    )
    if not preflight.eligible or preflight.skipped:
        raise RecordSchemaApprovalChanged("The plugin is not eligible for record preparation.")
    # Active work is never stopped implicitly by preparing a schema.
    if pending:
        raise RecordSchemaUnavailable("Active work postpones record schema preparation.")
    port = selected.record_schema_maintenance()
    if port is None:
        raise RecordSchemaUnavailable("The selected adapter cannot prepare native record schemas.")
    phase = activation_runtime_artifact_phase_result(
        app_home=resolve_home(home),
        plugin_id=plugin_id,
        activation_candidates=candidates,
    )
    if manifest.runtime_artifacts and (
        phase is None
        or not activation_runtime_artifact_phase_is_current(app_home=home, phase=phase)
    ):
        raise RecordSchemaApprovalChanged("Record preparation requires verified plugin artifacts.")
    return RecordSchemaRequest(
        manifest.id,
        manifest.version,
        manifest_contract_digest(manifest),
        None if phase is None else phase.runtime_artifact_revision,
        manifest.domain_record_types,
    )
