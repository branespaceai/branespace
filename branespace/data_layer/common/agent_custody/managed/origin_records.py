"""Canonical managed context and node binding rows.

PostgreSQL and SQLite use separate configuration columns. The remaining
adapters store the same configuration as a JSON document.
"""

import json
from dataclasses import fields, replace

from branespace.kernel.domain.governance.identity import IDENTITY_EVENT_SOURCE, PrincipalScope
from branespace.kernel.domain.governance.managed_identity import (
    LOCAL_NODE_CONTEXT_RELATION,
    MANAGED_CONTEXT_JOINED,
    MANAGED_CONTEXT_LEFT,
    MANAGED_CONTEXT_OWNER_RELATION,
    MANAGED_CONTEXT_REJOINED,
    LocalManagedContext,
    LocalManagedNodeBinding,
    LocalNodeBindingError,
    ManagedContextConfiguration,
    ManagedContextError,
    require_local_node_context,
    require_local_node_transition,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from branespace.kernel.services.branes.identity_facts import require_relation_fact


def context_from_flat_row(row):
    configuration = ManagedContextConfiguration(
        **{
            item.name: row["remote_context_id" if item.name == "context_id" else item.name]
            for item in fields(ManagedContextConfiguration)
        }
    )
    return _context_from_row(row, configuration)


def _context_from_row(row, configuration):
    return LocalManagedContext(
        row["context_id"],
        row["ownership_relation_id"],
        row["local_principal_id"],
        configuration,
        PrincipalScope(row["remote_principal_id"], row["remote_private_space_id"]),
        row["state"],
        row["revision"],
        row["joined_event_id"],
        row["source_event_id"],
    )


def context_flat_values(context):
    return {
        "context_id": context.context_id,
        "ownership_relation_id": context.ownership_relation_id,
        "local_principal_id": context.local_principal_id,
        "configuration_digest": context.configuration.digest,
        **{
            "remote_context_id" if key == "context_id" else key: value
            for key, value in context.configuration.payload().items()
        },
        "remote_principal_id": context.remote_scope.principal_id,
        "remote_private_space_id": context.remote_scope.private_space_id,
        "state": context.state,
        "revision": context.revision,
        "joined_event_id": context.joined_event_id,
        "source_event_id": context.source_event_id,
    }


def context_from_json_row(record):
    configuration = ManagedContextConfiguration.from_payload(
        json.loads(
            record["configuration_json"], object_pairs_hook=json_object_without_duplicate_keys
        )
    )
    return _context_from_row(record, configuration)


def context_json_values(context):
    return {
        "context_id": context.context_id,
        "ownership_relation_id": context.ownership_relation_id,
        "local_principal_id": context.local_principal_id,
        "configuration_digest": context.configuration.digest,
        "configuration_json": json.dumps(
            context.configuration.payload(),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ),
        "remote_principal_id": context.remote_scope.principal_id,
        "remote_private_space_id": context.remote_scope.private_space_id,
        "state": context.state,
        "revision": context.revision,
        "joined_event_id": context.joined_event_id,
        "source_event_id": context.source_event_id,
    }


def read_context_projection(store, row, first, recent, brane, local_principal_id):
    if row is None and not first and not recent and brane is None:
        return None
    if row is None or len(first) != 1 or not recent or brane is None:
        raise ManagedContextError("Managed context projection needs repair.")
    context = store._record(row)
    if context.local_principal_id != local_principal_id:
        raise ManagedContextError("Managed context does not belong to this local principal.")
    if context.configuration.digest != row["configuration_digest"]:
        raise ManagedContextError("Managed context configuration digest differs.")
    store._history(context, first[0], recent)
    store._graph(context, brane, first[0].sequence)
    return context


def require_context_transition(store, row, context, expected_revision):
    if row is None or type(expected_revision) is not int:
        raise ManagedContextError("Managed context revision changed.")
    previous = store._record(row)
    if (
        previous.revision != expected_revision
        or context.revision != expected_revision + 1
        or previous.state == context.state
        or replace(
            previous,
            state=context.state,
            revision=context.revision,
            source_event_id=context.source_event_id,
        )
        != context
    ):
        raise ManagedContextError("Managed context transition changes immutable facts.")


def require_context_owner(context, relation, relation_event, brane_event, before):
    require_relation_fact(
        relation,
        relation_event,
        relation_type=MANAGED_CONTEXT_OWNER_RELATION,
        participants=(
            RelationParticipant("owner", RelationTargetType.BRANE, context.local_principal_id, 1),
            RelationParticipant("context", RelationTargetType.BRANE, context.context_id, 2),
        ),
    )
    if not brane_event.sequence < relation_event.sequence < before:
        raise ManagedContextError("Managed context graph causality is invalid.")


def require_context_history(context, first, recent):
    if (
        first.id != context.joined_event_id
        or first.event_type != MANAGED_CONTEXT_JOINED
        or first.source != IDENTITY_EVENT_SOURCE
        or (first.payload != context.payload() | {"state": "active", "revision": 1})
    ):
        raise ManagedContextError("Managed context contradicts its initial join.")
    if len(recent) != min(context.revision, 2):
        raise ManagedContextError("Managed context lifecycle history is incomplete.")
    for offset, event in enumerate(recent):
        revision = context.revision - offset
        state = "left" if revision % 2 == 0 else "active"
        event_type = (
            MANAGED_CONTEXT_JOINED
            if revision == 1
            else MANAGED_CONTEXT_LEFT
            if state == "left"
            else MANAGED_CONTEXT_REJOINED
        )
        if (
            event.source != IDENTITY_EVENT_SOURCE
            or event.event_type != event_type
            or event.payload != context.payload() | {"state": state, "revision": revision}
            or (revision == 1 and event.id != first.id)
            or (revision > 1 and event.sequence <= first.sequence)
        ):
            raise ManagedContextError("Managed context lifecycle history is inconsistent.")
    if recent[0].id != context.source_event_id or recent[0].payload != context.payload():
        raise ManagedContextError("Managed context projection is stale or inconsistent.")


def node_binding_from_row(row):
    return LocalManagedNodeBinding.from_payload(
        json.loads(row["payload_json"], object_pairs_hook=json_object_without_duplicate_keys),
        prepared_event_id=row["prepared_event_id"],
        source_event_id=row["source_event_id"],
    )


def node_binding_values(binding):
    return {
        "binding_id": binding.binding_id,
        "context_id": binding.context_id,
        "local_principal_id": binding.local_principal_id,
        "credential_id": binding.manifest.credential_id,
        "revision": binding.revision,
        "payload_json": json.dumps(
            binding.payload(),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ),
        "prepared_event_id": binding.prepared_event_id,
        "source_event_id": binding.source_event_id,
    }


def require_node_binding_history(binding, first, recent):
    initial = LocalManagedNodeBinding.from_payload(
        first.payload, prepared_event_id=first.id, source_event_id=first.id
    )
    expected = replace(
        binding,
        context_revision=initial.context_revision,
        vault_confirmed=False,
        state="prepared",
        node_id=None,
        node_revision=None,
        revision=1,
        prepared_event_id=first.id,
        source_event_id=first.id,
    )
    if (
        initial != expected
        or initial.context_revision > binding.context_revision
        or first.id != binding.prepared_event_id
        or (first.source != IDENTITY_EVENT_SOURCE)
        or (recent[0].source != IDENTITY_EVENT_SOURCE)
        or (recent[0].id != binding.source_event_id)
        or (recent[0].payload != binding.payload())
        or (len(recent) != min(binding.revision, 2))
    ):
        raise LocalNodeBindingError("Local node canonical history is inconsistent.")
    if binding.revision == 1:
        if recent[0] != first:
            raise LocalNodeBindingError("Local node preparation is ambiguous.")
        return
    previous = LocalManagedNodeBinding.from_payload(
        recent[1].payload, prepared_event_id=first.id, source_event_id=recent[1].id
    )
    if recent[1].source != IDENTITY_EVENT_SOURCE or first.sequence > recent[1].sequence:
        raise LocalNodeBindingError("Local node transition provenance is inconsistent.")
    require_local_node_transition(previous, binding, recent[0].event_type)


def read_node_binding_projection(store, row, first, recent, brane, local_principal_id):
    if row is None and not first and not recent and brane is None:
        return None
    if row is None or len(first) != 1 or not recent or brane is None:
        raise LocalNodeBindingError("Local node projection needs repair.")
    binding = store._record(row)
    if binding.local_principal_id != local_principal_id or any(
        row[key] != value for key, value in store._values(binding).items()
    ):
        raise LocalNodeBindingError("Local node projection differs from canonical custody.")
    context = store._contexts.get(binding.context_id, local_principal_id=local_principal_id)
    require_local_node_context(binding, context)
    if binding.context_revision > context.revision:
        raise LocalNodeBindingError("Local node context revision is inconsistent.")
    store._history(binding, first[0], recent)
    store._graph(binding, brane, first[0].sequence)
    return binding


def require_node_binding_relation(events, relations, binding, brane_event, before):
    if len(relations) != 1 or relations[0].id != binding.context_relation_id:
        raise LocalNodeBindingError("Local node context ownership is ambiguous.")
    relation = relations[0]
    relation_event = events.get_event(relation.source_event_id)
    require_relation_fact(
        relation,
        relation_event,
        relation_type=LOCAL_NODE_CONTEXT_RELATION,
        participants=(
            RelationParticipant("context", RelationTargetType.BRANE, binding.context_id, 1),
            RelationParticipant("node_binding", RelationTargetType.BRANE, binding.binding_id, 2),
        ),
    )
    if not brane_event.sequence < relation_event.sequence < before:
        raise LocalNodeBindingError("Local node graph causality is inconsistent.")


def require_node_binding_update(store, row, binding, expected_revision, event_type):
    if row is None or type(expected_revision) is not int or row["revision"] != expected_revision:
        raise LocalNodeBindingError("Local node custody revision changed.")
    require_local_node_transition(store._record(row), binding, event_type)
