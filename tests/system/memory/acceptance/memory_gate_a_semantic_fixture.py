from __future__ import annotations

import hashlib
import json
import sys
from typing import NoReturn

PROTOCOL_VERSION = 1
HANDLER_SELECTOR = "memory_operation"
DECLINE_LITERAL = "[fixture:decline]"

LITERAL_CONTENT_ROLE_TOKEN = "tests.memory_gate_a.literal_content"
ITEM_BRANE_TYPE_TOKEN = "tests.memory_gate_a.item"
ITEM_CONTENT_RELATION_TYPE_TOKEN = "tests.memory_gate_a.item_content"
ITEM_SCOPE_RELATION_TYPE_TOKEN = "tests.memory_gate_a.item_scope"
ITEM_SOURCE_RELATION_TYPE_TOKEN = "tests.memory_gate_a.item_source"
PROJECTION_PROFILE_TOKEN = "tests.memory_gate_a.literal_projection.v1"

MAX_INPUT_BYTES = 64 * 1024
MAX_LITERAL_BYTES = 8 * 1024
MAX_IDENTIFIER_BYTES = 256
MAX_SOURCE_ANCHORS = 8

_HEX_DIGITS = frozenset("0123456789abcdef")
_SOURCE_TARGET_TYPES = frozenset({"brane", "event", "object"})


class MemoryGateASemanticFixtureError(RuntimeError):
    """Raised when the closed test-only semantic protocol is violated."""


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    value: dict[str, object] = {}
    for key, item in pairs:
        if key in value:
            raise MemoryGateASemanticFixtureError("memory gate-a fixture rejected input.")
        value[key] = item
    return value


def _reject_json_constant(_value: str) -> NoReturn:
    raise MemoryGateASemanticFixtureError("memory gate-a fixture rejected input.")


def _require_exact_keys(value: object, expected: frozenset[str]) -> dict[str, object]:
    if type(value) is not dict:
        raise MemoryGateASemanticFixtureError("memory gate-a fixture rejected input.")
    keys = tuple(value.keys())
    if any(type(key) is not str for key in keys) or frozenset(keys) != expected:
        raise MemoryGateASemanticFixtureError("memory gate-a fixture rejected input.")
    return value


def _require_integer(value: object, *, minimum: int, maximum: int) -> int:
    if type(value) is not int or value < minimum or value > maximum:
        raise MemoryGateASemanticFixtureError("memory gate-a fixture rejected input.")
    return value


def _require_text(value: object, *, maximum_bytes: int, identifier: bool = False) -> str:
    if type(value) is not str or not value or len(value.encode("utf-8")) > maximum_bytes:
        raise MemoryGateASemanticFixtureError("memory gate-a fixture rejected input.")
    if identifier and (
        value != value.strip() or any(not character.isprintable() for character in value)
    ):
        raise MemoryGateASemanticFixtureError("memory gate-a fixture rejected input.")
    return value


def _require_sha256(value: object) -> str:
    digest = _require_text(value, maximum_bytes=71, identifier=True)
    if (
        len(digest) != 71
        or not digest.startswith("sha256:")
        or any(character not in _HEX_DIGITS for character in digest[7:])
    ):
        raise MemoryGateASemanticFixtureError("memory gate-a fixture rejected input.")
    return digest


def _literal_envelope(value: object) -> dict[str, object]:
    envelope = _require_exact_keys(value, frozenset({"schema_version", "text"}))
    if envelope["schema_version"] != 1 or type(envelope["schema_version"]) is not int:
        raise MemoryGateASemanticFixtureError("memory gate-a fixture rejected input.")
    text = _require_text(envelope["text"], maximum_bytes=MAX_LITERAL_BYTES)
    return {"schema_version": 1, "text": text}


def _anchor(value: object, *, scope: bool) -> dict[str, str]:
    anchor = _require_exact_keys(value, frozenset({"target_id", "target_type"}))
    target_type = _require_text(
        anchor["target_type"], maximum_bytes=MAX_IDENTIFIER_BYTES, identifier=True
    )
    if target_type not in _SOURCE_TARGET_TYPES or (scope and target_type != "brane"):
        raise MemoryGateASemanticFixtureError("memory gate-a fixture rejected input.")
    target_id = _require_text(
        anchor["target_id"], maximum_bytes=MAX_IDENTIFIER_BYTES, identifier=True
    )
    return {"target_id": target_id, "target_type": target_type}


def _source_anchors(value: object) -> list[dict[str, str]]:
    if type(value) is not list or len(value) > MAX_SOURCE_ANCHORS:
        raise MemoryGateASemanticFixtureError("memory gate-a fixture rejected input.")
    anchors = [_anchor(item, scope=False) for item in value]
    identities = [(item["target_type"], item["target_id"]) for item in anchors]
    if len(identities) != len(set(identities)):
        raise MemoryGateASemanticFixtureError("memory gate-a fixture rejected input.")
    return anchors


def _canonical_json_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        allow_nan=False,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def _local_endpoint(local_ref: str) -> dict[str, str]:
    return {"kind": "local", "ref": local_ref}


def _external_endpoint(anchor: dict[str, str]) -> dict[str, object]:
    return {"anchor": dict(anchor), "kind": "external"}


def _participant(role: str, target: dict[str, object] | dict[str, str]) -> dict[str, object]:
    return {"role": role, "target": target}


def _handle_create(request: dict[str, object]) -> dict[str, object]:
    _require_exact_keys(
        request,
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
    _require_text(
        request["operation_correlation"],
        maximum_bytes=MAX_IDENTIFIER_BYTES,
        identifier=True,
    )
    literal_envelope = _literal_envelope(request["literal_envelope"])
    literal_text = literal_envelope["text"]
    literal_utf8_bytes = _require_integer(
        request["literal_utf8_bytes"], minimum=1, maximum=MAX_LITERAL_BYTES
    )
    if literal_utf8_bytes != len(literal_text.encode("utf-8")):
        raise MemoryGateASemanticFixtureError("memory gate-a fixture rejected input.")
    scope_anchor = _anchor(request["scope_anchor"], scope=True)
    source_anchors = _source_anchors(request["source_anchors"])

    if literal_text == DECLINE_LITERAL:
        return {"outcome": "declined", "reason_code": "fixture_declined"}

    relation_intents: list[dict[str, object]] = [
        {
            "local_ref": "item_content",
            "participants": [
                _participant("item", _local_endpoint("item")),
                _participant("content", _local_endpoint("content")),
            ],
            "relation_type": ITEM_CONTENT_RELATION_TYPE_TOKEN,
        },
        {
            "local_ref": "item_scope",
            "participants": [
                _participant("item", _local_endpoint("item")),
                _participant("scope", _external_endpoint(scope_anchor)),
            ],
            "relation_type": ITEM_SCOPE_RELATION_TYPE_TOKEN,
        },
    ]
    relation_intents.extend(
        {
            "local_ref": f"item_source_{index}",
            "participants": [
                _participant("item", _local_endpoint("item")),
                _participant("source", _external_endpoint(anchor)),
            ],
            "relation_type": ITEM_SOURCE_RELATION_TYPE_TOKEN,
        }
        for index, anchor in enumerate(source_anchors)
    )
    return {
        "brane_intents": [
            {
                "brane_type": ITEM_BRANE_TYPE_TOKEN,
                "local_ref": "item",
            }
        ],
        "literal_envelope": literal_envelope,
        "object_intents": [
            {
                "literal_envelope": literal_envelope,
                "local_ref": "content",
                "object_role": LITERAL_CONTENT_ROLE_TOKEN,
            }
        ],
        "outcome": "proposed",
        "relation_intents": relation_intents,
    }


def _relation_ids(value: object, *, source_count: int) -> dict[str, object]:
    expected_local_refs = (
        "item_content",
        "item_scope",
        *(f"item_source_{index}" for index in range(source_count)),
    )
    relation_ids = _require_exact_keys(value, frozenset(expected_local_refs))
    normalized = {
        local_ref: _require_text(
            relation_ids[local_ref],
            maximum_bytes=MAX_IDENTIFIER_BYTES,
            identifier=True,
        )
        for local_ref in expected_local_refs
    }
    if len(normalized.values()) != len(set(normalized.values())):
        raise MemoryGateASemanticFixtureError("memory gate-a fixture rejected input.")
    return normalized


def _commit_evidence(value: object) -> dict[str, object]:
    evidence = _require_exact_keys(
        value,
        frozenset(
            {
                "content_object_bytes",
                "content_object_digest",
                "content_object_id",
                "item_id",
                "literal_envelope",
                "materialization_event_id",
                "proposal_digest",
                "relation_ids",
                "request_digest",
                "scope_anchor",
                "source_anchors",
            }
        ),
    )
    literal_envelope = _literal_envelope(evidence["literal_envelope"])
    object_bytes = _canonical_json_bytes(literal_envelope)
    expected_object_digest = "sha256:" + hashlib.sha256(object_bytes).hexdigest()
    content_object_digest = _require_sha256(evidence["content_object_digest"])
    content_object_bytes = _require_integer(
        evidence["content_object_bytes"], minimum=1, maximum=MAX_LITERAL_BYTES * 2
    )
    if content_object_bytes != len(object_bytes) or content_object_digest != expected_object_digest:
        raise MemoryGateASemanticFixtureError("memory gate-a fixture rejected input.")
    scope_anchor = _anchor(evidence["scope_anchor"], scope=True)
    source_anchors = _source_anchors(evidence["source_anchors"])
    return {
        "content_object_bytes": content_object_bytes,
        "content_object_digest": content_object_digest,
        "content_object_id": _require_text(
            evidence["content_object_id"],
            maximum_bytes=MAX_IDENTIFIER_BYTES,
            identifier=True,
        ),
        "item_id": _require_text(
            evidence["item_id"], maximum_bytes=MAX_IDENTIFIER_BYTES, identifier=True
        ),
        "literal_envelope": literal_envelope,
        "materialization_event_id": _require_text(
            evidence["materialization_event_id"],
            maximum_bytes=MAX_IDENTIFIER_BYTES,
            identifier=True,
        ),
        "proposal_digest": _require_sha256(evidence["proposal_digest"]),
        "relation_ids": _relation_ids(evidence["relation_ids"], source_count=len(source_anchors)),
        "request_digest": _require_sha256(evidence["request_digest"]),
        "scope_anchor": scope_anchor,
        "source_anchors": source_anchors,
    }


def _projection_profile(value: object) -> None:
    profile = _require_exact_keys(value, frozenset({"profile_token", "schema_version"}))
    if (
        type(profile["schema_version"]) is not int
        or profile["schema_version"] != 1
        or type(profile["profile_token"]) is not str
        or profile["profile_token"] != PROJECTION_PROFILE_TOKEN
    ):
        raise MemoryGateASemanticFixtureError("memory gate-a fixture rejected input.")


def _handle_post_commit(request: dict[str, object]) -> dict[str, object]:
    _require_exact_keys(
        request,
        frozenset(
            {
                "commit_evidence",
                "operation_correlation",
                "phase",
                "projection_profile",
                "protocol_version",
            }
        ),
    )
    _require_text(
        request["operation_correlation"],
        maximum_bytes=MAX_IDENTIFIER_BYTES,
        identifier=True,
    )
    evidence = _commit_evidence(request["commit_evidence"])
    _projection_profile(request["projection_profile"])

    relation_ids = evidence["relation_ids"]
    canonical_references = {
        "content_object_id": evidence["content_object_id"],
        "item_id": evidence["item_id"],
        "materialization_event_id": evidence["materialization_event_id"],
        "relation_ids": relation_ids,
    }
    projection_body = {
        "content_object_digest": evidence["content_object_digest"],
        "content_object_id": evidence["content_object_id"],
        "item_id": evidence["item_id"],
        "literal_envelope": evidence["literal_envelope"],
        "materialization_event_id": evidence["materialization_event_id"],
        "schema_version": 1,
        "scope_anchor": evidence["scope_anchor"],
        "source_anchors": evidence["source_anchors"],
    }
    return {
        "canonical_references": canonical_references,
        "outcome": "projection_ready",
        "projection_body": projection_body,
    }


def handle_memory_operation(request: object) -> dict[str, object]:
    post_commit = (
        type(request) is dict
        and type(request.get("phase")) is str
        and request["phase"] == "post_commit"
    )
    value = _require_exact_keys(
        request,
        frozenset(
            {
                "commit_evidence",
                "operation_correlation",
                "phase",
                "projection_profile",
                "protocol_version",
            }
        )
        if post_commit
        else frozenset(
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
    if type(value["protocol_version"]) is not int or value["protocol_version"] != PROTOCOL_VERSION:
        raise MemoryGateASemanticFixtureError("memory gate-a fixture rejected input.")
    phase = value["phase"]
    if type(phase) is str and phase == "create":
        return _handle_create(value)
    if type(phase) is str and phase == "post_commit":
        return _handle_post_commit(value)
    raise MemoryGateASemanticFixtureError("memory gate-a fixture rejected input.")


def _read_request() -> object:
    payload = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    if not payload or len(payload) > MAX_INPUT_BYTES:
        raise MemoryGateASemanticFixtureError("memory gate-a fixture rejected input.")
    return json.loads(
        payload.decode("utf-8"),
        object_pairs_hook=_reject_duplicate_keys,
        parse_constant=_reject_json_constant,
    )


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] != HANDLER_SELECTOR:
        return 2
    try:
        request = _read_request()
        result = handle_memory_operation(request)
        output = _canonical_json_bytes(result)
    except _INPUT_ERRORS:
        sys.stderr.write("memory gate-a fixture rejected input.\n")
        return 2
    sys.stdout.buffer.write(output + b"\n")
    return 0


_INPUT_ERRORS = (json.JSONDecodeError, MemoryGateASemanticFixtureError, UnicodeError)


if __name__ == "__main__":
    raise SystemExit(main())
