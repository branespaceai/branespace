"""One selected snapshot for the facts preceding runtime registration."""

from branespace.kernel.domain.domain_records.storage import (
    RecordSchemaRequest,
    RecordSchemaUnavailable,
)
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.services.extensions.plugins.activation import activation_statuses_from_events


def selected_runtime_facts(provider, *, expected_history=None):
    try:
        facts = provider.runtime_catalog_facts(expected_history=expected_history)
        return (
            facts.cursor,
            tuple(item.lifecycle for item in facts.activations),
            activation_statuses_from_events(
                item.activation_event
                for item in facts.activations
                if item.activation_event is not None
            ),
            facts.history,
        )
    except (
        CoreStorageUnavailable,
        ConversationStorageError,
        ProfilePreparationChangesUnavailable,
        ValueError,
        KeyError,
        TypeError,
    ):
        raise PluginConfigurationStorageError(
            "Selected runtime storage facts are unavailable."
        ) from None


def runtime_facts_in_snapshot(session, *, expected_history=None):
    """Read runtime facts using the caller's existing selected snapshot."""
    history = session.history.require_current(
        session.admitted_history if expected_history is None else expected_history
    )
    cursor = session.preparation_changes.read(runtime_only=True).cursor
    facts = session.lifecycle.current_activation_facts()
    records = tuple(item.lifecycle for item in facts)
    statuses = activation_statuses_from_events(
        item.activation_event for item in facts if item.activation_event is not None
    )
    return cursor, records, statuses, history


def require_prepared_record_schemas(provider, activated_plugins, *, expected_history):
    """An old activation receipt cannot bypass exact native admission on restart."""
    requests = tuple(
        RecordSchemaRequest(
            plugin.plugin_id,
            plugin.version,
            plugin.manifest_digest,
            plugin.runtime_artifact_revision,
            plugin.manifest.domain_record_types,
        )
        for plugin in activated_plugins
        if plugin.manifest.domain_record_types
    )
    if not requests:
        return
    try:
        with provider.runtime_session(readonly=True) as session, session.read_snapshot():
            session.history.require_current(expected_history)
            fields = getattr(session, "record_fields", None)
            if fields is None:
                raise RecordSchemaUnavailable("Selected native record fields are unavailable.")
            for request in requests:
                fields.require_prepared(request)
    except CoreStorageUnavailable, ConversationStorageError, ValueError:
        raise PluginConfigurationStorageError(
            "Selected native record schemas require verified preparation before runtime loading."
        ) from None
