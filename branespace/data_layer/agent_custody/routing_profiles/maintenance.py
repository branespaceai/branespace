"""Explicit maintenance audit and atomic reconstruction of routing coordinates.

Canonical events and normalized current rows must agree before this owner can
publish derived heads. Ordinary reads never invoke a rebuild or replay history.
"""

from branespace.kernel.domain.agents.presets.composition_presets import validate_preset_id
from branespace.kernel.domain.agents.presets.routing_presets import ROUTING_PROFILE_EVENT_SOURCE
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError
from branespace.kernel.services.composition_presets.routing import (
    validate_routing_profile_transition,
)

from .access import RoutingAccess, components

_HEADS = "routing_profile_heads"
_GLOBAL = "routing_profile_global"
_MARKER = "routing_profile_projection_state"
_PAGE_SIZE = 64


def _bound(statement, count, dialect):
    if dialect == "sqlserver":
        return statement.replace("SELECT ", f"SELECT TOP ({count}) ", 1)
    return statement + (
        f" FETCH FIRST {count} ROWS ONLY" if dialect == "oracle" else f" LIMIT {count}"
    )


def _marker(access):
    rows = access.read(f"SELECT singleton,format_version,complete FROM {_MARKER}", {}, 2)
    if len(rows) != 1 or rows[0] not in (
        {"singleton": 1, "format_version": 1, "complete": 0},
        {"singleton": 1, "format_version": 1, "complete": 1},
    ):
        raise ObjectStoreIntegrityError("Routing Profile projection readiness is invalid.")
    return rows[0]["complete"]


def _set_marker(access, before, after):
    if (
        access.write(
            f"UPDATE {_MARKER} SET complete="
            + access.bind("after")
            + " WHERE singleton=1 AND format_version=1 AND complete="
            + access.bind("before"),
            {"before": before, "after": after},
        )
        != 1
    ):
        raise ObjectStoreIntegrityError("Routing Profile projection readiness changed.")


def _audit(access, fields, require_custody):
    canonical, heads = {}, {}
    last_event_id, after = None, 0
    while True:
        if require_custody is not None:
            require_custody()
        rows = access.read(
            _bound(
                "SELECT * FROM events WHERE source="
                + access.bind("source")
                + " AND sequence>"
                + access.bind("after")
                + " ORDER BY sequence",
                _PAGE_SIZE,
                access.dialect,
            ),
            {"source": ROUTING_PROFILE_EVENT_SOURCE, "after": after},
            _PAGE_SIZE,
        )
        for row in rows:
            event = access.event(row)
            if event.source != ROUTING_PROFILE_EVENT_SOURCE or event.sequence <= after:
                raise ObjectStoreIntegrityError("Routing Profile canonical order is invalid.")
            profile_id = validate_preset_id(event.payload.get("profile_id"))
            record = validate_routing_profile_transition(
                profile_id,
                canonical.get(profile_id),
                event_type=event.event_type,
                payload=to_json_compatible(event.payload),
            )
            first = heads.get(profile_id, {}).get("creation_event_id", event.id)
            heads[profile_id] = {
                "profile_id": profile_id,
                "status": record.status.value,
                "creation_event_id": first,
                "current_event_id": event.id,
            }
            canonical[profile_id] = record
            last_event_id, after = event.id, event.sequence
        if len(rows) < _PAGE_SIZE:
            break
    seen, after_profile = set(), None
    while True:
        if require_custody is not None:
            require_custody()
        statement, parameters = "SELECT profile_id FROM routing_profiles", {}
        if after_profile is not None:
            statement += " WHERE profile_id>" + access.bind("after")
            parameters["after"] = after_profile
        rows = access.read(
            _bound(statement + " ORDER BY profile_id", _PAGE_SIZE, access.dialect),
            parameters,
            _PAGE_SIZE,
        )
        for row in rows:
            profile_id = validate_preset_id(row["profile_id"])
            if profile_id in seen or profile_id not in canonical:
                raise ObjectStoreIntegrityError("Routing Profile canonical inventory disagrees.")
            if fields.read(profile_id) != canonical[profile_id]:
                raise ObjectStoreIntegrityError("Routing Profile canonical projection disagrees.")
            seen.add(profile_id)
            after_profile = profile_id
        if len(rows) < _PAGE_SIZE:
            break
    if seen != set(canonical):
        raise ObjectStoreIntegrityError("Routing Profile canonical inventory is incomplete.")
    return heads, last_event_id, after


def _replace_rows(access, heads, last_event_id, last_sequence):
    for table in (_HEADS, _GLOBAL):
        count_rows = access.read(f"SELECT COUNT(*) AS n FROM {table}", {}, 1)
        if len(count_rows) != 1 or access.write(f"DELETE FROM {table}", {}) != count_rows[0]["n"]:
            raise ObjectStoreIntegrityError(
                "Routing Profile projection changed during maintenance."
            )
    for profile_id in sorted(heads):
        row = heads[profile_id]
        columns = tuple(row)
        if (
            access.write(
                f"INSERT INTO {_HEADS} ("
                + ",".join(columns)
                + ") VALUES ("
                + ",".join(access.bind(name) for name in columns)
                + ")",
                row,
            )
            != 1
        ):
            raise ObjectStoreIntegrityError("Routing Profile head could not be reconstructed.")
    if (
        access.write(
            f"INSERT INTO {_GLOBAL} (singleton,last_event_id,last_sequence) VALUES (1,"
            + access.bind("event_id")
            + ","
            + access.bind("sequence")
            + ")",
            {"event_id": last_event_id, "sequence": last_sequence},
        )
        != 1
    ):
        raise ObjectStoreIntegrityError("Routing Profile frontier could not be reconstructed.")


def _run(connection, *, dialect, require_custody, rebuild):
    if require_custody is not None:
        require_custody()
    fields, transactions = components(connection, dialect)
    access = RoutingAccess(connection, dialect)
    complete = _marker(access)
    if complete and not rebuild:
        if require_custody is not None:
            require_custody()
        return
    with transactions.transaction():
        if require_custody is not None:
            require_custody()
        complete = _marker(access)
        if complete and not rebuild:
            return
        if complete:
            _set_marker(access, 1, 0)
        heads, last_event_id, last_sequence = _audit(access, fields, require_custody)
        _replace_rows(access, heads, last_event_id, last_sequence)
        _set_marker(access, 0, 1)
        if require_custody is not None:
            require_custody()


def complete_projection(connection, *, dialect, require_custody=None):
    """Complete an incomplete migration projection after a full canonical audit."""
    _run(connection, dialect=dialect, require_custody=require_custody, rebuild=False)


def rebuild_projection(connection, *, dialect, require_custody=None):
    """Explicitly audit canonical/root agreement and reconstruct only derived coordinates."""
    _run(connection, dialect=dialect, require_custody=require_custody, rebuild=True)
