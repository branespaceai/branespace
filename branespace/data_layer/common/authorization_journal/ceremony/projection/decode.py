"""Decode bounded ceremony entity witnesses without storage or history traversal.

The caller supplies complete, finite entity paths and independently checks the
current head and graph. Historical authorization authority is established by the
canonical writer; this module verifies each loaded entity's local canonical
ancestry, immutable coordinates, envelope and normalized current row.
"""

from __future__ import annotations

from collections.abc import Mapping

from branespace.data_layer.common.authorization_journal.ceremony.projection import schema
from branespace.data_layer.common.authorization_journal.ceremony.projection.custody import (
    _BASE,
    _COORDINATES,
    _OBSERVED,
    CUSTODY_OBSERVED,
    CUSTODY_RESERVED,
    AuthorizationCustodySnapshot,
    custody_id,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.publications import (
    _FIELDS as PUBLICATION_FIELDS,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.publications import (
    POINTER_PUBLISHED,
)
from branespace.kernel.domain.external_authorizations.effects import ExternalCustodyState
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
    POINTER_SCHEMA_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
    OAuthRefreshEffect,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.approval_events import (
    APPROVAL_TRANSITIONED_EVENT,
    replay_approval_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
    EFFECT_EVENT_FIELDS,
    replay_effect_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OPERATION_EVENT_SOURCE,
    OPERATION_EVENTS,
    OPERATION_RESERVED_EVENT,
    OPERATION_SETTLED_EVENT,
    OPERATION_STAGED_EVENT,
    OAuthCallbackAdmission,
    replay_operation_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    bounded_value,
    digest,
    identity,
    record,
    value_digest,
)


def _unavailable():
    raise AuthorizationCeremonyUnavailable


def require_envelope(event, authorization_id, operation):
    """Validate provenance using the acting operation's immutable reservation."""
    value = event.payload
    if (
        type(event) is not Event
        or event.source != OPERATION_EVENT_SOURCE
        or value.get("authorization_id") != authorization_id
        or value.get("operation_id") != operation.payload["operation_id"]
        or operation.payload["authorization_id"] != authorization_id
        or (
            "lease_generation" in value
            and value["lease_generation"] != operation.payload["lease_generation"]
        )
        or event.actor_id
        != (
            "ai.branespace.core.connections"
            if operation.payload["operation_kind"] == "refresh"
            else "local.node.operator"
        )
    ):
        _unavailable()


def _rows(rows, table, events, start):
    values = rows.get(table, {})
    if not isinstance(values, Mapping):
        _unavailable()
    result = []
    for key, value in values.items():
        if (
            not isinstance(value, Mapping)
            or set(value) != set(schema.COLUMNS[table])
            or value[schema.PRIMARY_KEYS[table]] != key
        ):
            _unavailable()
        identity(key)
        result.append(value)
    return sorted(result, key=lambda value: events[value[start]].sequence)


def _path(events, row, kinds, start, end, *, entity_id, limit):
    key = row[entity_id]
    path = sorted(
        (
            event
            for event in events.values()
            if event.event_type in kinds and event.payload.get("subject_id") == key
        ),
        key=lambda event: event.sequence,
    )
    if (
        not 1 <= len(path) <= limit
        or path[0].id != row[start]
        or path[-1].id != row[end]
        or any(a.sequence >= b.sequence for a, b in zip(path, path[1:], strict=False))
    ):
        _unavailable()
    return path


def _equal(row, **expected):
    for key, value in expected.items():
        if row[key] != value or (type(value) is int and type(row[key]) is not int):
            _unavailable()


def _reservation_records(events, authorization_id):
    result = {}
    for event in events.values():
        if event.event_type != OPERATION_RESERVED_EVENT:
            continue
        operation = replay_operation_event(None, event.event_type, event.payload).record
        require_envelope(event, authorization_id, operation)
        key = operation.payload["operation_id"]
        if key in result:
            _unavailable()
        result[key] = operation
    return result


def _operations(rows, events, authorization_id, reservations):
    operations, introducing, settlements, latest, callbacks, callback_events = (
        {},
        {},
        {},
        {},
        {},
        {},
    )
    for row in _rows(rows, schema.OPERATION, events, "reservation_event_id"):
        path = _path(
            events,
            row,
            OPERATION_EVENTS,
            "reservation_event_id",
            "latest_event_id",
            entity_id="operation_id",
            limit=7,
        )
        current = None
        callback_event = None
        for event in path:
            require_envelope(event, authorization_id, reservations[row["operation_id"]])
            current = replay_operation_event(current, event.event_type, event.payload)
            if (
                event.event_type == OPERATION_STAGED_EVENT
                and event.payload["to_stage"] == "exchanging"
            ):
                if callback_event is not None:
                    _unavailable()
                callback_event = event
                callbacks[row["operation_id"]] = OAuthCallbackAdmission(
                    event.payload["callback_record"]
                )
            if event.event_type == OPERATION_SETTLED_EVENT:
                settlements[row["operation_id"]] = event
        _equal(
            row,
            authorization_id=authorization_id,
            operation_id=current.record.payload["operation_id"],
            operation_kind=current.state.kind,
            stage=current.state.stage,
            state_revision=current.state.revision,
            outcome=current.state.outcome,
            callback_event_id=None if callback_event is None else callback_event.id,
        )
        key = row["operation_id"]
        operations[key], introducing[key], latest[key] = current, path[0], path[-1]
        if callback_event is not None:
            callback_events[key] = callback_event
    return {
        "operations": operations,
        "reservations": introducing,
        "settlements": settlements,
        "operation_events": latest,
        "callbacks": callbacks,
        "callback_events": callback_events,
    }


def _approvals(rows, events, authorization_id, reservations):
    approvals, preparations, latest, digests = {}, {}, {}, {}
    for row in _rows(rows, schema.APPROVAL, events, "preparation_event_id"):
        path = _path(
            events,
            row,
            (APPROVAL_TRANSITIONED_EVENT,),
            "preparation_event_id",
            "latest_event_id",
            entity_id="approval_id",
            limit=3,
        )
        current = None
        for event in path:
            require_envelope(event, authorization_id, reservations[row["operation_id"]])
            current = replay_approval_event(current, event.event_type, event.payload)
        _equal(
            row,
            authorization_id=authorization_id,
            approval_id=current.payload["approval_id"],
            operation_id=current.payload["operation_id"],
            phase=current.payload["phase"],
            state=current.payload["state"],
            state_revision=current.payload["revision"],
            selection_id=current.payload["parents"]["registration_selection_id"],
            registration_id=current.payload["parents"]["registration_id"],
        )
        key = row["approval_id"]
        approvals[key], preparations[key], latest[key] = current, path[0], path[-1]
        digests[key] = (current, current.digest)
    return {
        "approvals": approvals,
        "preparations": preparations,
        "approval_events": latest,
        "approval_digests": digests,
    }


def _effects(rows, events, authorization_id, reservations):
    effects, introducing, latest = {}, {}, {}
    for row in _rows(rows, schema.EFFECT, events, "reservation_event_id"):
        path = _path(
            events,
            row,
            EFFECT_EVENT_FIELDS,
            "reservation_event_id",
            "latest_event_id",
            entity_id="effect_id",
            limit=3,
        )
        current = None
        for event in path:
            require_envelope(event, authorization_id, reservations[row["operation_id"]])
            current = replay_effect_event(current, event.event_type, event.payload)
        _equal(
            row,
            authorization_id=authorization_id,
            effect_id=current.record.payload["effect_id"],
            operation_id=current.record.payload["operation_id"],
            stage=current.state.stage,
            state_revision=current.state.revision,
            dispatched=int(current.state.dispatched),
        )
        key = row["effect_id"]
        effects[key], introducing[key], latest[key] = current, path[0], path[-1]
    return {"effects": (effects, introducing), "effect_events": latest}


def _custody_value(event, authorization_id, reservations):
    value = record(
        bounded_value(event.payload, maximum_bytes=8192),
        _BASE if event.event_type == CUSTODY_RESERVED else _OBSERVED,
    )
    require_envelope(event, authorization_id, reservations[value["operation_id"]])
    for key in ("subject_id", "authorization_id", "operation_id"):
        identity(value[key])
    for key in ("revision", "generation", "bundle_revision", "lease_generation"):
        if type(value[key]) is not int or not 1 <= value[key] < 2**63:
            _unavailable()
    if (
        type(value["schema_version"]) is not int
        or value["schema_version"] != 1
        or type(value["expected_revision"]) is not int
        or value["bundle_kind"] not in ("pending", "credential")
        or value["subject_id"] != custody_id(*(value[key] for key in _COORDINATES))
    ):
        _unavailable()
    return value


def _custody(rows, events, authorization_id, reservations):
    items, introducing, latest = {}, {}, {}
    for row in _rows(rows, schema.CUSTODY, events, "reservation_event_id"):
        path = _path(
            events,
            row,
            (CUSTODY_RESERVED, CUSTODY_OBSERVED),
            "reservation_event_id",
            "latest_event_id",
            entity_id="custody_id",
            limit=7,
        )
        original = None
        state = ExternalCustodyState()
        for event in path:
            value = _custody_value(event, authorization_id, reservations)
            if event.event_type == CUSTODY_RESERVED:
                if original is not None or (value["revision"], value["expected_revision"]) != (
                    1,
                    0,
                ):
                    _unavailable()
                original = value
            else:
                if (
                    original is None
                    or any(value[key] != original[key] for key in _COORDINATES)
                    or value["expected_revision"] != state.revision
                    or value["revision"] != state.revision + 1
                    or value["from_status"] != state.status
                    or (
                        original["bundle_kind"] == "pending"
                        and value["to_status"] in ("current", "superseded_unretired")
                    )
                ):
                    _unavailable()
                digest(value["evidence_digest"])
                state = state.observe(expected=state, successor=value["to_status"])
        if original is None:
            _unavailable()
        _equal(
            row,
            custody_id=original["subject_id"],
            authorization_id=authorization_id,
            operation_id=original["operation_id"],
            generation=original["generation"],
            bundle_kind=original["bundle_kind"],
            bundle_revision=original["bundle_revision"],
            status=state.status,
            state_revision=state.revision,
        )
        key = row["custody_id"]
        items[key] = AuthorizationCustodySnapshot(original, state)
        introducing[key], latest[key] = path[0], path[-1]
    return {"custody": (items, introducing), "custody_events": latest}


def _prior_custody(rows, effects, events, authorization_id, reservations):
    for row in rows.get(schema.OPERATION, {}).values():
        refresh = [
            effect
            for effect in effects.values()
            if effect.record.payload["operation_id"] == row["operation_id"]
            and type(effect.record) is OAuthRefreshEffect
        ]
        if len(refresh) > 1:
            _unavailable()
        expected = None
        if refresh:
            if row["operation_kind"] != "refresh":
                _unavailable()
            value = refresh[0].record.payload
            expected = custody_id(
                value["authorization_id"],
                value["authority_scope"]["generation"],
                "credential",
                value["credential_revision"],
            )
        if row["prior_pointer_event_id"] is not None:
            event = events[row["prior_pointer_event_id"]]
            if event.event_type != POINTER_PUBLISHED or row["operation_kind"] != "refresh":
                _unavailable()
            value = record(
                bounded_value(event.payload, maximum_bytes=65536),
                PUBLICATION_FIELDS[POINTER_PUBLISHED],
            )
            require_envelope(event, authorization_id, reservations[value["operation_id"]])
            for key in ("revision", "generation", "bundle_revision", "lease_generation"):
                if type(value[key]) is not int or not 1 <= value[key] < 2**63:
                    _unavailable()
            if (
                type(value["schema_version"]) is not int
                or value["schema_version"] != 1
                or type(value["expected_revision"]) is not int
                or value["expected_revision"] != value["revision"] - 1
                or value["subject_id"] != authorization_id
            ):
                _unavailable()
            if value["prior_pointer_digest"] is not None:
                digest(value["prior_pointer_digest"])
            pointer = record(
                value["pointer_record"],
                {
                    "schema_id",
                    "schema_version",
                    "authorization_id",
                    "generation",
                    "bundle_revision",
                    "candidate_metadata_digest",
                    "binding_digest",
                    "validation_fact_digest",
                },
            )
            if (
                pointer["schema_id"] != POINTER_SCHEMA_ID
                or type(pointer["schema_version"]) is not int
                or pointer["schema_version"] != 1
                or pointer["authorization_id"] != authorization_id
                or event.sequence >= events[row["reservation_event_id"]].sequence
                or value["pointer_digest"] != value_digest(POINTER_SCHEMA_ID, pointer)
                or value["validation_fact_digest"] != pointer["validation_fact_digest"]
            ):
                _unavailable()
            for key in ("generation", "bundle_revision"):
                if (
                    type(pointer[key]) is not int
                    or not 1 <= pointer[key] < 2**63
                    or pointer[key] != value[key]
                ):
                    _unavailable()
            for key in ("candidate_metadata_digest", "binding_digest", "validation_fact_digest"):
                digest(pointer[key])
            expected = custody_id(
                authorization_id, pointer["generation"], "credential", pointer["bundle_revision"]
            )
            if refresh and (
                value["pointer_digest"] != refresh[0].record.payload["credential_pointer_digest"]
                or pointer["generation"]
                != refresh[0].record.payload["authority_scope"]["generation"]
                or pointer["bundle_revision"] != refresh[0].record.payload["credential_revision"]
            ):
                _unavailable()
        elif refresh:
            _unavailable()
        _equal(row, prior_custody_id=expected)


def decode_entities(rows, events, authorization_id):
    """Return normalized reducer entities from supplied, bounded canonical paths.

    Rows use ``{table: {primary_key: column_mapping}}``; events use exact IDs.
    Reservation witnesses for custody's acting operations are required even if
    those operations are not themselves selected as materialized entity rows.
    """
    try:
        identity(authorization_id)
        if not isinstance(rows, Mapping) or not isinstance(events, Mapping):
            _unavailable()
        sequences = set()
        for key, event in events.items():
            if type(event) is not Event or key != event.id or event.sequence in sequences:
                _unavailable()
            sequences.add(event.sequence)
        reservations = _reservation_records(events, authorization_id)
        result = _operations(rows, events, authorization_id, reservations)
        result.update(_approvals(rows, events, authorization_id, reservations))
        result.update(_effects(rows, events, authorization_id, reservations))
        result.update(_custody(rows, events, authorization_id, reservations))
        _prior_custody(rows, result["effects"][0], events, authorization_id, reservations)
        return result
    except AuthorizationCeremonyUnavailable:
        raise
    except KeyError, TypeError, ValueError, AttributeError, StopIteration:
        raise AuthorizationCeremonyUnavailable from None
