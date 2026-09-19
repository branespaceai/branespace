"""Materialization half of the package-excluded Memory Gate A graph proof."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.branes import (
    BRANE_CREATED_EVENT_TYPE,
    BRANE_EVENT_SOURCE,
    RELATION_CREATED_EVENT_TYPE,
    RELATION_EVENT_SOURCE,
    RelationParticipant,
    RelationTargetType,
    relation_participants_payload,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
)
from branespace.kernel.services.branes.service import BraneRegistryService
from tests.system.memory.acceptance.memory_gate_a_graph_proof import (
    _MAPPING_PROXY_TYPE,
    MemoryGateAAnchor,
    MemoryGateAGraphOutcomeUnknown,
    MemoryGateAGraphProofError,
    MemoryGateAGraphRequest,
    MemoryGateAProposalProfile,
    ValidatedMemoryFactProposal,
    _anchor,
    _call,
    _canonical_json_bytes,
    _copy_json,
    _exact_dict,
    _identifier,
    _literal,
    _primary_local_refs,
    _primary_local_refs_from_shape,
    _proposal_from_shape,
    _proposal_shape,
    _proposal_shape_refs,
    _sha256,
    memory_gate_a_proposal_profile_digest,
    validate_memory_fact_result,
)

MEMORY_GATE_A_MATERIALIZATION_EVENT_TYPE = "tests.memory_gate_a.materialized"
MEMORY_GATE_A_EVENT_SOURCE = "tests.memory_gate_a"


@dataclass(frozen=True, slots=True)
class MemoryGateAMaterializationSelection:
    semantic_plugin_id: str
    semantic_artifact_digest: str
    handler_selector: str
    proposal_profile_digest: str
    provider_binding_digest: str
    initiator_id: str
    origin: str
    contract_intersection_digest: str

    def __post_init__(self) -> None:
        for name in ("semantic_plugin_id", "handler_selector", "initiator_id", "origin"):
            _identifier(name, getattr(self, name))
        for name in (
            "semantic_artifact_digest",
            "proposal_profile_digest",
            "provider_binding_digest",
            "contract_intersection_digest",
        ):
            _sha256(name, getattr(self, name))


@dataclass(frozen=True, slots=True)
class MemoryGateAMaterializationEvidence:
    operation_correlation: str
    request_digest: str
    proposal_digest: str
    semantic_plugin_id: str
    semantic_artifact_digest: str
    handler_selector: str
    proposal_profile_digest: str
    provider_binding_digest: str
    initiator_id: str
    origin: str
    contract_intersection_digest: str
    item_id: str
    content_object_id: str
    content_object_digest: str
    content_object_bytes: int
    materialization_event_id: str
    relation_ids: Mapping[str, str]
    literal_text: str
    scope_anchor: MemoryGateAAnchor
    source_anchors: tuple[MemoryGateAAnchor, ...]

    def __post_init__(self) -> None:
        _identifier("operation_correlation", self.operation_correlation)
        for name in (
            "request_digest",
            "proposal_digest",
            "semantic_artifact_digest",
            "proposal_profile_digest",
            "provider_binding_digest",
            "contract_intersection_digest",
            "content_object_digest",
        ):
            _sha256(name, getattr(self, name))
        for name in (
            "semantic_plugin_id",
            "handler_selector",
            "initiator_id",
            "origin",
            "item_id",
            "content_object_id",
            "materialization_event_id",
        ):
            _identifier(name, getattr(self, name))
        if type(self.content_object_bytes) is not int or self.content_object_bytes < 1:
            raise ValueError("content_object_bytes is invalid.")
        if type(self.relation_ids) is not _MAPPING_PROXY_TYPE or not self.relation_ids:
            raise TypeError("relation_ids must be a frozen non-empty mapping.")
        for local_ref, relation_id in self.relation_ids.items():
            _identifier("relation_local_ref", local_ref)
            _identifier("relation_id", relation_id)
        _literal(self.literal_text)

    def to_phase_two_commit_evidence(self) -> dict[str, Any]:
        return {
            "content_object_bytes": self.content_object_bytes,
            "content_object_digest": self.content_object_digest,
            "content_object_id": self.content_object_id,
            "item_id": self.item_id,
            "literal_envelope": {"schema_version": 1, "text": self.literal_text},
            "materialization_event_id": self.materialization_event_id,
            "proposal_digest": self.proposal_digest,
            "relation_ids": dict(self.relation_ids),
            "request_digest": self.request_digest,
            "scope_anchor": self.scope_anchor.to_payload(),
            "source_anchors": [anchor.to_payload() for anchor in self.source_anchors],
        }


@dataclass(frozen=True, slots=True)
class MemoryGateAGraphReconciliation:
    state: Literal["absent", "committed", "blocked"]
    evidence: MemoryGateAMaterializationEvidence | None
    reason: str | None


def commit_memory_fact_proposal(
    *,
    app_home: Path,
    request: MemoryGateAGraphRequest,
    selection: MemoryGateAMaterializationSelection,
    profile: MemoryGateAProposalProfile,
    proposal: ValidatedMemoryFactProposal,
    fault: Callable[[str], None] | None = None,
    revalidate: Callable[[str], None] | None = None,
) -> MemoryGateAMaterializationEvidence:
    """Put the object, then atomically commit one generic graph and mapping event."""

    _require_commit_inputs(request=request, selection=selection, profile=profile, proposal=proposal)
    if memory_gate_a_proposal_profile_digest(profile) != selection.proposal_profile_digest:
        raise MemoryGateAGraphProofError("proposal profile selection changed.")
    proposal_payload = proposal.to_payload()
    _call(revalidate, "before_object_put")
    objects = LocalObjectStore(root=app_home / "objects")
    stored_objects = {
        intent["local_ref"]: objects.put(_canonical_json_bytes(intent["literal_envelope"]))
        for intent in proposal_payload["object_intents"]
    }
    _call(fault, "after_object_put")
    _call(revalidate, "after_object_put")

    core_path = database_path(app_home)
    if not core_path.is_file():
        raise MemoryGateAGraphProofError("core database is unavailable.")
    try:
        with closing(connect_database(core_path)) as connection:
            events = SQLiteEventStore(connection)
            branes = SQLiteBraneStore(connection)
            relations = SQLiteRelationStore(connection)
            transactions = SQLiteUnitOfWork(connection)
            service = BraneRegistryService(
                branes=branes,
                relations=relations,
                events=events,
                transactions=transactions,
            )
            with transactions.transaction() as scope:
                if _materialization_events_for_operation(
                    events,
                    request.operation_correlation,
                ):
                    raise MemoryGateAGraphProofError("operation already has canonical evidence.")
                _require_anchor_targets(
                    request=request,
                    branes=branes,
                    events=events,
                    objects=objects,
                )
                brane_map: dict[str, str] = {}
                for intent in proposal_payload["brane_intents"]:
                    brane = service.create_brane_in_current_transaction(
                        scope=scope,
                        brane_type=intent["brane_type"],
                        actor_id=None,
                    )
                    brane_map[intent["local_ref"]] = brane.id
                object_map = {
                    local_ref: str(stored.object_id) for local_ref, stored in stored_objects.items()
                }
                relation_map: dict[str, str] = {}
                relation_specs = _relation_specs_from_proposal(
                    proposal=proposal_payload,
                    brane_map=brane_map,
                    object_map=object_map,
                )
                for local_ref, relation_type, participants in relation_specs:
                    relation = service.create_relation_in_current_transaction(
                        scope=scope,
                        relation_type=relation_type,
                        participants=participants,
                        actor_id=None,
                    )
                    relation_map[local_ref] = relation.id
                _call(fault, "after_graph_body")
                _call(revalidate, "before_graph_commit")
                primary_object_ref, _ = _primary_local_refs(
                    proposal=proposal_payload,
                    profile=profile,
                )
                primary_stored = stored_objects[primary_object_ref]
                materialization = events.append(
                    event_type=MEMORY_GATE_A_MATERIALIZATION_EVENT_TYPE,
                    actor_id=None,
                    source=MEMORY_GATE_A_EVENT_SOURCE,
                    payload=_materialization_payload(
                        request=request,
                        selection=selection,
                        proposal=proposal,
                        proposal_shape=_proposal_shape(proposal_payload),
                        brane_map=brane_map,
                        object_map=object_map,
                        stored_object_id=str(primary_stored.object_id),
                        stored_object_bytes=primary_stored.size_bytes,
                        relation_map=relation_map,
                    ),
                )
            try:
                _call(fault, "after_graph_commit")
            except BaseException as exc:
                raise MemoryGateAGraphOutcomeUnknown("canonical graph outcome is unknown.") from exc
    except (TransactionCommitOutcomeUnknownError, TransactionRollbackOutcomeUnknownError) as exc:
        raise MemoryGateAGraphOutcomeUnknown("canonical graph outcome is unknown.") from exc
    except MemoryGateAGraphProofError:
        raise
    except BaseException:
        raise

    reconciliation = reconcile_memory_graph(
        app_home=app_home,
        operation_correlation=request.operation_correlation,
        selection=selection,
        profile=profile,
        fault=fault,
    )
    if reconciliation.state != "committed" or reconciliation.evidence is None:
        raise MemoryGateAGraphOutcomeUnknown("canonical graph readback is not exact.")
    if reconciliation.evidence.materialization_event_id != materialization.id:
        raise MemoryGateAGraphOutcomeUnknown("canonical graph readback is not exact.")
    return reconciliation.evidence


def reconcile_memory_graph(
    *,
    app_home: Path,
    operation_correlation: str,
    selection: MemoryGateAMaterializationSelection,
    profile: MemoryGateAProposalProfile,
    fault: Callable[[str], None] | None = None,
) -> MemoryGateAGraphReconciliation:
    _identifier("operation_correlation", operation_correlation)
    if type(selection) is not MemoryGateAMaterializationSelection:
        raise TypeError("selection must be exact.")
    if type(profile) is not MemoryGateAProposalProfile:
        raise TypeError("profile must be exact.")
    core_path = database_path(app_home)
    if not core_path.is_file():
        return MemoryGateAGraphReconciliation("blocked", None, "core database unavailable")
    try:
        _call(fault, "before_graph_readback")
        with closing(connect_readonly_database(core_path)) as connection:
            events = SQLiteEventStore(connection)
            matches = _materialization_events_for_operation(events, operation_correlation)
            if not matches:
                return MemoryGateAGraphReconciliation("absent", None, None)
            if len(matches) != 1:
                return MemoryGateAGraphReconciliation("blocked", None, "duplicate evidence")
            evidence = _read_exact_materialization(
                app_home=app_home,
                event=matches[0],
                selection=selection,
                profile=profile,
                events=events,
                branes=SQLiteBraneStore(connection),
                relations=SQLiteRelationStore(connection),
            )
        _call(fault, "after_graph_readback")
        return MemoryGateAGraphReconciliation("committed", evidence, None)
    except BaseException:
        return MemoryGateAGraphReconciliation("blocked", None, "canonical evidence invalid")


def _read_exact_materialization(
    *,
    app_home: Path,
    event: Any,
    selection: MemoryGateAMaterializationSelection,
    profile: MemoryGateAProposalProfile,
    events: SQLiteEventStore,
    branes: SQLiteBraneStore,
    relations: SQLiteRelationStore,
) -> MemoryGateAMaterializationEvidence:
    payload = _exact_dict(
        _copy_json(event.payload),
        frozenset(
            {
                "content_object_bytes",
                "content_object_digest",
                "content_object_id",
                "contract_intersection_digest",
                "handler_selector",
                "initiator_id",
                "local_to_durable",
                "operation_correlation",
                "origin",
                "proposal_digest",
                "proposal_profile_digest",
                "proposal_shape",
                "provider_binding_digest",
                "request_digest",
                "schema_version",
                "scope_anchor",
                "semantic_artifact_digest",
                "semantic_plugin_id",
                "source_anchors",
            }
        ),
    )
    if event.source != MEMORY_GATE_A_EVENT_SOURCE or event.actor_id is not None:
        raise MemoryGateAGraphProofError("materialization event is invalid.")
    if event.event_type != MEMORY_GATE_A_MATERIALIZATION_EVENT_TYPE:
        raise MemoryGateAGraphProofError("materialization event is invalid.")
    if type(payload["schema_version"]) is not int or payload["schema_version"] != 1:
        raise MemoryGateAGraphProofError("materialization evidence is invalid.")
    if (
        payload["semantic_plugin_id"] != selection.semantic_plugin_id
        or payload["semantic_artifact_digest"] != selection.semantic_artifact_digest
        or payload["handler_selector"] != selection.handler_selector
        or payload["proposal_profile_digest"] != selection.proposal_profile_digest
        or payload["provider_binding_digest"] != selection.provider_binding_digest
        or payload["initiator_id"] != selection.initiator_id
        or payload["origin"] != selection.origin
        or payload["contract_intersection_digest"] != selection.contract_intersection_digest
        or memory_gate_a_proposal_profile_digest(profile) != selection.proposal_profile_digest
    ):
        raise MemoryGateAGraphProofError("materialization selection changed.")

    proposal_shape = _exact_dict(
        payload["proposal_shape"],
        frozenset({"brane_intents", "object_intents", "relation_intents"}),
    )
    primary_object_ref, primary_brane_ref = _primary_local_refs_from_shape(
        shape=proposal_shape,
        profile=profile,
    )
    brane_refs, object_refs, relation_refs = _proposal_shape_refs(proposal_shape)
    mapping = _exact_dict(
        payload["local_to_durable"],
        frozenset({"branes", "objects", "relations"}),
    )
    brane_map = _exact_dict(mapping["branes"], frozenset(brane_refs))
    object_map = _exact_dict(mapping["objects"], frozenset(object_refs))
    relation_map = _exact_dict(mapping["relations"], frozenset(relation_refs))
    for durable_id in (*brane_map.values(), *object_map.values(), *relation_map.values()):
        _identifier("durable_id", durable_id)
    if len(set(brane_map.values())) != len(brane_map) or len(set(relation_map.values())) != len(
        relation_map
    ):
        raise MemoryGateAGraphProofError("durable mapping is invalid.")

    content_object_id = object_map[primary_object_ref]
    if payload["content_object_id"] != content_object_id:
        raise MemoryGateAGraphProofError("object mapping is invalid.")
    objects = LocalObjectStore(root=app_home / "objects")
    envelopes: dict[str, dict[str, Any]] = {}
    object_contents: dict[str, bytes] = {}
    for local_ref, object_id_value in object_map.items():
        object_id = ObjectId(object_id_value)
        content = objects.get(object_id)
        envelope = json.loads(content.decode("utf-8"))
        if _canonical_json_bytes(envelope) != content:
            raise MemoryGateAGraphProofError("object content is not canonical.")
        exact_envelope = _exact_dict(envelope, frozenset({"schema_version", "text"}))
        if (
            type(exact_envelope["schema_version"]) is not int
            or exact_envelope["schema_version"] != 1
        ):
            raise MemoryGateAGraphProofError("object content is invalid.")
        _literal(exact_envelope["text"])
        envelopes[local_ref] = exact_envelope
        object_contents[local_ref] = content
    primary_content = object_contents[primary_object_ref]
    literal_envelope = envelopes[primary_object_ref]
    if any(envelope != literal_envelope for envelope in envelopes.values()):
        raise MemoryGateAGraphProofError("object mapping is invalid.")
    if (
        payload["content_object_digest"] != "sha256:" + content_object_id
        or payload["content_object_bytes"] != len(primary_content)
        or type(payload["content_object_bytes"]) is not int
    ):
        raise MemoryGateAGraphProofError("object evidence is invalid.")

    scope_anchor = _anchor(payload["scope_anchor"], scope=True)
    raw_sources = payload["source_anchors"]
    if type(raw_sources) is not list:
        raise MemoryGateAGraphProofError("source anchors are invalid.")
    source_anchors = tuple(_anchor(value, scope=False) for value in raw_sources)
    request = MemoryGateAGraphRequest(
        operation_correlation=payload["operation_correlation"],
        literal_text=literal_envelope["text"],
        scope_anchor=scope_anchor,
        source_anchors=source_anchors,
    )
    _require_anchor_targets(
        request=request,
        branes=branes,
        events=events,
        objects=objects,
    )
    if request.digest != payload["request_digest"]:
        raise MemoryGateAGraphProofError("request evidence is invalid.")
    proposal_payload = _proposal_from_shape(proposal_shape, literal_envelope=literal_envelope)
    validated = validate_memory_fact_result(proposal_payload, request=request, profile=profile)
    if (
        type(validated) is not ValidatedMemoryFactProposal
        or validated.digest != payload["proposal_digest"]
        or _proposal_shape(validated.to_payload()) != proposal_shape
    ):
        raise MemoryGateAGraphProofError("proposal evidence is invalid.")

    for intent in proposal_payload["brane_intents"]:
        brane_id = brane_map[intent["local_ref"]]
        brane = branes.get_brane(brane_id)
        if brane is None or brane.brane_type != intent["brane_type"]:
            raise MemoryGateAGraphProofError("brane is invalid.")
        brane_event = events.get_event(brane.source_event_id)
        if (
            brane_event is None
            or brane_event.event_type != BRANE_CREATED_EVENT_TYPE
            or brane_event.source != BRANE_EVENT_SOURCE
            or brane_event.actor_id is not None
            or dict(brane_event.payload)
            != {"brane_id": brane_id, "brane_type": intent["brane_type"]}
            or brane_event.sequence >= event.sequence
        ):
            raise MemoryGateAGraphProofError("brane event is invalid.")

    expected_relations = _relation_specs_from_proposal(
        proposal=proposal_payload,
        brane_map=brane_map,
        object_map=object_map,
    )
    for local_ref, relation_type, participants in expected_relations:
        relation_id = relation_map[local_ref]
        relation = relations.get_relation(relation_id)
        if (
            relation is None
            or relation.relation_type != relation_type
            or relation.participants != participants
            or relation.weight != 1.0
            or relation.schema_version != 1
        ):
            raise MemoryGateAGraphProofError("relation is invalid.")
        relation_event = events.get_event(relation.source_event_id)
        if (
            relation_event is None
            or relation_event.event_type != RELATION_CREATED_EVENT_TYPE
            or relation_event.source != RELATION_EVENT_SOURCE
            or relation_event.actor_id is not None
            or dict(relation_event.payload)
            != {
                "relation_id": relation_id,
                "relation_type": relation_type,
                "weight": 1.0,
                "schema_version": 1,
                "participants": relation_participants_payload(participants),
            }
            or relation_event.sequence >= event.sequence
        ):
            raise MemoryGateAGraphProofError("relation event is invalid.")

    return MemoryGateAMaterializationEvidence(
        operation_correlation=request.operation_correlation,
        request_digest=request.digest,
        proposal_digest=payload["proposal_digest"],
        semantic_plugin_id=selection.semantic_plugin_id,
        semantic_artifact_digest=selection.semantic_artifact_digest,
        handler_selector=selection.handler_selector,
        proposal_profile_digest=selection.proposal_profile_digest,
        provider_binding_digest=selection.provider_binding_digest,
        initiator_id=selection.initiator_id,
        origin=selection.origin,
        contract_intersection_digest=selection.contract_intersection_digest,
        item_id=brane_map[primary_brane_ref],
        content_object_id=content_object_id,
        content_object_digest=payload["content_object_digest"],
        content_object_bytes=payload["content_object_bytes"],
        materialization_event_id=event.id,
        relation_ids=MappingProxyType(dict(relation_map)),
        literal_text=request.literal_text,
        scope_anchor=scope_anchor,
        source_anchors=source_anchors,
    )


def _materialization_payload(
    *,
    request: MemoryGateAGraphRequest,
    selection: MemoryGateAMaterializationSelection,
    proposal: ValidatedMemoryFactProposal,
    proposal_shape: dict[str, Any],
    brane_map: dict[str, str],
    object_map: dict[str, str],
    stored_object_id: str,
    stored_object_bytes: int,
    relation_map: dict[str, str],
) -> dict[str, Any]:
    return {
        "content_object_bytes": stored_object_bytes,
        "content_object_digest": "sha256:" + stored_object_id,
        "content_object_id": stored_object_id,
        "contract_intersection_digest": selection.contract_intersection_digest,
        "handler_selector": selection.handler_selector,
        "initiator_id": selection.initiator_id,
        "local_to_durable": {
            "branes": dict(brane_map),
            "objects": dict(object_map),
            "relations": dict(relation_map),
        },
        "operation_correlation": request.operation_correlation,
        "origin": selection.origin,
        "proposal_digest": proposal.digest,
        "proposal_profile_digest": selection.proposal_profile_digest,
        "proposal_shape": proposal_shape,
        "provider_binding_digest": selection.provider_binding_digest,
        "request_digest": request.digest,
        "schema_version": 1,
        "scope_anchor": request.scope_anchor.to_payload(),
        "semantic_artifact_digest": selection.semantic_artifact_digest,
        "semantic_plugin_id": selection.semantic_plugin_id,
        "source_anchors": [anchor.to_payload() for anchor in request.source_anchors],
    }


def _materialization_events_for_operation(
    events: SQLiteEventStore,
    operation_correlation: str,
) -> tuple[Any, ...]:
    materialization_markers = frozenset(
        {
            "content_object_id",
            "local_to_durable",
            "proposal_digest",
            "proposal_shape",
            "request_digest",
        }
    )
    return tuple(
        event
        for event in events.list_events()
        if event.payload.get("operation_correlation") == operation_correlation
        and (
            event.event_type == MEMORY_GATE_A_MATERIALIZATION_EVENT_TYPE
            or (
                event.source == MEMORY_GATE_A_EVENT_SOURCE
                and bool(materialization_markers.intersection(event.payload))
            )
        )
    )


def _relation_specs_from_proposal(
    *,
    proposal: dict[str, Any],
    brane_map: Mapping[str, str],
    object_map: Mapping[str, str],
) -> tuple[tuple[str, str, tuple[RelationParticipant, ...]], ...]:
    specs: list[tuple[str, str, tuple[RelationParticipant, ...]]] = []
    for intent in proposal["relation_intents"]:
        participants: list[RelationParticipant] = []
        for position, participant in enumerate(intent["participants"], start=1):
            target = participant["target"]
            if target["kind"] == "local":
                local_ref = target["ref"]
                if local_ref in brane_map:
                    target_type = RelationTargetType.BRANE
                    target_id = brane_map[local_ref]
                else:
                    target_type = RelationTargetType.OBJECT
                    target_id = object_map[local_ref]
            else:
                anchor = target["anchor"]
                target_type = RelationTargetType(anchor["target_type"])
                target_id = anchor["target_id"]
            participants.append(
                RelationParticipant(
                    role=participant["role"],
                    target_type=target_type,
                    target_id=target_id,
                    position=position,
                )
            )
        specs.append(
            (
                intent["local_ref"],
                intent["relation_type"],
                tuple(participants),
            )
        )
    return tuple(specs)


def _require_anchor_targets(
    *,
    request: MemoryGateAGraphRequest,
    branes: SQLiteBraneStore,
    events: SQLiteEventStore,
    objects: LocalObjectStore,
) -> None:
    for anchor in (request.scope_anchor, *request.source_anchors):
        exists = False
        if anchor.target_type == "brane":
            exists = branes.get_brane(anchor.target_id) is not None
        elif anchor.target_type == "event":
            exists = events.get_event(anchor.target_id) is not None
        else:
            try:
                objects.get(ObjectId(anchor.target_id))
                exists = True
            except OSError, RuntimeError, ValueError:
                exists = False
        if not exists:
            raise MemoryGateAGraphProofError("memory anchor target does not exist.")


def _require_commit_inputs(
    *,
    request: Any,
    selection: Any,
    profile: Any,
    proposal: Any,
) -> None:
    if (
        type(request) is not MemoryGateAGraphRequest
        or type(selection) is not MemoryGateAMaterializationSelection
        or type(profile) is not MemoryGateAProposalProfile
        or type(proposal) is not ValidatedMemoryFactProposal
    ):
        raise TypeError("graph commit inputs must be exact proof values.")
    validated = validate_memory_fact_result(proposal.to_payload(), request=request, profile=profile)
    if type(validated) is not ValidatedMemoryFactProposal or validated.digest != proposal.digest:
        raise MemoryGateAGraphProofError("proposal changed after validation.")
