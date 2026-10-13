"""Atomic authority publication; storage engines share these exact rules."""

from dataclasses import replace

from branespace.kernel.domain.extensions.registry_sources import (
    PLUGIN_REGISTRY_SOURCE_EVENT_SOURCE,
    PLUGIN_REGISTRY_SOURCE_REPLACED_EVENT_TYPE,
    new_plugin_registry_source_revision,
    plugin_registry_source_event_payload,
    validate_plugin_registry_command_origin,
    validate_plugin_registry_timestamp,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

from .facts import (
    EVENT_SOURCE,
    EVENT_TYPE,
    AcquisitionAuthorityError,
    fact_digest,
    read_state,
    require_source,
)


def commit_fact(
    *,
    session,
    source_id,
    expected_revision,
    history_id,
    binding_id,
    kind,
    body,
    timestamp,
    command_origin,
    actor_id=None,
):
    validate_plugin_registry_command_origin(command_origin)
    validate_plugin_registry_timestamp(timestamp)
    with session.transaction() as scope:
        session.require_participants(scope)
        source = require_source(session.registry_sources.get(source_id), expected_revision)
        current_history = session.history.current(scope=scope)
        if current_history.history_id != history_id or timestamp < source.updated_at:
            raise AcquisitionAuthorityError("Core history or source timestamp changed.")
        state = read_state(session, source)
        prospective = replace(
            source, revision=new_plugin_registry_source_revision(), updated_at=timestamp
        )
        payload = {
            "schema_version": 1,
            "source_id": source_id,
            "identity": source.document.identity_digest,
            "binding_id": binding_id,
            "history_id": history_id,
            "previous_fact": state.head,
            "previous_revision": source.revision,
            "revision": prospective.revision,
            "kind": kind,
            "body": to_json_compatible(body),
            "command_origin": command_origin,
        }
        state.apply(payload)
        session.events.append(
            event_type=EVENT_TYPE, actor_id=actor_id, source=EVENT_SOURCE, payload=payload
        )
        session.events.append(
            event_type=PLUGIN_REGISTRY_SOURCE_REPLACED_EVENT_TYPE,
            actor_id=actor_id,
            source=PLUGIN_REGISTRY_SOURCE_EVENT_SOURCE,
            payload=plugin_registry_source_event_payload(
                prospective,
                previous_revision=source.revision,
                command_origin=command_origin,
                acquisition_fact_digest="sha256:" + fact_digest(payload),
            ),
        )
        actual = session.registry_sources.replace(
            record=prospective, expected_revision=source.revision
        )
        if actual != prospective:
            raise AcquisitionAuthorityError("Acquisition source projection differs from its event.")
        return actual, state
