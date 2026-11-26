"""SQLite lifecycle projection for durable local Shell browser bindings."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryReader
from branespace.data_layer.sqlite.runtime.initialization import require_core_store_identity
from branespace.data_layer.sqlite.runtime.provider_selection import (
    require_current_session_admission,
    require_selected_revision,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.data_layer.sqlite.transactions.resources import ordinary_connection
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.http_command_authority import replay_browser_binding_events
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.governance.browser_bindings import (
    BindingConflictError,
    BindingNotFoundError,
    BindingProjectionError,
    BindingQuotaExceededError,
    BindingStoreError,
    LocalShellBrowserBindingMutation,
    canonical_binding_is_active,
)

from .records import (
    BINDING_BRANE_TYPE,
    BINDING_EVENT_SOURCE,
    BINDING_REGISTERED_EVENT_TYPE,
    BINDING_REVOKED_EVENT_TYPE,
    LocalShellBrowserBinding,
    LocalShellBrowserBindingRegistration,
    LocalShellBrowserBindingRevocation,
    LocalShellBrowserBindingValidationError,
    binding_from_row,
    registration_payload,
    revocation_payload,
)

_COLUMNS = """
    binding_id, binding_brane_id, installation_id, actor_id, shell_origin,
    credential_schema, public_spki_base64url, registration_request_id,
    registration_grant_id, registered_event_id, registered_at,
    lifecycle_state, latest_lifecycle_event_id, revocation_request_id,
    revoked_event_id, revocation_reason_code, revoked_at, last_used_at
"""


class SQLiteLocalShellBrowserBindingStore:
    def __init__(
        self,
        database_file: Path,
        *,
        expected_identity=None,
        expected_revision=None,
        expected_history=None,
        connection_owner=None,
    ) -> None:
        if not isinstance(database_file, Path):
            raise TypeError("database_file must be a Path.")
        # A composed facet keeps the owner's exact selected path. Physical
        # resolution and inode checks belong to that owner's fresh checkout.
        self._database_file = (
            database_file if connection_owner is not None else database_file.expanduser().resolve()
        )
        self._expected_identity = expected_identity
        self._expected_revision = expected_revision
        self._expected_history = expected_history
        self._connection_owner = connection_owner

    @contextmanager
    def _session(self, *, readonly=False):
        retirement = []
        try:
            with ordinary_connection(
                self._database_file,
                owner=self._connection_owner,
                readonly=readonly,
                retirement=retirement,
                expected_identity=self._expected_identity,
                expected_revision=self._expected_revision,
                expected_history=self._expected_history,
            ) as connection:
                transactions = SQLiteUnitOfWork(connection)
                retirement.append(transactions)
                with sqlite_read_snapshot(connection) if readonly else transactions.transaction():
                    current_read = readonly and self._expected_revision is not None
                    if current_read:
                        history = require_current_session_admission(
                            connection,
                            expected_identity=self._expected_identity,
                            expected_revision=self._expected_revision,
                            expected_history=self._expected_history,
                            transactions=transactions,
                        )
                    elif self._expected_identity is not None:
                        require_core_store_identity(connection, self._expected_identity)
                    if not current_read and self._expected_revision is not None:
                        require_selected_revision(
                            connection,
                            self._expected_revision,
                            expected_history=self._expected_history,
                        )
                    cutoff = (history.transition_sequence or 0) if current_read else 0
                    if not current_read and any(
                        value is not None
                        for value in (
                            self._expected_identity,
                            self._expected_revision,
                            self._expected_history,
                        )
                    ):
                        history = SQLiteHistoryReader(connection, transactions).require_current(
                            self._expected_history
                        )
                        cutoff = history.transition_sequence or 0
                    yield connection, cutoff
        except sqlite3.Error, ValueError, CoreStorageUnavailable:
            raise BindingStoreError("browser-binding persistence is unavailable.") from None

    def get(self, binding_id: str) -> LocalShellBrowserBinding | None:
        with self._session(readonly=True) as (connection, cutoff):
            return _verified_binding_by_column(connection, "binding_id", binding_id, cutoff=cutoff)

    def get_by_registration_request(
        self, registration_request_id: str
    ) -> LocalShellBrowserBinding | None:
        with self._session(readonly=True) as (connection, cutoff):
            return _verified_binding_by_column(
                connection, "registration_request_id", registration_request_id, cutoff=cutoff
            )

    is_active = canonical_binding_is_active

    def list_for_installation(
        self, installation_id: str, *, limit: int = 16
    ) -> tuple[LocalShellBrowserBinding, ...]:
        if type(limit) is not int or not 1 <= limit <= 16:
            raise ValueError("binding inventory limit is invalid.")
        with self._session(readonly=True) as (connection, cutoff):
            return _inventory(connection, installation_id, limit, cutoff=cutoff)

    def register(
        self,
        registration: LocalShellBrowserBindingRegistration,
        *,
        active_binding_limit: int,
    ) -> LocalShellBrowserBindingMutation:
        if type(registration) is not LocalShellBrowserBindingRegistration:
            raise TypeError("registration must be exact.")
        if type(active_binding_limit) is not int or not 1 <= active_binding_limit <= 1024:
            raise ValueError("active binding limit is invalid.")
        try:
            with self._session() as (connection, cutoff):
                existing = _registration_collision(connection, registration)
                if existing is not None:
                    current = _verified_binding_by_column(
                        connection, "binding_id", existing.binding_id, cutoff=cutoff
                    )
                    if current is not None and _same_registration(existing, registration):
                        return LocalShellBrowserBindingMutation(existing, created=False)
                    raise BindingConflictError("browser-binding registration conflicts.")
                active_count = _active_bindings(
                    connection, registration.installation_id, maximum=1024, cutoff=cutoff
                )
                if active_count >= active_binding_limit:
                    raise BindingQuotaExceededError("active browser-binding quota exceeded.")
                event = SQLiteEventStore(connection).append(
                    event_type=BINDING_REGISTERED_EVENT_TYPE,
                    actor_id=registration.actor_id,
                    source=BINDING_EVENT_SOURCE,
                    payload=registration_payload(registration),
                )
                SQLiteBraneStore(connection).create_brane(
                    brane_id=registration.binding_brane_id,
                    brane_type=BINDING_BRANE_TYPE,
                    source_event_id=event.id,
                )
                _insert_registration(connection, registration, event.id, event.created_at)
                binding = _require_binding(connection, registration.binding_id)
                return LocalShellBrowserBindingMutation(binding=binding, created=True)
        except BindingStoreError:
            raise
        except (sqlite3.Error, LocalShellBrowserBindingValidationError) as exc:
            raise BindingStoreError("browser-binding registration is unavailable.") from exc

    def revoke(
        self, revocation: LocalShellBrowserBindingRevocation
    ) -> LocalShellBrowserBindingMutation:
        if type(revocation) is not LocalShellBrowserBindingRevocation:
            raise TypeError("revocation must be exact.")
        try:
            with self._session() as (connection, cutoff):
                binding = _verified_binding_by_column(
                    connection, "binding_id", revocation.binding_id, cutoff=cutoff
                )
                if binding is None:
                    raise BindingNotFoundError("browser binding was not found.")
                if not binding.active:
                    if (
                        binding.revocation_request_id == revocation.revocation_request_id
                        and binding.revocation_reason_code == revocation.reason_code
                    ):
                        return LocalShellBrowserBindingMutation(binding, created=False)
                    raise BindingConflictError("browser-binding revocation conflicts.")
                event = SQLiteEventStore(connection).append(
                    event_type=BINDING_REVOKED_EVENT_TYPE,
                    actor_id=binding.actor_id,
                    source=BINDING_EVENT_SOURCE,
                    payload=revocation_payload(
                        revocation,
                        binding_brane_id=binding.binding_brane_id,
                        prior_lifecycle_event_id=binding.latest_lifecycle_event_id,
                    ),
                )
                result = connection.execute(
                    """
                    UPDATE local_shell_browser_bindings
                    SET lifecycle_state = 'revoked',
                        latest_lifecycle_event_id = ?,
                        revocation_request_id = ?,
                        revoked_event_id = ?,
                        revocation_reason_code = ?,
                        revoked_at = ?
                    WHERE binding_id = ? AND lifecycle_state = 'active'
                        AND latest_lifecycle_event_id = ?
                    """,
                    (
                        event.id,
                        revocation.revocation_request_id,
                        event.id,
                        revocation.reason_code,
                        event.created_at,
                        revocation.binding_id,
                        binding.latest_lifecycle_event_id,
                    ),
                )
                if result.rowcount != 1:
                    raise BindingConflictError("browser-binding revocation lost its race.")
                updated = _require_binding(connection, revocation.binding_id)
                if updated.active:
                    raise BindingConflictError("browser-binding revocation lost its race.")
                return LocalShellBrowserBindingMutation(updated, created=True)
        except BindingStoreError:
            raise
        except (sqlite3.Error, LocalShellBrowserBindingValidationError) as exc:
            raise BindingStoreError("browser-binding revocation is unavailable.") from exc

    def record_last_used(self, *, binding_id: str) -> None:
        try:
            with self._session() as (connection, cutoff):
                if (
                    _verified_binding_by_column(connection, "binding_id", binding_id, cutoff=cutoff)
                    is None
                ):
                    return
                connection.execute(
                    "UPDATE local_shell_browser_bindings SET last_used_at = ? "
                    "WHERE binding_id = ? AND lifecycle_state = 'active'",
                    (_current_event_timestamp(), binding_id),
                )
        except BindingStoreError:
            # Observational freshness can never decide authentication.
            return

    def rebuild_projection(self) -> int:
        try:
            with self._session() as (connection, _cutoff):
                rebuilt = _canonical_bindings(connection)
                connection.execute("DELETE FROM local_shell_browser_bindings")
                for binding in rebuilt.values():
                    _insert_rebuilt(connection, binding)
                rows = connection.execute(
                    "SELECT COUNT(*) FROM local_shell_browser_bindings"
                ).fetchone()[0]
                if (
                    rows != len(rebuilt)
                    or connection.execute(
                        "PRAGMA foreign_key_check(local_shell_browser_bindings)"
                    ).fetchall()
                ):
                    raise BindingProjectionError("browser-binding projection check failed.")
                _verified_bindings(connection)
                return len(rebuilt)
        except BindingStoreError:
            raise
        except (sqlite3.Error, ValueError, LocalShellBrowserBindingValidationError) as exc:
            raise BindingProjectionError(
                "browser-binding projection could not be rebuilt."
            ) from exc


def _registered_candidates(connection, column, value):
    if column not in {
        "binding_id",
        "binding_brane_id",
        "registration_request_id",
        "registration_grant_id",
    }:
        raise ValueError("binding lookup column is unsupported.")
    rows = connection.execute(
        "SELECT * FROM events WHERE event_type = ? "
        f"AND json_extract(payload_json, '$.{column}') = ? ORDER BY sequence LIMIT 2",
        (BINDING_REGISTERED_EVENT_TYPE, value),
    ).fetchall()
    return tuple(event_from_row(row) for row in rows)


def _verified_binding_by_column(connection, column, value, *, cutoff=0):
    projected = _binding_by_column(connection, column, value)
    facts = _registered_candidates(connection, column, value)
    if not facts and projected is None:
        return None
    if len(facts) != 1:
        raise BindingProjectionError("browser-binding registration provenance is ambiguous.")
    binding_id = facts[0].payload.get("binding_id")
    if type(binding_id) is not str:
        raise BindingProjectionError("browser-binding registration identity is invalid.")
    for identity_column in (
        "binding_id",
        "binding_brane_id",
        "registration_request_id",
        "registration_grant_id",
    ):
        identity_value = facts[0].payload.get(identity_column)
        if type(identity_value) is not str:
            raise BindingProjectionError("browser-binding registration identity is invalid.")
        canonical = (
            facts
            if (identity_column, identity_value) == (column, value)
            else _registered_candidates(connection, identity_column, identity_value)
        )
        if len(canonical) != 1 or canonical[0] != facts[0]:
            raise BindingProjectionError("browser-binding registration provenance is ambiguous.")
    revoked = connection.execute(
        "SELECT * FROM events WHERE event_type = ? "
        "AND json_extract(payload_json, '$.binding_id') = ? ORDER BY sequence LIMIT 2",
        (BINDING_REVOKED_EVENT_TYPE, binding_id),
    ).fetchall()
    if len(revoked) > 1:
        raise BindingProjectionError("browser-binding revocation provenance is ambiguous.")
    if revoked:
        revocation = event_from_row(revoked[0])
        request_id = revocation.payload.get("revocation_request_id")
        if type(request_id) is not str:
            raise BindingProjectionError("browser-binding revocation identity is invalid.")
        matching = connection.execute(
            "SELECT id FROM events WHERE event_type = ? "
            "AND json_extract(payload_json, '$.revocation_request_id') = ? LIMIT 2",
            (BINDING_REVOKED_EVENT_TYPE, request_id),
        ).fetchall()
        if len(matching) != 1 or matching[0]["id"] != revocation.id:
            raise BindingProjectionError("browser-binding revocation provenance is ambiguous.")
    events = facts + tuple(event_from_row(row) for row in revoked)
    brane_id = facts[0].payload.get("binding_brane_id")
    brane = SQLiteBraneStore(connection).get_brane(brane_id) if type(brane_id) is str else None
    try:
        canonical = replay_browser_binding_events(
            events, {} if brane is None else {brane.id: brane}
        )
    except ValueError, TypeError, KeyError:
        raise BindingProjectionError("browser-binding canonical history is invalid.") from None
    binding = (
        projected
        if (column, value) == ("binding_id", binding_id)
        else _binding_by_column(connection, "binding_id", binding_id)
    )
    if (
        binding is None
        or projected != binding
        or replace(binding, last_used_at=None) != canonical.get(binding_id)
    ):
        raise BindingProjectionError("browser-binding projection contradicts canonical history.")
    return binding if facts[0].sequence > cutoff else None


def _registration_collision(connection, value):
    identities = (
        "binding_id",
        "binding_brane_id",
        "registration_request_id",
        "registration_grant_id",
    )
    parameters = tuple(getattr(value, name) for name in identities)
    projected = connection.execute(
        "SELECT binding_id FROM local_shell_browser_bindings WHERE "
        + " OR ".join(name + " = ?" for name in identities)
        + " LIMIT 5",
        parameters,
    ).fetchall()
    facts = connection.execute(
        "SELECT * FROM events WHERE event_type = ? AND ("
        + " OR ".join("json_extract(payload_json, '$." + name + "') = ?" for name in identities)
        + ") ORDER BY sequence LIMIT 5",
        (BINDING_REGISTERED_EVENT_TYPE, *parameters),
    ).fetchall()
    ids = {row["binding_id"] for row in projected}
    for row in facts:
        binding_id = event_from_row(row).payload.get("binding_id")
        if type(binding_id) is not str:
            raise BindingProjectionError("browser-binding registration identity is invalid.")
        ids.add(binding_id)
    if len(facts) > 4 or len(projected) > 4:
        raise BindingProjectionError("browser-binding registration provenance is ambiguous.")
    bindings = tuple(_verified_binding_by_column(connection, "binding_id", key) for key in ids)
    if any(binding is None for binding in bindings):
        raise BindingProjectionError("browser-binding registration projection is missing.")
    if len(bindings) > 1:
        raise BindingConflictError("browser-binding registration conflicts.")
    return bindings[0] if bindings else None


_CANONICAL_REVOKED = """EXISTS (
    SELECT 1 FROM events v WHERE v.event_type = 'kernel.local_shell_browser_binding.revoked.v1'
    AND json_extract(v.payload_json, '$.binding_id') = json_extract(r.payload_json, '$.binding_id')
)"""


def _active_bindings(connection, installation_id, *, maximum, cutoff=0):
    # Candidate selection uses canonical lifecycle heads, including missing rows.
    canonical = connection.execute(
        "SELECT json_extract(r.payload_json, '$.binding_id') AS binding_id FROM events r "
        "WHERE r.event_type = ? AND json_extract(r.payload_json, '$.installation_id') = ? "
        "AND r.sequence > ? AND NOT " + _CANONICAL_REVOKED + " LIMIT ?",
        (BINDING_REGISTERED_EVENT_TYPE, installation_id, cutoff, maximum + 1),
    ).fetchall()
    projected = connection.execute(
        "SELECT b.binding_id FROM local_shell_browser_bindings b "
        "LEFT JOIN events r ON r.id = b.registered_event_id "
        "WHERE b.installation_id = ? AND b.lifecycle_state = 'active' "
        "AND (r.sequence > ? OR r.sequence IS NULL) LIMIT ?",
        (installation_id, cutoff, maximum + 1),
    ).fetchall()
    if len(canonical) > maximum or len(projected) > maximum:
        raise BindingStoreError("active browser-binding projection exceeds its closed limit.")
    canonical_ids = tuple(row["binding_id"] for row in canonical)
    projected_ids = tuple(row["binding_id"] for row in projected)
    if len(set(canonical_ids)) != len(canonical_ids) or set(canonical_ids) != set(projected_ids):
        raise BindingProjectionError(
            "active browser-binding projection contradicts canonical history."
        )
    for binding_id in canonical_ids:
        binding = _verified_binding_by_column(connection, "binding_id", binding_id)
        if binding is None or not binding.active or binding.installation_id != installation_id:
            raise BindingProjectionError("active browser-binding provenance is invalid.")
    return len(canonical_ids)


def _inventory(connection, installation_id, limit, *, cutoff=0):
    _active_bindings(connection, installation_id, maximum=1024, cutoff=cutoff)
    canonical = connection.execute(
        "SELECT json_extract(r.payload_json, '$.binding_id') AS binding_id FROM events r "
        "WHERE r.event_type = ? AND json_extract(r.payload_json, '$.installation_id') = ? "
        "AND r.sequence > ? "
        "ORDER BY " + _CANONICAL_REVOKED + " ASC, r.created_at DESC, binding_id LIMIT ?",
        (BINDING_REGISTERED_EVENT_TYPE, installation_id, cutoff, limit),
    ).fetchall()
    projected = connection.execute(
        "SELECT b.binding_id FROM local_shell_browser_bindings b "
        "LEFT JOIN events r ON r.id = b.registered_event_id "
        "WHERE b.installation_id = ? AND (r.sequence > ? OR r.sequence IS NULL) "
        "ORDER BY (b.lifecycle_state = 'active') DESC, b.registered_at DESC, b.binding_id LIMIT ?",
        (installation_id, cutoff, limit),
    ).fetchall()
    canonical_ids = tuple(row["binding_id"] for row in canonical)
    projected_ids = tuple(row["binding_id"] for row in projected)
    if len(set(canonical_ids)) != len(canonical_ids) or canonical_ids != projected_ids:
        raise BindingProjectionError("browser-binding inventory contradicts canonical history.")
    bindings = tuple(
        _verified_binding_by_column(connection, "binding_id", key) for key in canonical_ids
    )
    if any(binding is None or binding.installation_id != installation_id for binding in bindings):
        raise BindingProjectionError("browser-binding inventory provenance is invalid.")
    return bindings


def _same_registration(
    binding: LocalShellBrowserBinding,
    value: LocalShellBrowserBindingRegistration,
) -> bool:
    return (
        binding.binding_id == value.binding_id
        and binding.binding_brane_id == value.binding_brane_id
        and binding.installation_id == value.installation_id
        and binding.actor_id == value.actor_id
        and binding.shell_origin == value.shell_origin
        and binding.credential_schema == value.credential_schema
        and binding.public_spki_base64url == value.public_spki_base64url
        and binding.registration_request_id == value.registration_request_id
        and binding.registration_grant_id == value.registration_grant_id
    )


def _insert_registration(
    connection: sqlite3.Connection,
    value: LocalShellBrowserBindingRegistration,
    event_id: str,
    registered_at: str,
) -> None:
    connection.execute(
        """
        INSERT INTO local_shell_browser_bindings (
            binding_id, binding_brane_id, installation_id, actor_id, shell_origin,
            credential_schema, public_spki_base64url, registration_request_id,
            registration_grant_id, registered_event_id, registered_at,
            lifecycle_state, latest_lifecycle_event_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)
        """,
        (
            value.binding_id,
            value.binding_brane_id,
            value.installation_id,
            value.actor_id,
            value.shell_origin,
            value.credential_schema,
            value.public_spki_base64url,
            value.registration_request_id,
            value.registration_grant_id,
            event_id,
            registered_at,
            event_id,
        ),
    )


def _binding_by_column(
    connection: sqlite3.Connection, column: str, value: str
) -> LocalShellBrowserBinding | None:
    if column not in {"binding_id", "registration_request_id"}:
        raise ValueError("binding lookup column is unsupported.")
    row = connection.execute(
        f"SELECT {_COLUMNS} FROM local_shell_browser_bindings WHERE {column} = ?",
        (value,),
    ).fetchone()
    return None if row is None else _binding(row)


def _require_binding(connection: sqlite3.Connection, binding_id: str) -> LocalShellBrowserBinding:
    binding = _verified_binding_by_column(connection, "binding_id", binding_id)
    if binding is None:
        raise BindingStoreError("browser-binding projection write was not confirmed.")
    return binding


def _binding(row: sqlite3.Row) -> LocalShellBrowserBinding:
    return binding_from_row(row)


def _canonical_bindings(connection):
    from branespace.kernel.domain.governance.http_command_authority import (
        replay_browser_binding_events,
    )

    events = SQLiteEventStore(connection).list_events_by_type(
        event_types=(BINDING_REGISTERED_EVENT_TYPE, BINDING_REVOKED_EVENT_TYPE)
    )
    branes = {}
    for event in events:
        brane_id = event.payload.get("binding_brane_id")
        if type(brane_id) is str:
            brane = SQLiteBraneStore(connection).get_brane(brane_id)
            if brane is not None:
                branes[brane_id] = brane
    try:
        return replay_browser_binding_events(events, branes)
    except ValueError, TypeError, KeyError:
        raise BindingProjectionError("browser-binding canonical history is invalid.") from None


def _verified_bindings(connection):
    canonical = _canonical_bindings(connection)
    rows = connection.execute(f"SELECT {_COLUMNS} FROM local_shell_browser_bindings").fetchall()
    projected = {row["binding_id"]: _binding(row) for row in rows}
    if {key: replace(value, last_used_at=None) for key, value in projected.items()} != canonical:
        raise BindingProjectionError("browser-binding projection contradicts canonical history.")
    return projected


def _insert_rebuilt(connection: sqlite3.Connection, binding: LocalShellBrowserBinding) -> None:
    connection.execute(
        f"INSERT INTO local_shell_browser_bindings ({_COLUMNS}) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)",
        (
            binding.binding_id,
            binding.binding_brane_id,
            binding.installation_id,
            binding.actor_id,
            binding.shell_origin,
            binding.credential_schema,
            binding.public_spki_base64url,
            binding.registration_request_id,
            binding.registration_grant_id,
            binding.registered_event_id,
            binding.registered_at,
            binding.lifecycle_state,
            binding.latest_lifecycle_event_id,
            binding.revocation_request_id,
            binding.revoked_event_id,
            binding.revocation_reason_code,
            binding.revoked_at,
        ),
    )


def _current_event_timestamp() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:23] + "Z"


__all__ = (
    "BindingConflictError",
    "BindingNotFoundError",
    "BindingProjectionError",
    "BindingQuotaExceededError",
    "BindingStoreError",
    "LocalShellBrowserBindingMutation",
    "SQLiteLocalShellBrowserBindingStore",
)
