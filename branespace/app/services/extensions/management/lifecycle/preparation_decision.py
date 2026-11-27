"""Resolve one native handoff against its current canonical activation decision."""

from branespace.kernel.domain.domain_records.storage import (
    RecordSchemaApprovalChanged,
    RecordSchemaPreparationInputs,
    RecordSchemaUnavailable,
)
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
from branespace.kernel.services.extensions.plugins.activation import (
    ACTIVATION_RECORD_SCHEMA_REQUIRED,
    activation_statuses_from_events,
)


def _status_for(
    lifecycle, event, *, plugin_id, version, manifest_digest, runtime_artifact_revision
):
    if (
        lifecycle is None
        or lifecycle.plugin_id != plugin_id
        or lifecycle.version != version
        or lifecycle.state is not PluginLifecycleState.ENABLED
        or event is None
    ):
        raise RecordSchemaApprovalChanged("The approved installed plugin is no longer current.")
    status = activation_statuses_from_events((event,)).get(plugin_id)
    if status is None or (
        status.version,
        status.manifest_path,
        status.manifest_digest,
        status.runtime_artifact_revision,
    ) != (version, lifecycle.manifest_path, manifest_digest, runtime_artifact_revision):
        raise RecordSchemaApprovalChanged("The plugin's current activation decision differs.")
    return status


def preparation_decision_id(
    *, session, plugin_id, version, manifest_digest, runtime_artifact_revision, actor_id
):
    """Pin the durable rejection from the initiating activation's installation."""
    facts = session.lifecycle.current_activation_facts(plugin_ids=(plugin_id,))
    if len(facts) != 1:
        raise RecordSchemaApprovalChanged("The plugin's activation decision cannot be confirmed.")
    event = facts[0].activation_event
    status = _status_for(
        facts[0].lifecycle,
        event,
        plugin_id=plugin_id,
        version=version,
        manifest_digest=manifest_digest,
        runtime_artifact_revision=runtime_artifact_revision,
    )
    if (
        status.activated
        or status.failure_code != ACTIVATION_RECORD_SCHEMA_REQUIRED
        or event.actor_id != actor_id
    ):
        raise RecordSchemaApprovalChanged(
            "The initiating activation decision is no longer current."
        )
    return status.event_id


def preparation_decision_from_inputs(inputs, intent):
    """A matching success permits readback. Only the original failure permits preparation."""
    if (
        type(inputs) is not RecordSchemaPreparationInputs
        or inputs.plugin_id != intent.plugin_id
        or inputs.history.history_id != intent.storage_history_id
    ):
        raise RecordSchemaApprovalChanged("The approved storage history changed.")
    if inputs.has_pending_agent_activity:
        raise RecordSchemaUnavailable("Active work postpones record schema preparation.")
    identity = dict(
        plugin_id=intent.plugin_id,
        version=intent.version,
        manifest_digest=intent.manifest_digest,
        runtime_artifact_revision=intent.runtime_artifact_revision,
    )
    original = _status_for(inputs.lifecycle_record, inputs.activation_failure, **identity)
    if (
        original.event_id == intent.activation_failure_event_id
        and not original.activated
        and original.failure_code == ACTIVATION_RECORD_SCHEMA_REQUIRED
        and inputs.activation_failure.actor_id == intent.actor_id
    ):
        if inputs.activation_event == inputs.activation_failure and not inputs.subsequent_decisions:
            return "resumable"
        if (
            inputs.activation_event is not None
            and inputs.subsequent_decisions == (inputs.activation_event,)
            and inputs.activation_event.actor_id == intent.actor_id
            and _status_for(inputs.lifecycle_record, inputs.activation_event, **identity).activated
        ):
            return "already_activated"
    raise RecordSchemaApprovalChanged(
        "The plugin's activation decision changed. Review the update again."
    )
