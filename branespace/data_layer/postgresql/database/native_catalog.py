"""Closed recovery manifest for journaled PostgreSQL vector objects."""

import re
from hashlib import sha256
from types import SimpleNamespace

from branespace.data_layer.postgresql.agents.memory.initial_layout import InitialMemoryLayoutJournal
from branespace.data_layer.postgresql.agents.memory.native_journal import MemoryLayoutJournal
from branespace.data_layer.postgresql.agents.memory.native_layout import generation_definition
from branespace.data_layer.postgresql.models.native_vector_catalog import (
    extension_profile,
    inspect_definition,
    inspect_layout,
    inspect_native_index,
    inspect_table_grants,
)
from branespace.data_layer.postgresql.models.native_vector_journal import LayoutJournal
from branespace.data_layer.postgresql.models.native_vector_layout import INDEX_RECIPE
from branespace.data_layer.postgresql.runtime.history import history_snapshot
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutUnavailable

_FAMILIES = {
    "message": (LayoutJournal, "bnv_"),
    "memory-rebuild": (MemoryLayoutJournal, "bmv_"),
    "memory-initial": (InitialMemoryLayoutJournal, "bmo_"),
}
_FIELDS = {
    "family",
    "identity",
    "table",
    "dimensions",
    "extension_schema",
    "extension_version",
    "runtime_user",
    "present",
    "granted",
    "indexed",
    "request_digest",
}


def _require(value):
    if not value:
        raise CoreStorageUnavailable("Native vector recovery facts are inconsistent.")


def validate_manifest(objects, *, table_names=None, runtime_user=None):
    """Validate inert archive facts before using any identifier in native operations."""
    _require(type(objects) is list)
    names = set()
    for obj in objects:
        _require(type(obj) is dict and set(obj) == _FIELDS)
        _require(type(obj["family"]) is str and obj["family"] in _FAMILIES)
        identity = obj["identity"]
        _require(type(identity) is str and re.fullmatch(r"[A-Za-z0-9_.:-]{1,256}", identity))
        table = _FAMILIES[obj["family"]][1] + sha256(identity.encode("ascii")).hexdigest()[:24]
        _require(obj["table"] == table and table not in names)
        names.add(table)
        _require(type(obj["dimensions"]) is int and 1 <= obj["dimensions"] <= 2000)
        for key in ("runtime_user", "extension_schema"):
            _require(type(obj[key]) is str and re.fullmatch(r"[a-z][a-z0-9_]{0,62}", obj[key]))
        _require(obj["extension_version"] == "0.8.7")
        _require(
            type(obj["request_digest"]) is str
            and re.fullmatch(r"sha256:[0-9a-f]{64}", obj["request_digest"])
        )
        _require(all(type(obj[key]) is bool for key in ("present", "granted", "indexed")))
        _require(obj["present"] or not (obj["granted"] or obj["indexed"]))
        _require(not obj["indexed"] or obj["granted"])
        if runtime_user is not None:
            _require(obj["runtime_user"] == runtime_user)
    if table_names is not None:
        present = {obj["table"] for obj in objects if obj["present"]}
        # Only adapter-generated names are candidates, never an arbitrary prefix allowlist.
        expected = {name for name in table_names if name.startswith(("bnv_", "bmv_", "bmo_"))}
        _require(present == expected)
    _require(objects == sorted(objects, key=lambda obj: obj["table"]))
    return objects


def _read_one(connection, transactions, family, identity, journal_type):
    request = SimpleNamespace(**{journal_type.identity_column: identity})
    retained = connection.execute(
        f"SELECT intent_event_id FROM {journal_type.steps_table} "
        f"WHERE {journal_type.identity_column}=%s AND step='table'",
        (identity,),
    ).fetchone()
    _require(retained is not None)
    event = PostgreSQLEventStore(connection, transactions).get_event(retained["intent_event_id"])
    _require(event is not None)
    facts = to_json_compatible(
        {k: v for k, v in event.payload.items() if k not in {"request_digest", "step"}}
    )
    _require(facts.get(journal_type.identity_column) == identity)
    _require(facts.get("index_recipe") == INDEX_RECIPE)
    space = ModelEmbeddingVectorSpace.from_payload(facts["vector_space"])
    _require(1 <= space.dimensions <= 2000 and space.payload["distance_metric"] == "cosine")
    extension = extension_profile(connection)
    _require(
        facts.get("extension_schema") == extension["schema"]
        and facts.get("extension_version") == extension["extversion"]
    )
    journal = journal_type(connection, transactions, request, facts)
    steps = {step: journal.read(step) for step in ("table", "grant", "index")}
    _require(steps["table"] is not None)
    table = _FAMILIES[family][1] + sha256(identity.encode("ascii")).hexdigest()[:24]
    if family == "message":
        origin = connection.execute(
            "SELECT scope_digest,slot FROM relevance_native_vector_slots WHERE origin_job_id=%s",
            (identity,),
        ).fetchone()
        _require(
            origin is not None
            and facts.get("scope_digest") == origin["scope_digest"]
            and facts.get("slot") == origin["slot"]
        )
        present = inspect_layout(
            connection,
            SimpleNamespace(job_id=identity, vector_space=space),
            allow_index=steps["index"] is not None,
        )
    else:
        _require(facts.get("corpus") == "memory")
        generation = SimpleNamespace(vector_space=space, generation_pin=facts["generation_pin"])
        present = inspect_definition(
            connection,
            **generation_definition(table, facts["scope_key"], generation),
            allow_index=steps["index"] is not None,
        )
    granted = present and inspect_table_grants(connection, table, facts["runtime_user"])
    indexed = present and inspect_native_index(
        connection, table, vector_column=4 if family == "message" else 5
    )
    native = dict(table=present, grant=granted, index=indexed)
    previous = None
    for step in ("table", "grant", "index"):
        record = steps[step]
        if record is None:
            _require(not native[step])
        else:
            _require(
                previous is None
                or (
                    steps[previous] is not None
                    and steps[previous]["completion_event_id"] is not None
                )
            )
            _require(record["completion_event_id"] is None or native[step])
        previous = step
    return dict(
        family=family,
        identity=identity,
        table=table,
        dimensions=space.dimensions,
        extension_schema=extension["schema"],
        extension_version=extension["extversion"],
        runtime_user=facts["runtime_user"],
        present=present,
        granted=granted,
        indexed=indexed,
        request_digest=journal.digest,
    )


def read_native_objects(connection):
    """Observe current catalog facts without settling/replaying any entered step."""
    try:
        result = []
        with history_snapshot(connection):
            transactions = PostgreSQLUnitOfWork(connection)
            for family, (journal, _prefix) in _FAMILIES.items():
                # Fresh schemas only. Older migration profiles do not acquire this capability.
                rows = connection.execute(
                    f"SELECT {journal.identity_column} AS identity FROM {journal.layouts_table}"
                ).fetchall()
                result.extend(
                    _read_one(connection, transactions, family, row["identity"], journal)
                    for row in rows
                )
        return validate_manifest(sorted(result, key=lambda obj: obj["table"]))
    except KeyError, ValueError, TypeError, NativeVectorLayoutUnavailable:
        raise CoreStorageUnavailable("Native vector recovery facts are inconsistent.") from None


def fixed_catalog(catalog):
    """Keep the admitted migration profile exact; remove only inspected derived objects."""
    tables = {obj["table"] for obj in catalog.get("native_vectors", ()) if obj["present"]}
    relations = tables | {name + suffix for name in tables for suffix in ("_p", "_a")}
    result = {key: value for key, value in catalog.items() if key != "native_vectors"}
    for key in ("columns", "constraints", "triggers"):
        result[key] = [row for row in catalog[key] if row["table_name"] not in tables]
    for key in ("relations", "indexes"):
        result[key] = [row for row in catalog[key] if row["name"] not in relations]
    return result


def archive_entries(objects):
    """The exact pg_dump TOC additions for the inspected native object set."""
    rows = []
    for obj in objects:
        if not obj["present"]:
            continue
        table = obj["table"]
        rows.extend(
            [
                ["TABLE", "<core>", table],
                ["TABLE DATA", "<core>", table],
                ["CONSTRAINT", "<core>", table, table + "_p"],
                ["FK CONSTRAINT", "<core>", table, table + "_f"],
                ["TRIGGER", "<core>", table, "core_storage_changed"],
            ]
        )
        if obj["family"] == "message":
            rows.append(["FK CONSTRAINT", "<core>", table, table + "_c"])
        if obj["indexed"]:
            rows.append(["INDEX", "<core>", table + "_a"])
    return sorted(rows)


def require_archive_environment(connection, objects):
    if not objects:
        return
    try:
        profile = extension_profile(connection)
        _require(
            all(
                obj["extension_schema"] == profile["schema"]
                and obj["extension_version"] == profile["extversion"]
                for obj in objects
            )
        )
    except NativeVectorLayoutUnavailable:
        raise CoreStorageUnavailable("Native vector archive environment is unavailable.") from None
