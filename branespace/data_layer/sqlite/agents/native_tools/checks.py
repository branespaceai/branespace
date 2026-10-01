"""One-use native-tool checks, reconstructed from canonical events and branes."""

from collections.abc import Mapping
from contextlib import nullcontext

from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.domain.substrate.connections import validate_connection_id
from branespace.kernel.domain.tools.agent.values.json_values import bounded_text, parse_bounded_json
from branespace.kernel.domain.tools.agent.values.primitives import (
    require_correlation_id,
    require_digest,
    require_identifier,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CONTRACT_DIGEST,
    IMAGE_GENERATE_CONTRACT_ID,
)
from branespace.kernel.domain.tools.capabilities.web_search import (
    WEB_SEARCH_CONTRACT_DIGEST,
    WEB_SEARCH_CONTRACT_ID,
)

_SOURCE = "kernel.native_tool_check"
_DISPATCHED = _SOURCE + ".dispatched"
_SETTLED = _SOURCE + ".settled"
_ACTOR = "local.node.operator"
_BRANE_TYPE = "native_tool.compatibility_check.v1"
_SCOPE_SCHEMA = "native_tool.compatibility_scope.v1"
_SCOPE_FIELDS = frozenset(
    (
        "schema_id",
        "provider_id",
        "provider_plugin_id",
        "capability_name",
        "model_id",
        "manifest_digest",
        "runtime_artifact_revision",
        "contract_id",
        "contract_digest",
        "connection_id",
        "connection_revision",
        "connection_binding_digest",
        "template_digest",
        "route_digest",
    )
)
_RECORD_FIELDS = frozenset(("operation_id", "scope", "scope_digest", "state"))
_TERMINAL_STATES = frozenset(
    ("supported", "not_confirmed", "outcome_unknown", "unavailable", "access_denied")
)
_CONTRACTS = {
    "image.generate": (IMAGE_GENERATE_CONTRACT_ID, IMAGE_GENERATE_CONTRACT_DIGEST),
    "web.search": (WEB_SEARCH_CONTRACT_ID, WEB_SEARCH_CONTRACT_DIGEST),
}
_MAX_SUPPORTED_MODELS = 256


class NativeToolCheckUnavailable(RuntimeError):
    """Content-free invalid or conflicting check lineage; never dispatch authority."""


def _invalid():
    return NativeToolCheckUnavailable("native_tool_check_unavailable")


def _scope(value):
    try:
        if not isinstance(value, Mapping) or set(value) != _SCOPE_FIELDS:
            raise ValueError
        result = dict(value)
        if result["schema_id"] != _SCOPE_SCHEMA:
            raise ValueError
        for name in ("provider_id", "provider_plugin_id", "capability_name", "contract_id"):
            require_identifier(result[name])
        if _CONTRACTS.get(result["capability_name"]) != (
            result["contract_id"],
            result["contract_digest"],
        ):
            raise ValueError
        model = bounded_text(result["model_id"], 255, minimum=1)
        if model != model.strip() or any(ord(character) < 32 for character in model):
            raise ValueError
        for name in (
            "manifest_digest",
            "runtime_artifact_revision",
            "contract_digest",
            "template_digest",
            "route_digest",
        ):
            require_digest(result[name])
        connection = tuple(
            result[name]
            for name in ("connection_id", "connection_revision", "connection_binding_digest")
        )
        if connection != (None, None, None):
            validate_connection_id(connection[0])
            if type(connection[1]) is not int or not 1 <= connection[1] < 2**63:
                raise ValueError
            require_digest(connection[2])
        route = {
            key: item for key, item in result.items() if key not in {"model_id", "route_digest"}
        }
        if result["route_digest"] != scoped_authority_scope_digest(route):
            raise ValueError
        return result
    except TypeError, ValueError:
        raise _invalid() from None


def _record(value, operation_id):
    try:
        if not isinstance(value, Mapping) or set(value) != _RECORD_FIELDS:
            raise ValueError
        if require_correlation_id(value["operation_id"]) != operation_id:
            raise ValueError
        scope = _scope(value["scope"])
        if (
            require_digest(value["scope_digest"]) != scoped_authority_scope_digest(scope)
            or value["state"] not in _TERMINAL_STATES
        ):
            raise ValueError
        return {**value, "scope": scope}
    except TypeError, ValueError:
        raise _invalid() from None


class SQLiteNativeToolCheckStore:
    def __init__(self, connection):
        self._db = connection
        self._transactions = SQLiteUnitOfWork(connection)
        self._events = SQLiteEventStore(connection)
        self._branes = SQLiteBraneStore(connection)

    def reserve(self, operation_id, scope):
        """Consume dispatch once; no reservation is replayable after restart."""
        require_correlation_id(operation_id)
        scope = _scope(scope)
        record = {
            "operation_id": operation_id,
            "scope": scope,
            "scope_digest": scoped_authority_scope_digest(scope),
            "state": "outcome_unknown",
        }
        with self._transactions.transaction():
            current, _ = self._read(operation_id)
            if current is not None:
                if current["scope"] != scope:
                    raise NativeToolCheckUnavailable("native_tool_check_conflict")
                return False, current
            event = self._append(_DISPATCHED, record)
            self._branes.create_brane(
                brane_id=operation_id, brane_type=_BRANE_TYPE, source_event_id=event.id
            )
            if self._read(operation_id) != (record, False):
                raise _invalid()
        return True, record

    def get(self, operation_id):
        require_correlation_id(operation_id)
        with nullcontext() if self._db.in_transaction else sqlite_read_snapshot(self._db):
            return self._read(operation_id)[0]

    def settle(self, operation_id, scope_digest, state):
        require_correlation_id(operation_id)
        require_digest(scope_digest)
        if type(state) is not str or state not in _TERMINAL_STATES:
            raise _invalid()
        with self._transactions.transaction():
            current, terminal = self._read(operation_id)
            if current is None or current["scope_digest"] != scope_digest:
                raise NativeToolCheckUnavailable("native_tool_check_conflict")
            if terminal:
                if current["state"] != state:
                    raise NativeToolCheckUnavailable("native_tool_check_conflict")
                return current
            record = {**current, "state": state}
            self._append(_SETTLED, record)
            if self._read(operation_id) != (record, True):
                raise _invalid()
        return record

    def supported_models(self, route_digest):
        require_digest(route_digest)
        with nullcontext() if self._db.in_transaction else sqlite_read_snapshot(self._db):
            # Bound distinct models, not repeated successful checks of one model.
            # The latest supported receipt must prove its complete lineage; a
            # corrupt latest receipt cannot fall back to an older success.
            rows = self._db.execute(
                """SELECT json_extract(receipt.payload_json, '$.operation_id') AS operation_id
                   FROM events AS receipt JOIN (
                       SELECT MAX(sequence) AS sequence FROM events WHERE event_type = ?
                       AND json_extract(payload_json, '$.scope.route_digest') = ?
                       AND json_extract(payload_json, '$.state') = 'supported'
                       GROUP BY json_extract(payload_json, '$.scope.model_id')
                       ORDER BY sequence DESC LIMIT ?
                   ) AS latest ON receipt.sequence = latest.sequence""",
                (_SETTLED, route_digest, _MAX_SUPPORTED_MODELS + 1),
            ).fetchall()
            if len(rows) > _MAX_SUPPORTED_MODELS:
                raise _invalid()
            models = set()
            for row in rows:
                current, terminal = self._read(row["operation_id"])
                if (
                    current is None
                    or not terminal
                    or current["state"] != "supported"
                    or current["scope"]["route_digest"] != route_digest
                ):
                    raise _invalid()
                models.add(current["scope"]["model_id"])
            return frozenset(models)

    def _read(self, operation_id):
        rows = self._db.execute(
            """SELECT sequence, id, event_type, actor_id, source, payload_json
               FROM events WHERE event_type IN (?, ?)
               AND json_extract(payload_json, '$.operation_id') = ?
               ORDER BY sequence LIMIT 3""",
            (_DISPATCHED, _SETTLED, operation_id),
        ).fetchall()
        brane = self._branes.get_brane(operation_id)
        if not rows:
            if brane is not None:
                raise _invalid()
            return None, False
        if (
            len(rows) > 2
            or brane is None
            or (brane.brane_type != _BRANE_TYPE or brane.source_event_id != rows[0]["id"])
        ):
            raise _invalid()
        records = []
        for index, row in enumerate(rows):
            if (
                row["event_type"] != (_DISPATCHED if index == 0 else _SETTLED)
                or row["source"] != _SOURCE
                or row["actor_id"] != _ACTOR
                or index
                and row["sequence"] <= rows[index - 1]["sequence"]
            ):
                raise _invalid()
            try:
                record = _record(
                    parse_bounded_json(row["payload_json"], maximum_bytes=8_192), operation_id
                )
            except TypeError, ValueError:
                raise _invalid() from None
            if not index and record["state"] != "outcome_unknown":
                raise _invalid()
            if index and any(record[key] != records[0][key] for key in ("scope", "scope_digest")):
                raise _invalid()
            records.append(record)
        return records[-1], len(rows) == 2

    def _append(self, event_type, record):
        return self._events.append(
            event_type=event_type, actor_id=_ACTOR, source=_SOURCE, payload=record
        )
