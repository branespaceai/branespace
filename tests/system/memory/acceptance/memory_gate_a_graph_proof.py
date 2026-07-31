from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Literal

from branespace.kernel.domain.substrate.json_values import FrozenJsonArray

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
