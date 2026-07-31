from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from typing import Protocol

PROTOCOL_VERSION = 1
FIXTURE_STORE_ID = "primary"
FIXTURE_GENERATION = "generation-1"

MIGRATION_SQL = (
    """
    CREATE TABLE memory_gate_a_inventory (
        store_id TEXT NOT NULL,
        generation TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state = 'ready'),
        PRIMARY KEY (store_id, generation)
    ) STRICT
    """.strip(),
    """
    CREATE TABLE memory_gate_a_projection (
        delivery_key TEXT PRIMARY KEY,
        item_id TEXT NOT NULL,
        content_object_id TEXT NOT NULL,
        payload_json TEXT NOT NULL
    ) STRICT
    """.strip(),
    """
    CREATE TABLE memory_gate_a_delivery (
        delivery_key TEXT PRIMARY KEY,
        payload_digest TEXT NOT NULL,
        store_id TEXT NOT NULL,
        generation TEXT NOT NULL,
        FOREIGN KEY (delivery_key)
            REFERENCES memory_gate_a_projection (delivery_key),
        FOREIGN KEY (store_id, generation)
            REFERENCES memory_gate_a_inventory (store_id, generation)
    ) STRICT
    """.strip(),
)

SEED_SQL = (
    "INSERT INTO memory_gate_a_inventory (store_id, generation, state) VALUES (?, ?, 'ready')",
    (FIXTURE_STORE_ID, FIXTURE_GENERATION),
)

MAX_IDENTIFIER_BYTES = 256
MAX_LITERAL_BYTES = 8 * 1024
MAX_PROJECTION_BYTES = 16 * 1024
MAX_SOURCE_ANCHORS = 8
_HEX_DIGITS = frozenset("0123456789abcdef")
_SOURCE_TARGET_TYPES = frozenset({"brane", "event", "object"})


class OwnDatabaseFacade(Protocol):
    def fetch_one(
        self, statement: str, parameters: tuple[object, ...]
    ) -> tuple[object, ...] | None: ...

    def execute(self, statement: str, parameters: tuple[object, ...]) -> object: ...


class OwnDatabaseContext(Protocol):
    def with_own_database(
        self, work: Callable[[OwnDatabaseFacade], dict[str, object]]
    ) -> dict[str, object]: ...


class MemoryGateAProjectionProviderFixtureError(RuntimeError):
    """Raised when the closed test-only projection protocol cannot continue."""


def _require_exact_keys(value: object, expected: frozenset[str]) -> dict[str, object]:
    if type(value) is not dict:
        raise MemoryGateAProjectionProviderFixtureError("memory gate-a projection fixture stopped.")
    keys = tuple(value.keys())
    if any(type(key) is not str for key in keys) or frozenset(keys) != expected:
        raise MemoryGateAProjectionProviderFixtureError("memory gate-a projection fixture stopped.")
    return value


def _require_text(value: object, *, maximum_bytes: int) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or len(value.encode("utf-8")) > maximum_bytes
        or any(not character.isprintable() for character in value)
    ):
        raise MemoryGateAProjectionProviderFixtureError("memory gate-a projection fixture stopped.")
    return value


def _require_sha256(value: object) -> str:
    digest = _require_text(value, maximum_bytes=71)
    if (
        len(digest) != 71
        or not digest.startswith("sha256:")
        or any(character not in _HEX_DIGITS for character in digest[7:])
    ):
        raise MemoryGateAProjectionProviderFixtureError("memory gate-a projection fixture stopped.")
    return digest


def _literal_envelope(value: object) -> dict[str, object]:
    envelope = _require_exact_keys(value, frozenset({"schema_version", "text"}))
    if type(envelope["schema_version"]) is not int or envelope["schema_version"] != 1:
        raise MemoryGateAProjectionProviderFixtureError("memory gate-a projection fixture stopped.")
    text = envelope["text"]
    if type(text) is not str or not text or len(text.encode("utf-8")) > MAX_LITERAL_BYTES:
        raise MemoryGateAProjectionProviderFixtureError("memory gate-a projection fixture stopped.")
    return {"schema_version": 1, "text": text}


def _anchor(value: object, *, scope: bool) -> dict[str, str]:
    anchor = _require_exact_keys(value, frozenset({"target_id", "target_type"}))
    target_id = _require_text(anchor["target_id"], maximum_bytes=MAX_IDENTIFIER_BYTES)
    target_type = _require_text(anchor["target_type"], maximum_bytes=MAX_IDENTIFIER_BYTES)
    if target_type not in _SOURCE_TARGET_TYPES or (scope and target_type != "brane"):
        raise MemoryGateAProjectionProviderFixtureError("memory gate-a projection fixture stopped.")
    return {"target_id": target_id, "target_type": target_type}


def _source_anchors(value: object) -> list[dict[str, str]]:
    if type(value) is not list or len(value) > MAX_SOURCE_ANCHORS:
        raise MemoryGateAProjectionProviderFixtureError("memory gate-a projection fixture stopped.")
    anchors = [_anchor(item, scope=False) for item in value]
    identities = [(item["target_type"], item["target_id"]) for item in anchors]
    if len(identities) != len(set(identities)):
        raise MemoryGateAProjectionProviderFixtureError("memory gate-a projection fixture stopped.")
    return anchors


def _canonical_projection_json(value: object) -> str:
    try:
        payload = json.dumps(
            value,
            allow_nan=False,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
    except (TypeError, ValueError) as error:
        raise MemoryGateAProjectionProviderFixtureError(
            "memory gate-a projection fixture stopped."
        ) from error
    if len(payload.encode("utf-8")) > MAX_PROJECTION_BYTES:
        raise MemoryGateAProjectionProviderFixtureError("memory gate-a projection fixture stopped.")
    return payload


def _projection_body(value: object) -> tuple[str, str, str]:
    body = _require_exact_keys(
        value,
        frozenset(
            {
                "content_object_digest",
                "content_object_id",
                "item_id",
                "literal_envelope",
                "materialization_event_id",
                "schema_version",
                "scope_anchor",
                "source_anchors",
            }
        ),
    )
    if type(body["schema_version"]) is not int or body["schema_version"] != 1:
        raise MemoryGateAProjectionProviderFixtureError("memory gate-a projection fixture stopped.")
    item_id = _require_text(body["item_id"], maximum_bytes=MAX_IDENTIFIER_BYTES)
    content_object_id = _require_text(body["content_object_id"], maximum_bytes=MAX_IDENTIFIER_BYTES)
    validated_body = {
        "content_object_digest": _require_sha256(body["content_object_digest"]),
        "content_object_id": content_object_id,
        "item_id": item_id,
        "literal_envelope": _literal_envelope(body["literal_envelope"]),
        "materialization_event_id": _require_text(
            body["materialization_event_id"], maximum_bytes=MAX_IDENTIFIER_BYTES
        ),
        "schema_version": 1,
        "scope_anchor": _anchor(body["scope_anchor"], scope=True),
        "source_anchors": _source_anchors(body["source_anchors"]),
    }
    return _canonical_projection_json(validated_body), item_id, content_object_id


def _validate_inventory_row(row: object, *, store_id: str, generation: str) -> tuple[str, str, str]:
    if type(row) is not tuple or len(row) != 3 or row != (store_id, generation, "ready"):
        raise MemoryGateAProjectionProviderFixtureError("memory gate-a projection fixture stopped.")
    return store_id, generation, "ready"


def _validate_work_result(
    result: object,
    *,
    expected_state: frozenset[str],
    store_id: str,
    generation: str,
    delivery_key: str | None = None,
    payload_digest: str | None = None,
) -> dict[str, object]:
    expected_keys = {"generation", "state", "store_id"}
    if delivery_key is not None:
        expected_keys.update({"delivery_key", "payload_digest"})
    value = _require_exact_keys(result, frozenset(expected_keys))
    if (
        type(value["state"]) is not str
        or value["state"] not in expected_state
        or type(value["store_id"]) is not str
        or value["store_id"] != store_id
        or type(value["generation"]) is not str
        or value["generation"] != generation
    ):
        raise MemoryGateAProjectionProviderFixtureError("memory gate-a projection fixture stopped.")
    if delivery_key is not None and (
        type(value["delivery_key"]) is not str
        or value["delivery_key"] != delivery_key
        or type(value["payload_digest"]) is not str
        or value["payload_digest"] != payload_digest
    ):
        raise MemoryGateAProjectionProviderFixtureError("memory gate-a projection fixture stopped.")
    return dict(value)


class MemoryGateAProjectionProviderFixture:
    """Stateless provider fixture whose only authority is one scoped DB callback."""

    __slots__ = ()

    def __call__(self, request: object, context: OwnDatabaseContext) -> dict[str, object]:
        readiness = (
            type(request) is dict
            and type(request.get("operation")) is str
            and request["operation"] == "readiness"
        )
        value = _require_exact_keys(
            request,
            frozenset(
                {
                    "generation",
                    "operation",
                    "protocol_version",
                    "store_id",
                }
            )
            if readiness
            else frozenset(
                {
                    "delivery_key",
                    "generation",
                    "operation",
                    "payload_digest",
                    "projection_body",
                    "protocol_version",
                    "store_id",
                }
            ),
        )
        if type(value["protocol_version"]) is not int or value["protocol_version"] != 1:
            raise MemoryGateAProjectionProviderFixtureError(
                "memory gate-a projection fixture stopped."
            )
        operation = value["operation"]
        if type(operation) is str and operation == "readiness":
            return self._readiness(value, context)
        if type(operation) is str and operation == "projection":
            return self._projection(value, context)
        raise MemoryGateAProjectionProviderFixtureError("memory gate-a projection fixture stopped.")

    @staticmethod
    def _readiness(request: dict[str, object], context: OwnDatabaseContext) -> dict[str, object]:
        store_id = _require_text(request["store_id"], maximum_bytes=MAX_IDENTIFIER_BYTES)
        generation = _require_text(request["generation"], maximum_bytes=MAX_IDENTIFIER_BYTES)

        def work(database: OwnDatabaseFacade) -> dict[str, object]:
            row = database.fetch_one(
                """
                SELECT store_id, generation, state
                FROM memory_gate_a_inventory
                WHERE store_id = ? AND generation = ?
                """.strip(),
                (store_id, generation),
            )
            _validate_inventory_row(row, store_id=store_id, generation=generation)
            return {
                "generation": generation,
                "state": "ready",
                "store_id": store_id,
            }

        result = context.with_own_database(work)
        return _validate_work_result(
            result,
            expected_state=frozenset({"ready"}),
            store_id=store_id,
            generation=generation,
        )

    @staticmethod
    def _projection(request: dict[str, object], context: OwnDatabaseContext) -> dict[str, object]:
        store_id = _require_text(request["store_id"], maximum_bytes=MAX_IDENTIFIER_BYTES)
        generation = _require_text(request["generation"], maximum_bytes=MAX_IDENTIFIER_BYTES)
        delivery_key = _require_sha256(request["delivery_key"])
        payload_digest = _require_sha256(request["payload_digest"])
        projection_json, item_id, content_object_id = _projection_body(request["projection_body"])
        expected_payload_digest = (
            "sha256:" + hashlib.sha256(projection_json.encode("utf-8")).hexdigest()
        )
        if payload_digest != expected_payload_digest:
            raise MemoryGateAProjectionProviderFixtureError(
                "memory gate-a projection fixture stopped."
            )

        def work(database: OwnDatabaseFacade) -> dict[str, object]:
            inventory_row = database.fetch_one(
                """
                SELECT store_id, generation, state
                FROM memory_gate_a_inventory
                WHERE store_id = ? AND generation = ?
                """.strip(),
                (store_id, generation),
            )
            _validate_inventory_row(inventory_row, store_id=store_id, generation=generation)
            delivery_row = database.fetch_one(
                """
                SELECT
                    delivery.payload_digest,
                    delivery.store_id,
                    delivery.generation,
                    projection.item_id,
                    projection.content_object_id,
                    projection.payload_json
                FROM memory_gate_a_delivery AS delivery
                JOIN memory_gate_a_projection AS projection
                  ON projection.delivery_key = delivery.delivery_key
                WHERE delivery.delivery_key = ?
                """.strip(),
                (delivery_key,),
            )
            if delivery_row is not None:
                if type(delivery_row) is not tuple or delivery_row != (
                    payload_digest,
                    store_id,
                    generation,
                    item_id,
                    content_object_id,
                    projection_json,
                ):
                    raise MemoryGateAProjectionProviderFixtureError(
                        "memory gate-a projection fixture stopped."
                    )
                return {
                    "delivery_key": delivery_key,
                    "generation": generation,
                    "payload_digest": payload_digest,
                    "state": "already_committed",
                    "store_id": store_id,
                }

            database.execute(
                """
                INSERT INTO memory_gate_a_projection (
                    delivery_key, item_id, content_object_id, payload_json
                ) VALUES (?, ?, ?, ?)
                """.strip(),
                (delivery_key, item_id, content_object_id, projection_json),
            )
            database.execute(
                """
                INSERT INTO memory_gate_a_delivery (
                    delivery_key, payload_digest, store_id, generation
                ) VALUES (?, ?, ?, ?)
                """.strip(),
                (delivery_key, payload_digest, store_id, generation),
            )
            return {
                "delivery_key": delivery_key,
                "generation": generation,
                "payload_digest": payload_digest,
                "state": "committed",
                "store_id": store_id,
            }

        result = context.with_own_database(work)
        return _validate_work_result(
            result,
            expected_state=frozenset({"already_committed", "committed"}),
            store_id=store_id,
            generation=generation,
            delivery_key=delivery_key,
            payload_digest=payload_digest,
        )
