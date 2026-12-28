"""Pure closed evidence checks for the bounded OAuth current read model."""

from __future__ import annotations

from dataclasses import replace

from branespace.data_layer.common.authorization_journal.ceremony.commands.disconnect import (
    _PROOF_FIELDS,
    _REQUEST_FIELDS,
    _RETIRE_FIELDS,
    PROVEN,
    REQUESTED,
    RETIRED,
    DisconnectSnapshot,
    _checked,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection import schema
from branespace.data_layer.common.authorization_journal.ceremony.projection.ceremony_records import (
    _LIFECYCLE,
    _LIFECYCLE_FIELDS,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.custody import (
    CUSTODY_OBSERVED,
    CUSTODY_RESERVED,
    AuthorizationCustodySnapshot,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.publications import (
    _FIELDS,
    BINDING_PUBLISHED,
    CANDIDATE_VALIDATED,
    POINTER_PUBLISHED,
    QUARANTINE_RECORDED,
    candidate_parents,
    quarantine_event,
    validation_event,
)
from branespace.kernel.domain.external_authorizations.effects import ExternalCustodyState
from branespace.kernel.domain.external_authorizations.operations import (
    ExternalAuthorizationState,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.kernel.services.connections.oauth._authorization.credentials import (
    BINDING_SCHEMA_ID,
    POINTER_SCHEMA_ID,
    OAuthCredentialBundleMetadata,
    OAuthCredentialValidation,
    authorization_binding,
    credential_pointer,
)
from branespace.kernel.services.connections.oauth._authorization.refresh import (
    REFRESH_VALIDATION_SCHEMA_ID,
    OAuthRefreshValidation,
)
from branespace.kernel.services.connections.oauth._journals.approval_events import (
    APPROVAL_TRANSITIONED_EVENT,
    operation_authority,
)
from branespace.kernel.services.connections.oauth._journals.effect_events import (
    EFFECT_EVENT_FIELDS,
    EFFECT_RESERVED_EVENT,
    replay_effect_event,
)
from branespace.kernel.services.connections.oauth._operation_records.events import (
    OPERATION_EVENT_SOURCE,
    OPERATION_EVENTS,
    OPERATION_RESERVED_EVENT,
    OPERATION_SETTLED_EVENT,
    OPERATION_STAGED_EVENT,
    replay_operation_event,
)
from branespace.kernel.services.connections.oauth._protocol.values import (
    bounded_value,
    digest,
    identity,
    record,
    value_digest,
)


def _events_checked(events, auth):
    result = {}
    sequences = set()
    for key, event in events.items():
        if (
            type(event) is not Event
            or key != event.id
            or event.id in result
            or type(event.sequence) is not int
            or event.sequence <= 0
            or event.sequence in sequences
        ):
            raise AuthorizationCeremonyUnavailable
        identity(key)
        if event.source != OPERATION_EVENT_SOURCE or event.payload.get("authorization_id") != auth:
            raise AuthorizationCeremonyUnavailable
        result[key] = event
        sequences.add(event.sequence)
    kinds = {
        *OPERATION_EVENTS,
        APPROVAL_TRANSITIONED_EVENT,
        *EFFECT_EVENT_FIELDS,
        CUSTODY_RESERVED,
        CUSTODY_OBSERVED,
        CANDIDATE_VALIDATED,
        BINDING_PUBLISHED,
        POINTER_PUBLISHED,
        QUARANTINE_RECORDED,
        _LIFECYCLE,
        REQUESTED,
        RETIRED,
        PROVEN,
    }
    if any(event.event_type not in kinds for event in result.values()):
        raise AuthorizationCeremonyUnavailable
    reservations = {}
    for event in result.values():
        if event.event_type == OPERATION_RESERVED_EVENT:
            op_id = event.payload["operation_id"]
            if op_id in reservations:
                raise AuthorizationCeremonyUnavailable
            reservations[op_id] = replay_operation_event(None, event.event_type, event.payload)
    for event in result.values():
        if event.event_type == REQUESTED:
            actor = "local.node.operator"
        else:
            op = reservations.get(event.payload.get("operation_id"))
            if op is None:
                raise AuthorizationCeremonyUnavailable
            actor = (
                "ai.branespace.core.connections"
                if op.state.kind == "refresh"
                else "local.node.operator"
            )
        if event.actor_id != actor:
            raise AuthorizationCeremonyUnavailable
    return result


def _at(events, subject_id, kinds, sequence, replay):
    current = None
    for event in sorted(events.values(), key=lambda item: item.sequence):
        if (
            event.sequence <= sequence
            and event.event_type in kinds
            and event.payload.get("subject_id") == subject_id
        ):
            current = replay(current, event.event_type, event.payload)
    if current is None:
        raise AuthorizationCeremonyUnavailable
    return current


def _custody_at(events, current, sequence):
    state = ExternalCustodyState()
    key = current.record["subject_id"]
    for event in sorted(events.values(), key=lambda item: item.sequence):
        if (
            event.sequence <= sequence
            and event.event_type == CUSTODY_OBSERVED
            and event.payload["subject_id"] == key
        ):
            state = state.observe(expected=state, successor=event.payload["to_status"])
    return AuthorizationCustodySnapshot(current.record, state)


def _publication_event(event, kind):
    if event.event_type != kind:
        raise AuthorizationCeremonyUnavailable
    v = record(bounded_value(event.payload, maximum_bytes=65536), _FIELDS[kind])
    for field in (
        "schema_version",
        "revision",
        "expected_revision",
        "generation",
        "lease_generation",
    ):
        if (
            type(v[field]) is not int
            or not (0 if field == "expected_revision" else 1) <= v[field] < 2**63
        ):
            raise AuthorizationCeremonyUnavailable
    if (
        v["schema_version"] != 1
        or v["subject_id"] != v["authorization_id"]
        or v["revision"] != v["expected_revision"] + 1
    ):
        raise AuthorizationCeremonyUnavailable
    return v


def _canonical_pointer(event):
    v = _publication_event(event, POINTER_PUBLISHED)
    pointer = record(
        v["pointer_record"],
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
    ):
        raise AuthorizationCeremonyUnavailable
    for field in ("generation", "bundle_revision"):
        if type(pointer[field]) is not int or not 1 <= pointer[field] < 2**63:
            raise AuthorizationCeremonyUnavailable
    if type(v["bundle_revision"]) is not int:
        raise AuthorizationCeremonyUnavailable
    for field in ("authorization_id", "generation", "bundle_revision", "validation_fact_digest"):
        if pointer[field] != v[field]:
            raise AuthorizationCeremonyUnavailable
    for field in ("candidate_metadata_digest", "binding_digest", "validation_fact_digest"):
        digest(pointer[field])
    if value_digest(POINTER_SCHEMA_ID, pointer) != v["pointer_digest"]:
        raise AuthorizationCeremonyUnavailable
    return pointer


def _prior_pointer(events, effect):
    expected = effect.record.payload["credential_pointer_digest"]
    matches = [
        event
        for event in events.values()
        if event.event_type == POINTER_PUBLISHED and event.payload.get("pointer_digest") == expected
    ]
    if len(matches) != 1:
        raise AuthorizationCeremonyUnavailable
    return _canonical_pointer(matches[0])


def _publication_facts(rows, events):
    def source_sequence(item):
        return events[item[1]["source_event_id"]].sequence

    validations, validation_events, quarantines, quarantine_events = {}, {}, {}, {}
    for key, row in sorted(rows[schema.VALIDATION].items(), key=source_sequence):
        event = events[row["source_event_id"]]
        v = _publication_event(event, CANDIDATE_VALIDATED)
        cls = (
            OAuthRefreshValidation
            if v["validation_fact"].get("schema_id") == REFRESH_VALIDATION_SCHEMA_ID
            else OAuthCredentialValidation
        )
        validation = cls(v["validation_fact"])
        if (
            v != validation_event(validation)
            or key != validation.digest
            or row
            != dict(
                validation_digest=key,
                authorization_id=v["authorization_id"],
                operation_id=v["operation_id"],
                source_event_id=event.id,
                generation=v["generation"],
                bundle_revision=v["bundle_revision"],
            )
            or v["operation_id"] in validations
        ):
            raise AuthorizationCeremonyUnavailable
        validations[v["operation_id"]], validation_events[v["operation_id"]] = validation, event
    for key, row in sorted(rows[schema.QUARANTINE].items(), key=source_sequence):
        event = events[row["source_event_id"]]
        v = _publication_event(event, QUARANTINE_RECORDED)
        if row != dict(
            operation_id=v["operation_id"],
            authorization_id=v["authorization_id"],
            source_event_id=event.id,
            generation=v["generation"],
            bundle_revision=v["bundle_revision"],
        ):
            raise AuthorizationCeremonyUnavailable
        quarantines[key], quarantine_events[key] = v, event
    return validations, validation_events, quarantines, quarantine_events


def _validation_parents(validation, event, entities, events, binding):
    v = validation.payload
    operation = _at(
        events, v["operation_id"], OPERATION_EVENTS, event.sequence, replay_operation_event
    )
    approval = next(
        a for a in entities["approvals"].values() if a.digest == v["approval_record_digest"]
    )
    effects = tuple(
        _at(events, key, EFFECT_EVENT_FIELDS, event.sequence, replay_effect_event)
        for key, effect in entities["effects"][0].items()
        if effect.record.payload["operation_id"] == v["operation_id"]
        and entities["effects"][1][key].sequence <= event.sequence
    )
    custody = tuple(
        _custody_at(events, item, event.sequence)
        for key, item in entities["custody"][0].items()
        if item.record["operation_id"] == v["operation_id"]
        and entities["custody"][1][key].sequence <= event.sequence
    )
    pointer = {"bundle_revision": v["expected_credential_revision"]}
    if operation.state.kind == "refresh":
        effect = next(e for e in effects if e.record.kind == "refresh")
        pointer = _prior_pointer(events, effect)
    return candidate_parents(
        operation=operation,
        approval=approval,
        effects=effects,
        custody=custody,
        lifecycle=ExternalAuthorizationState(
            "refreshing" if operation.state.kind == "refresh" else "authorizing",
            v["expected_authorization_revision"],
        ),
        pointer=pointer,
        binding=binding,
    )


def _binding_and_pointer(head, events, entities, validations, validation_events):
    binding_event = None if head["binding_event_id"] is None else events[head["binding_event_id"]]
    pointer_event = None if head["pointer_event_id"] is None else events[head["pointer_event_id"]]
    binding = pointer = None
    if binding_event is not None and binding_event.event_type != RETIRED:
        v = _publication_event(binding_event, BINDING_PUBLISHED)
        validation = validations[v["operation_id"]]
        operation = entities["operations"][v["operation_id"]]
        approval = next(
            a
            for a in entities["approvals"].values()
            if a.digest == validation.payload["approval_record_digest"]
        )
        if type(validation) is not OAuthCredentialValidation:
            raise AuthorizationCeremonyUnavailable
        binding = authorization_binding(
            validation=validation, operation=operation, approval=approval
        )
        if (
            v["binding_record"] != binding
            or v["binding_digest"] != value_digest(BINDING_SCHEMA_ID, binding)
            or v["validation_fact_digest"] != validation.digest
            or v["revision"] != head["binding_revision"]
            or head["binding_operation_id"] != v["operation_id"]
            or v["generation"] != validation.payload["generation"]
            or v["lease_generation"] != validation.payload["lease_generation"]
            or validation_events[v["operation_id"]].sequence >= binding_event.sequence
        ):
            raise AuthorizationCeremonyUnavailable
        if v["prior_binding_digest"] is not None:
            digest(v["prior_binding_digest"])
        validation.require_parents(
            **_validation_parents(
                validation, validation_events[v["operation_id"]], entities, events, binding
            )
        )
    if pointer_event is not None and pointer_event.event_type != RETIRED:
        pointer = _canonical_pointer(pointer_event)
        v = pointer_event.payload
        validation = validations[v["operation_id"]]
        if (
            binding is None
            or pointer != credential_pointer(validation=validation, binding=binding)
            or v["revision"] != head["pointer_revision"]
            or v["generation"] != validation.payload["generation"]
            or v["lease_generation"] != validation.payload["lease_generation"]
            or validation_events[v["operation_id"]].sequence >= pointer_event.sequence
        ):
            raise AuthorizationCeremonyUnavailable
        validation.require_parents(
            **_validation_parents(
                validation, validation_events[v["operation_id"]], entities, events, binding
            )
        )
        if type(validation) is OAuthRefreshValidation:
            if v["prior_pointer_digest"] != validation.payload["prior_pointer_digest"]:
                raise AuthorizationCeremonyUnavailable
        elif (
            binding_event is None
            or binding_event.sequence + 1 != pointer_event.sequence
            or binding_event.payload["operation_id"] != v["operation_id"]
        ):
            raise AuthorizationCeremonyUnavailable
        if v["prior_pointer_digest"] is not None:
            digest(v["prior_pointer_digest"])
    if (binding_event is None) != (pointer_event is None):
        raise AuthorizationCeremonyUnavailable
    if binding_event is None:
        if (
            head["binding_revision"]
            or head["pointer_revision"]
            or head["binding_operation_id"] is not None
        ):
            raise AuthorizationCeremonyUnavailable
    elif binding_event.event_type == RETIRED or pointer_event.event_type == RETIRED:
        if binding_event != pointer_event or head["binding_operation_id"] is not None:
            raise AuthorizationCeremonyUnavailable
        v = _checked(binding_event, _RETIRE_FIELDS)
        if (
            v["binding_revision"] != head["binding_revision"]
            or v["pointer_revision"] != head["pointer_revision"]
        ):
            raise AuthorizationCeremonyUnavailable
    if (binding is None) != (pointer is None):
        raise AuthorizationCeremonyUnavailable
    return binding, pointer, binding_event, pointer_event


def _require_quarantines(quarantines, quarantine_events, entities, events, binding):
    for op_id, value in quarantines.items():
        event = quarantine_events[op_id]
        operation = _at(events, op_id, OPERATION_EVENTS, event.sequence, replay_operation_event)
        approval = operation_authority(entities["approvals"].values(), operation, binding)
        effects = tuple(
            _at(events, key, EFFECT_EVENT_FIELDS, event.sequence, replay_effect_event)
            for key, effect in entities["effects"][0].items()
            if effect.record.payload["operation_id"] == op_id
            and entities["effects"][1][key].sequence <= event.sequence
        )
        custody = tuple(
            _custody_at(events, item, event.sequence)
            for key, item in entities["custody"][0].items()
            if item.record["operation_id"] == op_id
            and entities["custody"][1][key].sequence <= event.sequence
        )
        pointer = None
        if operation.state.kind == "refresh":
            pointer = _prior_pointer(events, next(e for e in effects if e.record.kind == "refresh"))
        parents = candidate_parents(
            operation=operation,
            approval=approval,
            effects=effects,
            custody=custody,
            lifecycle=ExternalAuthorizationState(
                "refreshing" if operation.state.kind == "refresh" else "authorizing",
                operation.record.payload["expected_authorization_revision"] + 1,
            ),
            pointer=pointer,
            binding=binding,
        )
        expected = quarantine_event(
            operation=operation,
            approval=approval,
            effect=parents["effect"],
            custody=parents["custody"],
            candidate=None
            if value["candidate_metadata"] is None
            else OAuthCredentialBundleMetadata(value["candidate_metadata"]),
            diagnostic_code=value["diagnostic_code"],
            protocol_error_code=value["protocol_error_code"],
            binding=binding,
            pointer=pointer,
        )
        if value != expected:
            raise AuthorizationCeremonyUnavailable


def _disconnects(rows, events, entities, auth):
    items, introductions, latest, retirements = {}, {}, {}, {}
    for key, row in sorted(
        rows[schema.DISCONNECT].items(),
        key=lambda pair: events[pair[1]["request_event_id"]].sequence,
    ):
        request = events[row["request_event_id"]]
        if (
            request.event_type != REQUESTED
            or request.payload["authorization_id"] != auth
            or request.payload["operation_id"] != key
        ):
            raise AuthorizationCeremonyUnavailable
        value = _checked(request, _REQUEST_FIELDS)
        initial_id = rows[schema.HEAD][auth]["initial_operation_id"]
        initial = next(
            e.payload["operation_record"]
            for e in events.values()
            if e.event_type == OPERATION_RESERVED_EVENT and e.payload["operation_id"] == initial_id
        )
        if (
            value["connection_id"] != initial["connection_id"]
            or value["requested_at_epoch_ms"] <= 0
        ):
            raise AuthorizationCeremonyUnavailable
        reservation = next(
            (
                e
                for e in events.values()
                if e.event_type == OPERATION_RESERVED_EVENT and e.payload["operation_id"] == key
            ),
            None,
        )
        if reservation is not None and reservation.sequence <= request.sequence:
            raise AuthorizationCeremonyUnavailable
        requested_lifecycle = (
            None
            if row["request_lifecycle_event_id"] is None
            else events[row["request_lifecycle_event_id"]]
        )
        if requested_lifecycle is None:
            request_revision = 0
        else:
            if (
                requested_lifecycle.event_type != _LIFECYCLE
                or requested_lifecycle.sequence >= request.sequence
            ):
                raise AuthorizationCeremonyUnavailable
            prior = record(
                bounded_value(requested_lifecycle.payload, maximum_bytes=4096), _LIFECYCLE_FIELDS
            )
            if (
                prior["schema_version"] != 1
                or prior["authorization_id"] != auth
                or prior["subject_id"] != auth
                or type(prior["revision"]) is not int
                or type(prior["expected_revision"]) is not int
                or prior["revision"] != prior["expected_revision"] + 1
            ):
                raise AuthorizationCeremonyUnavailable
            ExternalAuthorizationState(prior["to_state"], prior["revision"])
            request_revision = prior["revision"]
        if value["expected_authorization_revision"] != request_revision:
            raise AuthorizationCeremonyUnavailable
        retirement = (
            None if row["retirement_event_id"] is None else events[row["retirement_event_id"]]
        )
        proof = None if row["proof_event_id"] is None else events[row["proof_event_id"]]
        item = DisconnectSnapshot(value)
        if retirement is not None:
            if retirement.event_type != RETIRED or retirement.sequence <= request.sequence:
                raise AuthorizationCeremonyUnavailable
            v = _checked(retirement, _RETIRE_FIELDS)
            if (
                v["request_digest"] != item.digest
                or v["operation_id"] != key
                or v["authorization_id"] != auth
            ):
                raise AuthorizationCeremonyUnavailable
            for coord in ("binding", "pointer"):
                if v[f"{coord}_revision"] != v[f"expected_{coord}_revision"] + 1:
                    raise AuthorizationCeremonyUnavailable
            operation = _at(
                events, key, OPERATION_EVENTS, retirement.sequence, replay_operation_event
            )
            preceding = next(
                (e for e in events.values() if e.sequence + 1 == retirement.sequence), None
            )
            if (
                operation.state.kind != "disconnect"
                or operation.state.stage != "disconnecting"
                or v["lease_generation"] != operation.record.payload["lease_generation"]
                or preceding is None
                or preceding.event_type != OPERATION_STAGED_EVENT
                or preceding.payload["operation_id"] != key
            ):
                raise AuthorizationCeremonyUnavailable
            digest(v["custody_inventory_digest"])
            item = replace(item, retirement=v)
            retirements[key] = retirement
        if proof is not None:
            if (
                retirement is None
                or proof.event_type != PROVEN
                or proof.sequence <= retirement.sequence
            ):
                raise AuthorizationCeremonyUnavailable
            v = _checked(proof, _PROOF_FIELDS)
            if (
                v["request_digest"] != item.digest
                or v["operation_id"] != key
                or v["authorization_id"] != auth
                or v["custody_inventory_digest"] != item.retirement["custody_inventory_digest"]
            ):
                raise AuthorizationCeremonyUnavailable
            digest(v["deletion_evidence_digest"])
            item = replace(item, proof=v)
        if key in entities["operations"]:
            operation = entities["operations"][key]
            if (
                operation.state.kind != "disconnect"
                or operation.record.payload["request_commitment_digest"] != item.digest
            ):
                raise AuthorizationCeremonyUnavailable
        items[key], introductions[key], latest[key] = item, request, proof or retirement or request
    return (items, introductions), latest, retirements


def _lifecycle(head, event, events, validations):
    from branespace.data_layer.common.authorization_journal.ceremony.commands.ceremonies import (
        AuthorizationCeremonyJournal,
    )
    from branespace.data_layer.common.authorization_journal.ceremony.commands.refresh import (
        refresh_no_effect_target,
    )
    from branespace.data_layer.common.authorization_journal.ceremony.projection.ceremony_records import (
        _LIFECYCLE_FIELDS,
    )

    if event is None:
        if (
            head["lifecycle_state"] != "absent"
            or head["lifecycle_revision"] != 0
            or head["lifecycle_operation_id"] is not None
            or head["lifecycle_binding_event_id"] is not None
        ):
            raise AuthorizationCeremonyUnavailable
        return ExternalAuthorizationState()
    if event.event_type != _LIFECYCLE:
        raise AuthorizationCeremonyUnavailable
    value = record(bounded_value(event.payload, maximum_bytes=4096), _LIFECYCLE_FIELDS)
    if head["lifecycle_operation_id"] != value["operation_id"]:
        raise AuthorizationCeremonyUnavailable
    operation = _at(
        events, value["operation_id"], OPERATION_EVENTS, event.sequence, replay_operation_event
    )
    previous = next((e for e in events.values() if e.sequence + 1 == event.sequence), None)
    beginning = value["to_state"] in ("authorizing", "refreshing")
    if previous is None or previous.payload["operation_id"] != value["operation_id"]:
        raise AuthorizationCeremonyUnavailable
    if beginning:
        if previous.event_type != OPERATION_STAGED_EVENT or previous.payload["to_stage"] != (
            "refreshing" if value["to_state"] == "refreshing" else "discovering"
        ):
            raise AuthorizationCeremonyUnavailable
        revision = operation.record.payload["expected_authorization_revision"]
    else:
        if (
            previous.event_type != OPERATION_SETTLED_EVENT
            or previous.payload["diagnostic_code"] != value["diagnostic_code"]
        ):
            raise AuthorizationCeremonyUnavailable
        revision = operation.record.payload["expected_authorization_revision"] + int(
            operation.state.kind != "disconnect"
        )
    if value["expected_revision"] != revision:
        raise AuthorizationCeremonyUnavailable
    binding = None
    binding_event_id = head["lifecycle_binding_event_id"]
    if binding_event_id is not None:
        binding_event = events[binding_event_id]
        published = _publication_event(binding_event, BINDING_PUBLISHED)
        binding = published["binding_record"]
        if (
            binding_event.sequence >= event.sequence
            or published["binding_digest"] != value_digest(BINDING_SCHEMA_ID, binding)
            or binding["generation"] != published["generation"]
            or binding["authorization_id"] != value["authorization_id"]
        ):
            raise AuthorizationCeremonyUnavailable
    predecessor = ExternalAuthorizationState(value["from_state"], value["expected_revision"])
    no_effect_target = None
    if operation.state.kind == "refresh" and operation.state.outcome == "no_effect":
        effect = next(
            e
            for e in events.values()
            if e.event_type == EFFECT_RESERVED_EVENT
            and e.payload["operation_id"] == value["operation_id"]
        )
        pointer_digest = effect.payload["invocation_record"]["credential_pointer_digest"]
        pointer_event = next(
            e
            for e in events.values()
            if e.event_type == POINTER_PUBLISHED and e.payload["pointer_digest"] == pointer_digest
        )
        pointer = _canonical_pointer(pointer_event)
        no_effect_target = refresh_no_effect_target(
            pointer, tuple(validations.values()), previous.created_at
        )
    result = AuthorizationCeremonyJournal._replay_lifecycle(
        predecessor, operation, value, binding=binding, no_effect_target=no_effect_target
    )
    if (head["lifecycle_state"], head["lifecycle_revision"]) != (result.state, result.revision):
        raise AuthorizationCeremonyUnavailable
    return result


def _require_tail_projection(rows, head, event):
    """The canonical current tail cannot disappear behind an omitted entity row."""
    kind, value = event.event_type, event.payload
    if kind in OPERATION_EVENTS:
        table, key, field = schema.OPERATION, value["operation_id"], "latest_event_id"
    elif kind == APPROVAL_TRANSITIONED_EVENT:
        table, key, field = schema.APPROVAL, value["approval_id"], "latest_event_id"
    elif kind in EFFECT_EVENT_FIELDS:
        table, key, field = schema.EFFECT, value["effect_id"], "latest_event_id"
    elif kind in (CUSTODY_RESERVED, CUSTODY_OBSERVED):
        table, key, field = schema.CUSTODY, value["subject_id"], "latest_event_id"
    elif kind == CANDIDATE_VALIDATED:
        table, key, field = schema.VALIDATION, value["validation_fact_digest"], "source_event_id"
    elif kind == QUARANTINE_RECORDED:
        table, key, field = schema.QUARANTINE, value["operation_id"], "source_event_id"
    elif kind in (REQUESTED, RETIRED, PROVEN):
        table, key = schema.DISCONNECT, value["operation_id"]
        field = {
            REQUESTED: "request_event_id",
            RETIRED: "retirement_event_id",
            PROVEN: "proof_event_id",
        }[kind]
    elif kind in (_LIFECYCLE, BINDING_PUBLISHED, POINTER_PUBLISHED):
        field = {
            _LIFECYCLE: "lifecycle_event_id",
            BINDING_PUBLISHED: "binding_event_id",
            POINTER_PUBLISHED: "pointer_event_id",
        }[kind]
        if head[field] != event.id:
            raise AuthorizationCeremonyUnavailable
        return
    else:
        raise AuthorizationCeremonyUnavailable
    if rows[table].get(key, {}).get(field) != event.id:
        raise AuthorizationCeremonyUnavailable
