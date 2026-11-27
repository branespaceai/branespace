"""Pure normalized row encoding and bounded canonical-evidence decoding.

The caller acquires one closed current fact set. This module neither reads
storage nor follows old credential-pointer ancestry. Canonical graph proof and
current admission remain the acquiring owner's responsibility.
"""

from __future__ import annotations

from branespace.data_layer.common.authorization_journal.ceremony.projection import schema
from branespace.data_layer.common.authorization_journal.ceremony.projection.custody import (
    _BASE as CUSTODY_FIELDS,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.custody import (
    CUSTODY_RESERVED,
    custody_id,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.evidence import (
    _binding_and_pointer,
    _disconnects,
    _events_checked,
    _lifecycle,
    _publication_facts,
    _require_quarantines,
    _require_tail_projection,
    _validation_parents,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.reducer import (
    CeremonyFoldState,
    CeremonyReducer,
)
from branespace.data_layer.common.transactions.observations import ContentDecodeMemo
from branespace.kernel.domain.external_authorizations.operations import (
    ExternalAuthorizationLease,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
    BINDING_SCHEMA_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    bounded_value,
    identity,
    record,
    value_digest,
)

_decodes = ContentDecodeMemo(maximum_entries=8)


def _id(event):
    return None if event is None else event.id


def _row(table, **values):
    if set(values) != set(schema.COLUMNS[table]):
        raise AuthorizationCeremonyUnavailable
    return values


def _prior_custody(state, operation_id):
    selected = [
        e for e in state.effects[0].values() if e.record.payload["operation_id"] == operation_id
    ]
    if selected:
        if len(selected) != 1 or selected[0].record.kind != "refresh":
            raise AuthorizationCeremonyUnavailable
        v = selected[0].record.payload
        return custody_id(
            v["authorization_id"],
            v["authority_scope"]["generation"],
            "credential",
            v["credential_revision"],
        )
    # The reservation precedes effect creation inside the same atomic command.
    pointer = state.publications[3]
    return (
        None
        if pointer is None
        else custody_id(
            pointer["authorization_id"],
            pointer["generation"],
            "credential",
            pointer["bundle_revision"],
        )
    )


def encode_state(state, *, complete=True):
    """Encode explicit reducer records; no serialized snapshot or canonical copy."""
    if type(state) is not CeremonyFoldState or type(complete) is not bool:
        raise AuthorizationCeremonyUnavailable
    output = {table: {} for table in schema.COLUMNS}
    if state.authorization_event is None:
        return output
    initial = state.authorization_event.payload["operation_record"]
    auth = initial["authorization_id"]
    validations, quarantines, binding, pointer, _, binding_revision, pointer_revision, _ = (
        state.publications
    )
    disconnects = state.disconnects[0]
    latest_disconnect = next(reversed(disconnects), None)
    head = dict(
        authorization_id=auth,
        connection_id=initial["connection_id"],
        authorization_profile_id=initial["authorization_profile_id"],
        initial_operation_id=state.initial_operation_id,
        latest_operation_id=state.latest_operation_id,
        binding_operation_id=state.binding_operation_id,
        binding_digest=None if binding is None else value_digest(BINDING_SCHEMA_ID, binding),
        lease_operation_id=state.lease.operation_id,
        lease_generation=state.lease.generation,
        lease_unresolved=int(state.lease.unresolved),
        lifecycle_state=state.lifecycle.state,
        lifecycle_revision=state.lifecycle.revision,
        lifecycle_event_id=_id(state.lifecycle_event),
        lifecycle_binding_event_id=_id(state.lifecycle_binding_event),
        lifecycle_operation_id=None
        if state.lifecycle_event is None
        else state.lifecycle_event.payload["operation_id"],
        maximum_generation=state.maximum_generation,
        current_custody_id=state.current_custody_id,
        binding_event_id=_id(state.binding_event),
        pointer_event_id=_id(state.pointer_event),
        binding_revision=binding_revision,
        pointer_revision=pointer_revision,
        last_event_id=_id(state.previous_event),
        complete=int(complete),
    )
    if "current_validation_digest" in schema.COLUMNS[schema.HEAD]:
        head["current_validation_digest"] = (
            None if pointer is None else pointer["validation_fact_digest"]
        )
    if "current_disconnect_operation_id" in schema.COLUMNS[schema.HEAD]:
        head["current_disconnect_operation_id"] = latest_disconnect
    if "maximum_generation_event_id" in schema.COLUMNS[schema.HEAD]:
        head["maximum_generation_event_id"] = _id(state.maximum_generation_event)
    output[schema.HEAD][auth] = _row(schema.HEAD, **head)
    for key, op in state.operations.items():
        output[schema.OPERATION][key] = _row(
            schema.OPERATION,
            operation_id=key,
            authorization_id=auth,
            reservation_event_id=_id(state.reservations[key]),
            latest_event_id=_id(state.operation_events[key]),
            callback_event_id=_id(state.callback_events.get(key)),
            operation_kind=op.state.kind,
            stage=op.state.stage,
            state_revision=op.state.revision,
            outcome=op.state.outcome,
            prior_custody_id=_prior_custody(state, key) if op.state.kind == "refresh" else None,
            prior_pointer_event_id=_id(state.operation_prior_pointer_events.get(key)),
        )
    for key, approval in state.approvals.items():
        v = approval.payload
        values = dict(
            approval_id=key,
            authorization_id=auth,
            operation_id=v["operation_id"],
            preparation_event_id=_id(state.preparations[key]),
            latest_event_id=_id(state.approval_events[key]),
            phase=v["phase"],
            state=v["state"],
            state_revision=v["revision"],
        )
        for field, parent in (
            ("selection_id", "registration_selection_id"),
            ("registration_id", "registration_id"),
        ):
            if field in schema.COLUMNS[schema.APPROVAL]:
                values[field] = v["parents"][parent]
        output[schema.APPROVAL][key] = _row(schema.APPROVAL, **values)
    for key, effect in state.effects[0].items():
        output[schema.EFFECT][key] = _row(
            schema.EFFECT,
            effect_id=key,
            authorization_id=auth,
            operation_id=effect.record.payload["operation_id"],
            reservation_event_id=_id(state.effects[1][key]),
            latest_event_id=_id(state.effect_events[key]),
            stage=effect.state.stage,
            state_revision=effect.state.revision,
            dispatched=int(effect.state.dispatched),
        )
    for key, custody in state.custody[0].items():
        v = custody.record
        output[schema.CUSTODY][key] = _row(
            schema.CUSTODY,
            custody_id=key,
            authorization_id=auth,
            operation_id=v["operation_id"],
            reservation_event_id=_id(state.custody[1][key]),
            latest_event_id=_id(state.custody_events[key]),
            generation=v["generation"],
            bundle_kind=v["bundle_kind"],
            bundle_revision=v["bundle_revision"],
            status=custody.state.status,
            state_revision=custody.state.revision,
        )
    for key, validation in validations.items():
        v = validation.payload
        output[schema.VALIDATION][validation.digest] = _row(
            schema.VALIDATION,
            validation_digest=validation.digest,
            authorization_id=auth,
            operation_id=key,
            source_event_id=_id(state.validation_events[key]),
            generation=v["generation"],
            bundle_revision=v["bundle_revision"],
        )
    for key, v in quarantines.items():
        output[schema.QUARANTINE][key] = _row(
            schema.QUARANTINE,
            operation_id=key,
            authorization_id=auth,
            source_event_id=_id(state.quarantine_events[key]),
            generation=v["generation"],
            bundle_revision=v["bundle_revision"],
        )
    for key, d in disconnects.items():
        output[schema.DISCONNECT][key] = _row(
            schema.DISCONNECT,
            operation_id=key,
            authorization_id=auth,
            request_event_id=_id(state.disconnects[1][key]),
            request_lifecycle_event_id=_id(state.disconnect_lifecycle_events.get(key)),
            retirement_event_id=_id(state.disconnect_retirements.get(key)),
            proof_event_id=_id(state.disconnect_events[key]) if d.proof is not None else None,
        )
    return output


def decode_state(rows, events, *, authorization_id):
    """Decode one bounded current fact closure; never acquire missing witnesses."""
    try:
        return _decodes.read(
            (authorization_id, rows, events), lambda: _decode_state(rows, events, authorization_id)
        )
    except AuthorizationCeremonyUnavailable:
        raise
    except KeyError, TypeError, ValueError, AttributeError, StopIteration:
        raise AuthorizationCeremonyUnavailable from None


def _decode_state(rows, events, auth):
    from branespace.data_layer.common.authorization_journal.ceremony.projection.entity_records import (
        decode_entities,
    )

    identity(auth)
    if set(rows) - set(schema.COLUMNS):
        raise AuthorizationCeremonyUnavailable
    rows = {table: rows.get(table, {}) for table in schema.COLUMNS}
    integers = {
        "lease_generation",
        "lease_unresolved",
        "lifecycle_revision",
        "maximum_generation",
        "binding_revision",
        "pointer_revision",
        "complete",
        "state_revision",
        "dispatched",
        "generation",
        "bundle_revision",
    }
    for table, values in rows.items():
        for key, row in values.items():
            if any(
                type(row[name]) is not int or not 0 <= row[name] < 2**63
                for name in integers & row.keys()
            ):
                raise AuthorizationCeremonyUnavailable
            if (
                set(row) != set(schema.COLUMNS[table])
                or row[schema.PRIMARY_KEYS[table]] != key
                or row["authorization_id"] != auth
            ):
                raise AuthorizationCeremonyUnavailable
    if set(rows[schema.HEAD]) != {auth}:
        raise AuthorizationCeremonyUnavailable
    head = rows[schema.HEAD][auth]
    if type(head["complete"]) is not int or head["complete"] not in (0, 1):
        raise AuthorizationCeremonyUnavailable
    # Intermediate prefixes live only in the admitted writer's reducer. They
    # are never reconstructed by a public read or treated as completed state.
    if not head["complete"]:
        raise AuthorizationCeremonyUnavailable
    events = _events_checked(events, auth)
    entities = decode_entities(rows, events, auth)
    validations, validation_events, quarantines, quarantine_events = _publication_facts(
        rows, events, entities
    )
    binding, pointer, binding_event, pointer_event = _binding_and_pointer(
        head, events, entities, validations, validation_events
    )
    _require_quarantines(quarantines, quarantine_events, entities, events, binding)
    disconnects, disconnect_events, disconnect_retirements = _disconnects(
        rows, events, entities, auth
    )
    latest = entities["operations"][head["latest_operation_id"]]
    candidates = [
        event
        for event in events.values()
        if event.event_type == "kernel.connection_authorization.oauth.operation.reserved"
        and event.payload["operation_id"] == head["initial_operation_id"]
    ]
    if len(candidates) != 1:
        raise AuthorizationCeremonyUnavailable
    initial_event = candidates[0]
    initial = initial_event.payload["operation_record"]
    if initial["lease_generation"] != 1:
        raise AuthorizationCeremonyUnavailable
    lifecycle_event = (
        None if head["lifecycle_event_id"] is None else events[head["lifecycle_event_id"]]
    )
    lifecycle = _lifecycle(head, lifecycle_event, events, validations)
    last = events[head["last_event_id"]]
    _require_tail_projection(rows, head, last)
    if any(event.sequence > last.sequence for event in events.values()):
        raise AuthorizationCeremonyUnavailable
    if (
        initial["connection_id"],
        initial["authorization_profile_id"],
    ) != (head["connection_id"], head["authorization_profile_id"]):
        raise AuthorizationCeremonyUnavailable
    for op in entities["operations"].values():
        if any(
            op.record.payload[field] != initial[field]
            for field in (
                "connection_id",
                "authorization_profile_id",
                "authorization_profile_digest",
            )
        ):
            raise AuthorizationCeremonyUnavailable
        if op.record.payload["lease_generation"] > latest.record.payload["lease_generation"]:
            raise AuthorizationCeremonyUnavailable
    unresolved = latest.state.stage == "settled" and (
        latest.state.outcome == "outcome_unknown"
        or (
            latest.state.outcome == "no_effect"
            and latest.record.payload["predecessor_state"] == "outcome_unknown"
        )
    )
    lease = ExternalAuthorizationLease(
        latest.record.payload["lease_generation"],
        latest.record.payload["operation_id"]
        if latest.state.stage != "settled" or unresolved
        else None,
        unresolved,
    )
    if (head["lease_generation"], head["lease_operation_id"], head["lease_unresolved"]) != (
        lease.generation,
        lease.operation_id,
        int(lease.unresolved),
    ) or type(head["lease_unresolved"]) is not int:
        raise AuthorizationCeremonyUnavailable
    current = [item for item in entities["custody"][0].values() if item.state.status == "current"]
    if (
        len(current) != int(pointer is not None)
        or (None if not current else current[0].record["subject_id"]) != head["current_custody_id"]
    ):
        raise AuthorizationCeremonyUnavailable
    if pointer is not None and any(
        current[0].record[field] != pointer[field]
        for field in ("authorization_id", "generation", "bundle_revision")
    ):
        raise AuthorizationCeremonyUnavailable
    if head["current_validation_digest"] != (
        None if pointer is None else pointer["validation_fact_digest"]
    ):
        raise AuthorizationCeremonyUnavailable
    if head["current_disconnect_operation_id"] != next(reversed(disconnects[0]), None):
        raise AuthorizationCeremonyUnavailable
    maximum_event = (
        None
        if head["maximum_generation_event_id"] is None
        else events[head["maximum_generation_event_id"]]
    )
    if maximum_event is None:
        if type(head["maximum_generation"]) is not int or head["maximum_generation"] != 0:
            raise AuthorizationCeremonyUnavailable
    elif (
        maximum_event.event_type != CUSTODY_RESERVED
        or maximum_event.payload["generation"] != head["maximum_generation"]
    ):
        raise AuthorizationCeremonyUnavailable
    if maximum_event is not None:
        value = record(bounded_value(maximum_event.payload, maximum_bytes=8192), CUSTODY_FIELDS)
        for field in (
            "schema_version",
            "revision",
            "generation",
            "bundle_revision",
            "lease_generation",
        ):
            if type(value[field]) is not int or not 1 <= value[field] < 2**63:
                raise AuthorizationCeremonyUnavailable
        if type(value["expected_revision"]) is not int or value["bundle_kind"] not in (
            "pending",
            "credential",
        ):
            raise AuthorizationCeremonyUnavailable
        if (
            value["schema_version"] != 1
            or value["revision"] != 1
            or value["expected_revision"] != 0
            or value["subject_id"]
            != custody_id(
                value["authorization_id"],
                value["generation"],
                value["bundle_kind"],
                value["bundle_revision"],
            )
        ):
            raise AuthorizationCeremonyUnavailable
    if any(
        item.record["generation"] > head["maximum_generation"]
        for item in entities["custody"][0].values()
    ):
        raise AuthorizationCeremonyUnavailable
    for op_id, validation in validations.items():
        if op_id == lease.operation_id and validation.digest != head["current_validation_digest"]:
            validation.require_parents(
                **_validation_parents(
                    validation, validation_events[op_id], entities, events, binding
                )
            )
    state = CeremonyFoldState(
        **entities,
        lifecycle=lifecycle,
        lease=lease,
        authorization_event=initial_event,
        publications=(
            validations,
            quarantines,
            binding,
            pointer,
            binding_event if binding is not None else None,
            head["binding_revision"],
            head["pointer_revision"],
            None,
        ),
        disconnects=disconnects,
        previous_event=last,
        initial_operation_id=head["initial_operation_id"],
        latest_operation_id=head["latest_operation_id"],
        maximum_generation=head["maximum_generation"],
        current_custody_id=head["current_custody_id"],
        binding_operation_id=head["binding_operation_id"],
        lifecycle_event=lifecycle_event,
        lifecycle_binding_event=None
        if head["lifecycle_binding_event_id"] is None
        else events[head["lifecycle_binding_event_id"]],
        binding_event=binding_event,
        pointer_event=pointer_event,
        validation_events=validation_events,
        quarantine_events=quarantine_events,
        disconnect_events=disconnect_events,
        disconnect_retirements=disconnect_retirements,
        disconnect_lifecycle_events={
            key: None
            if row["request_lifecycle_event_id"] is None
            else events[row["request_lifecycle_event_id"]]
            for key, row in rows[schema.DISCONNECT].items()
        },
        maximum_generation_event=maximum_event,
        operation_prior_pointer_events={
            key: events[row["prior_pointer_event_id"]]
            for key, row in rows[schema.OPERATION].items()
            if row["prior_pointer_event_id"] is not None
        },
    )
    CeremonyReducer(auth, rules=None, dependencies=None, state=state).finish()
    encoded = encode_state(state)
    if encoded != rows:
        raise AuthorizationCeremonyUnavailable
    return state
