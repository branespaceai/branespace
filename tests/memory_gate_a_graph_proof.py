from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.branes import (
    BRANE_CREATED_EVENT_TYPE,
    BRANE_EVENT_SOURCE,
    RELATION_CREATED_EVENT_TYPE,
    RELATION_EVENT_SOURCE,
    RelationParticipant,
    RelationTargetType,
    relation_participants_payload,
)
from branespace.kernel.domain.json_values import FrozenJsonArray
from branespace.kernel.domain.objects import ObjectId
from branespace.kernel.ports.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
)
from branespace.kernel.services.branes.service import BraneRegistryService

MEMORY_GATE_A_MATERIALIZATION_EVENT_TYPE = "tests.memory_gate_a.materialized"
MEMORY_GATE_A_EVENT_SOURCE = "tests.memory_gate_a"

_PROTOCOL_VERSION = 1
_MAX_LITERAL_BYTES = 8 * 1024
_MAX_IDENTIFIER_BYTES = 256
_MAX_SOURCE_ANCHORS = 8
_MAPPING_PROXY_TYPE = type(MappingProxyType({}))


class MemoryGateAGraphProofError(RuntimeError):
    """Known closed failure in the package-excluded graph proof."""


class MemoryGateAGraphOutcomeUnknown(RuntimeError):
    """The canonical graph outcome must be reconciled before any redispatch."""


@dataclass(frozen=True, slots=True)
class MemoryGateAAnchor:
    target_type: Literal["brane", "event", "object"]
    target_id: str

    def __post_init__(self) -> None:
        if self.target_type not in {"brane", "event", "object"}:
            raise ValueError("anchor target_type is invalid.")
        _identifier("target_id", self.target_id)

    def to_payload(self) -> dict[str, str]:
        return {"target_id": self.target_id, "target_type": self.target_type}


@dataclass(frozen=True, slots=True)
class MemoryGateAGraphRequest:
    operation_correlation: str
    literal_text: str
    scope_anchor: MemoryGateAAnchor
    source_anchors: tuple[MemoryGateAAnchor, ...]

    def __post_init__(self) -> None:
        _identifier("operation_correlation", self.operation_correlation)
        _literal(self.literal_text)
        if type(self.scope_anchor) is not MemoryGateAAnchor:
            raise TypeError("scope_anchor must be an exact anchor.")
        if self.scope_anchor.target_type != "brane":
            raise ValueError("scope_anchor must target a brane.")
        if type(self.source_anchors) is not tuple or len(self.source_anchors) > _MAX_SOURCE_ANCHORS:
            raise ValueError("source_anchors must be a bounded tuple.")
        if not all(type(anchor) is MemoryGateAAnchor for anchor in self.source_anchors):
            raise TypeError("source_anchors must contain exact anchors.")
        identities = tuple((anchor.target_type, anchor.target_id) for anchor in self.source_anchors)
        if len(identities) != len(set(identities)):
            raise ValueError("source_anchors must be unique.")

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryGateAGraphRequest:
        value = _exact_dict(
            payload,
            frozenset(
                {
                    "literal_envelope",
                    "literal_utf8_bytes",
                    "operation_correlation",
                    "phase",
                    "protocol_version",
                    "scope_anchor",
                    "source_anchors",
                }
            ),
        )
        if type(value["protocol_version"]) is not int or value["protocol_version"] != 1:
            raise MemoryGateAGraphProofError("memory request is invalid.")
        if type(value["phase"]) is not str or value["phase"] != "create":
            raise MemoryGateAGraphProofError("memory request is invalid.")
        envelope = _exact_dict(value["literal_envelope"], frozenset({"schema_version", "text"}))
        if type(envelope["schema_version"]) is not int or envelope["schema_version"] != 1:
            raise MemoryGateAGraphProofError("memory request is invalid.")
        text = _literal(envelope["text"])
        byte_count = value["literal_utf8_bytes"]
        if type(byte_count) is not int or byte_count != len(text.encode("utf-8")):
            raise MemoryGateAGraphProofError("memory request is invalid.")
        raw_sources = value["source_anchors"]
        if type(raw_sources) is not list:
            raise MemoryGateAGraphProofError("memory request is invalid.")
        return cls(
            operation_correlation=_identifier(
                "operation_correlation", value["operation_correlation"]
            ),
            literal_text=text,
            scope_anchor=_anchor(value["scope_anchor"], scope=True),
            source_anchors=tuple(_anchor(anchor, scope=False) for anchor in raw_sources),
        )

    def to_payload(self) -> dict[str, Any]:
        return {
            "literal_envelope": {"schema_version": 1, "text": self.literal_text},
            "literal_utf8_bytes": len(self.literal_text.encode("utf-8")),
            "operation_correlation": self.operation_correlation,
            "phase": "create",
            "protocol_version": _PROTOCOL_VERSION,
            "scope_anchor": self.scope_anchor.to_payload(),
            "source_anchors": [anchor.to_payload() for anchor in self.source_anchors],
        }

    @property
    def digest(self) -> str:
        return _json_digest(self.to_payload())


@dataclass(frozen=True, slots=True)
class MemoryGateAProposalProfile:
    allowed_object_roles: frozenset[str]
    allowed_brane_types: frozenset[str]
    allowed_relation_types: frozenset[str]
    allowed_participant_roles: frozenset[str]
    primary_object_role: str
    primary_brane_type: str
    max_objects: int = 4
    max_branes: int = 4
    max_relations: int = 16
    max_participants_per_relation: int = 8

    def __post_init__(self) -> None:
        for field_name in (
            "allowed_object_roles",
            "allowed_brane_types",
            "allowed_relation_types",
            "allowed_participant_roles",
        ):
            values = getattr(self, field_name)
            if type(values) is not frozenset or not values:
                raise ValueError(f"{field_name} must be a non-empty frozenset.")
            for value in values:
                _identifier(field_name, value)
        _identifier("primary_object_role", self.primary_object_role)
        _identifier("primary_brane_type", self.primary_brane_type)
        if self.primary_object_role not in self.allowed_object_roles:
            raise ValueError("primary_object_role must be allowed.")
        if self.primary_brane_type not in self.allowed_brane_types:
            raise ValueError("primary_brane_type must be allowed.")
        for field_name in (
            "max_objects",
            "max_branes",
            "max_relations",
            "max_participants_per_relation",
        ):
            value = getattr(self, field_name)
            if type(value) is not int or not 1 <= value <= 32:
                raise ValueError(f"{field_name} is invalid.")


def default_memory_gate_a_proposal_profile() -> MemoryGateAProposalProfile:
    return MemoryGateAProposalProfile(
        allowed_object_roles=frozenset({"tests.memory_gate_a.literal_content"}),
        allowed_brane_types=frozenset({"tests.memory_gate_a.item"}),
        allowed_relation_types=frozenset(
            {
                "tests.memory_gate_a.item_content",
                "tests.memory_gate_a.item_scope",
                "tests.memory_gate_a.item_source",
            }
        ),
        allowed_participant_roles=frozenset({"item", "content", "scope", "source"}),
        primary_object_role="tests.memory_gate_a.literal_content",
        primary_brane_type="tests.memory_gate_a.item",
    )


def memory_gate_a_proposal_profile_digest(profile: MemoryGateAProposalProfile) -> str:
    """Bind durable evidence to the exact test-sealed generic proposal grammar."""

    if type(profile) is not MemoryGateAProposalProfile:
        raise TypeError("profile must be exact.")
    return _json_digest(
        {
            "allowed_brane_types": sorted(profile.allowed_brane_types),
            "allowed_object_roles": sorted(profile.allowed_object_roles),
            "allowed_participant_roles": sorted(profile.allowed_participant_roles),
            "allowed_relation_types": sorted(profile.allowed_relation_types),
            "max_branes": profile.max_branes,
            "max_objects": profile.max_objects,
            "max_participants_per_relation": profile.max_participants_per_relation,
            "max_relations": profile.max_relations,
            "primary_brane_type": profile.primary_brane_type,
            "primary_object_role": profile.primary_object_role,
        }
    )


@dataclass(frozen=True, slots=True)
class MemoryGateADeclined:
    reason_code: str

    def __post_init__(self) -> None:
        if self.reason_code != "fixture_declined":
            raise ValueError("decline reason is invalid.")


@dataclass(frozen=True, slots=True)
class ValidatedMemoryFactProposal:
    payload: Mapping[str, Any]
    digest: str

    def __post_init__(self) -> None:
        if type(self.payload) is not _MAPPING_PROXY_TYPE:
            raise TypeError("payload must be a frozen exact mapping.")
        _sha256("digest", self.digest)

    def to_payload(self) -> dict[str, Any]:
        return _copy_json(self.payload)


def validate_memory_fact_result(
    result: Any,
    *,
    request: MemoryGateAGraphRequest,
    profile: MemoryGateAProposalProfile,
) -> MemoryGateADeclined | ValidatedMemoryFactProposal:
    if (
        type(request) is not MemoryGateAGraphRequest
        or type(profile) is not MemoryGateAProposalProfile
    ):
        raise TypeError("request and profile must be exact proof values.")
    value = _copy_json(result)
    if type(value) is not dict:
        raise MemoryGateAGraphProofError("memory fact result is invalid.")
    if value.get("outcome") == "declined":
        decline = _exact_dict(value, frozenset({"outcome", "reason_code"}))
        if type(decline["outcome"]) is not str or decline["outcome"] != "declined":
            raise MemoryGateAGraphProofError("memory fact result is invalid.")
        return MemoryGateADeclined(reason_code=decline["reason_code"])

    proposal = _exact_dict(
        value,
        frozenset(
            {"brane_intents", "literal_envelope", "object_intents", "outcome", "relation_intents"}
        ),
    )
    if type(proposal["outcome"]) is not str or proposal["outcome"] != "proposed":
        raise MemoryGateAGraphProofError("memory fact result is invalid.")
    _validate_closed_proposal(proposal=proposal, request=request, profile=profile)
    frozen = _freeze_json(proposal)
    return ValidatedMemoryFactProposal(payload=frozen, digest=_json_digest(proposal))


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


def _validate_closed_proposal(
    *,
    proposal: dict[str, Any],
    request: MemoryGateAGraphRequest,
    profile: MemoryGateAProposalProfile,
) -> None:
    envelope = _exact_dict(proposal["literal_envelope"], frozenset({"schema_version", "text"}))
    expected_envelope = {"schema_version": 1, "text": request.literal_text}
    if envelope != expected_envelope:
        raise MemoryGateAGraphProofError("memory fact result is invalid.")

    objects = proposal["object_intents"]
    branes = proposal["brane_intents"]
    relations = proposal["relation_intents"]
    if (
        type(objects) is not list
        or not 1 <= len(objects) <= profile.max_objects
        or type(branes) is not list
        or not 1 <= len(branes) <= profile.max_branes
        or type(relations) is not list
        or not 1 <= len(relations) <= profile.max_relations
    ):
        raise MemoryGateAGraphProofError("memory fact result is invalid.")

    local_targets: dict[str, Literal["object", "brane"]] = {}
    primary_object_count = 0
    primary_brane_count = 0
    for intent in objects:
        value = _exact_dict(
            intent,
            frozenset({"literal_envelope", "local_ref", "object_role"}),
        )
        local_ref = _identifier("object local_ref", value["local_ref"])
        role = _identifier("object_role", value["object_role"])
        if (
            local_ref in local_targets
            or role not in profile.allowed_object_roles
            or value["literal_envelope"] != expected_envelope
        ):
            raise MemoryGateAGraphProofError("memory fact result is invalid.")
        local_targets[local_ref] = "object"
        primary_object_count += role == profile.primary_object_role
    for intent in branes:
        value = _exact_dict(intent, frozenset({"brane_type", "local_ref"}))
        local_ref = _identifier("brane local_ref", value["local_ref"])
        brane_type = _identifier("brane_type", value["brane_type"])
        if local_ref in local_targets or brane_type not in profile.allowed_brane_types:
            raise MemoryGateAGraphProofError("memory fact result is invalid.")
        local_targets[local_ref] = "brane"
        primary_brane_count += brane_type == profile.primary_brane_type
    if primary_object_count != 1 or primary_brane_count != 1:
        raise MemoryGateAGraphProofError("memory fact result is invalid.")

    admitted_anchors = {
        (request.scope_anchor.target_type, request.scope_anchor.target_id),
        *((anchor.target_type, anchor.target_id) for anchor in request.source_anchors),
    }
    referenced_anchors: set[tuple[str, str]] = set()
    referenced_locals: set[str] = set()
    relation_refs: set[str] = set()
    for intent in relations:
        value = _exact_dict(
            intent,
            frozenset({"local_ref", "participants", "relation_type"}),
        )
        local_ref = _identifier("relation local_ref", value["local_ref"])
        relation_type = _identifier("relation_type", value["relation_type"])
        participants = value["participants"]
        if (
            local_ref in local_targets
            or local_ref in relation_refs
            or relation_type not in profile.allowed_relation_types
            or type(participants) is not list
            or not 2 <= len(participants) <= profile.max_participants_per_relation
        ):
            raise MemoryGateAGraphProofError("memory fact result is invalid.")
        relation_refs.add(local_ref)
        participant_targets: set[tuple[str, str]] = set()
        for participant in participants:
            item = _exact_dict(participant, frozenset({"role", "target"}))
            role = _identifier("participant role", item["role"])
            if role not in profile.allowed_participant_roles:
                raise MemoryGateAGraphProofError("memory fact result is invalid.")
            target = item["target"]
            if type(target) is not dict or target.get("kind") not in {"local", "external"}:
                raise MemoryGateAGraphProofError("memory fact result is invalid.")
            if target["kind"] == "local":
                exact_target = _exact_dict(target, frozenset({"kind", "ref"}))
                target_ref = _identifier("target ref", exact_target["ref"])
                if target_ref not in local_targets:
                    raise MemoryGateAGraphProofError("memory fact result is invalid.")
                target_identity = (local_targets[target_ref], target_ref)
                referenced_locals.add(target_ref)
            else:
                exact_target = _exact_dict(target, frozenset({"anchor", "kind"}))
                anchor = _anchor(exact_target["anchor"], scope=False)
                target_identity = (anchor.target_type, anchor.target_id)
                if target_identity not in admitted_anchors:
                    raise MemoryGateAGraphProofError("memory fact result is invalid.")
                referenced_anchors.add(target_identity)
            if target_identity in participant_targets:
                raise MemoryGateAGraphProofError("memory fact result is invalid.")
            participant_targets.add(target_identity)
    if referenced_locals != set(local_targets) or referenced_anchors != admitted_anchors:
        raise MemoryGateAGraphProofError("memory fact result is invalid.")


def _proposal_shape(proposal: dict[str, Any]) -> dict[str, Any]:
    return {
        "brane_intents": _copy_json(proposal["brane_intents"]),
        "object_intents": [
            {"local_ref": intent["local_ref"], "object_role": intent["object_role"]}
            for intent in proposal["object_intents"]
        ],
        "relation_intents": _copy_json(proposal["relation_intents"]),
    }


def _proposal_from_shape(
    shape: dict[str, Any],
    *,
    literal_envelope: dict[str, Any],
) -> dict[str, Any]:
    value = _exact_dict(
        _copy_json(shape),
        frozenset({"brane_intents", "object_intents", "relation_intents"}),
    )
    if type(value["object_intents"]) is not list:
        raise MemoryGateAGraphProofError("proposal shape is invalid.")
    return {
        "brane_intents": value["brane_intents"],
        "literal_envelope": _copy_json(literal_envelope),
        "object_intents": [
            {
                "literal_envelope": _copy_json(literal_envelope),
                "local_ref": intent["local_ref"],
                "object_role": intent["object_role"],
            }
            for intent in value["object_intents"]
        ],
        "outcome": "proposed",
        "relation_intents": value["relation_intents"],
    }


def _primary_local_refs(
    *,
    proposal: dict[str, Any],
    profile: MemoryGateAProposalProfile,
) -> tuple[str, str]:
    object_refs = [
        intent["local_ref"]
        for intent in proposal["object_intents"]
        if intent["object_role"] == profile.primary_object_role
    ]
    brane_refs = [
        intent["local_ref"]
        for intent in proposal["brane_intents"]
        if intent["brane_type"] == profile.primary_brane_type
    ]
    if len(object_refs) != 1 or len(brane_refs) != 1:
        raise MemoryGateAGraphProofError("proposal primary references are invalid.")
    return object_refs[0], brane_refs[0]


def _primary_local_refs_from_shape(
    *,
    shape: dict[str, Any],
    profile: MemoryGateAProposalProfile,
) -> tuple[str, str]:
    proposal = _proposal_from_shape(shape, literal_envelope={"schema_version": 1, "text": "x"})
    return _primary_local_refs(proposal=proposal, profile=profile)


def _proposal_shape_refs(
    shape: dict[str, Any],
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    value = _exact_dict(
        shape,
        frozenset({"brane_intents", "object_intents", "relation_intents"}),
    )
    try:
        return (
            tuple(intent["local_ref"] for intent in value["brane_intents"]),
            tuple(intent["local_ref"] for intent in value["object_intents"]),
            tuple(intent["local_ref"] for intent in value["relation_intents"]),
        )
    except (KeyError, TypeError) as exc:
        raise MemoryGateAGraphProofError("proposal shape is invalid.") from exc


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


def _anchor(value: Any, *, scope: bool) -> MemoryGateAAnchor:
    anchor = _exact_dict(value, frozenset({"target_id", "target_type"}))
    target_type = anchor["target_type"]
    if type(target_type) is not str or target_type not in {"brane", "event", "object"}:
        raise MemoryGateAGraphProofError("anchor is invalid.")
    if scope and target_type != "brane":
        raise MemoryGateAGraphProofError("scope anchor is invalid.")
    return MemoryGateAAnchor(target_type=target_type, target_id=anchor["target_id"])


def _exact_dict(value: Any, keys: frozenset[str]) -> dict[str, Any]:
    if type(value) is not dict or frozenset(value) != keys:
        raise MemoryGateAGraphProofError("memory graph value is invalid.")
    return value


def _copy_json(value: Any, *, depth: int = 0) -> Any:
    if depth > 16:
        raise MemoryGateAGraphProofError("memory graph value is invalid.")
    if type(value) in {type(None), bool, int, str}:
        return value
    if type(value) is list:
        if len(value) > 256:
            raise MemoryGateAGraphProofError("memory graph value is invalid.")
        return [_copy_json(item, depth=depth + 1) for item in value]
    if type(value) is dict:
        if len(value) > 256 or not all(type(key) is str for key in value):
            raise MemoryGateAGraphProofError("memory graph value is invalid.")
        return {key: _copy_json(item, depth=depth + 1) for key, item in value.items()}
    if type(value) is _MAPPING_PROXY_TYPE:
        return {key: _copy_json(item, depth=depth + 1) for key, item in value.items()}
    if type(value) is tuple:
        return [_copy_json(item, depth=depth + 1) for item in value]
    if type(value) is FrozenJsonArray:
        return [_copy_json(value[index], depth=depth + 1) for index in range(len(value))]
    raise MemoryGateAGraphProofError("memory graph value is invalid.")


def _freeze_json(value: Any) -> Any:
    copied = _copy_json(value)

    def freeze(item: Any) -> Any:
        if type(item) is dict:
            return MappingProxyType({key: freeze(value) for key, value in item.items()})
        if type(item) is list:
            return tuple(freeze(value) for value in item)
        return item

    return freeze(copied)


def _canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        _copy_json(value),
        allow_nan=False,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def _json_digest(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical_json_bytes(value)).hexdigest()


def _identifier(name: str, value: Any) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or len(value.encode("utf-8")) > _MAX_IDENTIFIER_BYTES
        or any(not character.isprintable() for character in value)
    ):
        raise ValueError(f"{name} must be a bounded identifier.")
    return value


def _literal(value: Any) -> str:
    if type(value) is not str or not value or len(value.encode("utf-8")) > _MAX_LITERAL_BYTES:
        raise ValueError("literal text must be bounded and non-empty.")
    return value


def _sha256(name: str, value: Any) -> str:
    if (
        type(value) is not str
        or len(value) != 71
        or not value.startswith("sha256:")
        or any(character not in "0123456789abcdef" for character in value[7:])
    ):
        raise ValueError(f"{name} must be a sha256 digest.")
    return value


def _call(callback: Callable[[str], None] | None, stage: str) -> None:
    if callback is not None:
        callback(stage)
