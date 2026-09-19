"""SQLite lifecycle projection for durable local Shell browser bindings."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import connect_existing_database
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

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


class BindingStoreError(RuntimeError):
    """Raised when browser-binding durable state cannot be established safely."""


class BindingConflictError(BindingStoreError):
    """A durable idempotency or lifecycle identity was reused incompatibly."""


class BindingQuotaExceededError(BindingStoreError):
    """The transactionally enforced active-binding quota was reached."""


class BindingNotFoundError(BindingStoreError):
    """The target binding does not exist."""


class BindingProjectionError(BindingStoreError):
    """Canonical binding events cannot rebuild one valid projection."""


@dataclass(frozen=True, slots=True)
class LocalShellBrowserBindingMutation:
    binding: LocalShellBrowserBinding
    created: bool


class SQLiteLocalShellBrowserBindingStore:
    def __init__(self, database_file: Path) -> None:
        if not isinstance(database_file, Path):
            raise TypeError("database_file must be a Path.")
        self._database_file = database_file.expanduser().resolve()

    def get(self, binding_id: str) -> LocalShellBrowserBinding | None:
        with closing(connect_existing_database(self._database_file)) as connection:
            return _binding_by_column(connection, "binding_id", binding_id)

    def get_by_registration_request(
        self, registration_request_id: str
    ) -> LocalShellBrowserBinding | None:
        with closing(connect_existing_database(self._database_file)) as connection:
            return _binding_by_column(
                connection, "registration_request_id", registration_request_id
            )

    def is_active(self, binding_id: str, *, installation_id: str, shell_origin: str) -> bool:
        binding = self.get(binding_id)
        return (
            binding is not None
            and binding.active
            and binding.installation_id == installation_id
            and binding.shell_origin == shell_origin
        )

    def list_for_installation(
        self, installation_id: str, *, limit: int = 16
    ) -> tuple[LocalShellBrowserBinding, ...]:
        if type(limit) is not int or not 1 <= limit <= 16:
            raise ValueError("binding inventory limit is invalid.")
        with closing(connect_existing_database(self._database_file)) as connection:
            active_count = connection.execute(
                "SELECT COUNT(*) FROM local_shell_browser_bindings "
                "WHERE installation_id = ? AND lifecycle_state = 'active'",
                (installation_id,),
            ).fetchone()[0]
            if active_count > 16:
                raise BindingStoreError(
                    "active browser-binding projection exceeds its closed limit."
                )
            rows = connection.execute(
                f"SELECT {_COLUMNS} FROM local_shell_browser_bindings "
                "WHERE installation_id = ? "
                "ORDER BY (lifecycle_state = 'active') DESC, registered_at DESC, "
                "binding_id LIMIT ?",
                (installation_id, limit),
            ).fetchall()
        return tuple(_binding(row) for row in rows)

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
            with closing(connect_existing_database(self._database_file)) as connection:
                unit_of_work = SQLiteUnitOfWork(connection)
                with unit_of_work.transaction():
                    existing = _registration_collision(connection, registration)
                    if existing is not None:
                        if _same_registration(existing, registration):
                            return LocalShellBrowserBindingMutation(existing, created=False)
                        raise BindingConflictError("browser-binding registration conflicts.")
                    active_count = connection.execute(
                        "SELECT COUNT(*) FROM local_shell_browser_bindings "
                        "WHERE installation_id = ? AND lifecycle_state = 'active'",
                        (registration.installation_id,),
                    ).fetchone()[0]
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
            with closing(connect_existing_database(self._database_file)) as connection:
                unit_of_work = SQLiteUnitOfWork(connection)
                with unit_of_work.transaction():
                    binding = _binding_by_column(connection, "binding_id", revocation.binding_id)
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
                    connection.execute(
                        """
                        UPDATE local_shell_browser_bindings
                        SET lifecycle_state = 'revoked',
                            latest_lifecycle_event_id = ?,
                            revocation_request_id = ?,
                            revoked_event_id = ?,
                            revocation_reason_code = ?,
                            revoked_at = ?
                        WHERE binding_id = ? AND lifecycle_state = 'active'
                        """,
                        (
                            event.id,
                            revocation.revocation_request_id,
                            event.id,
                            revocation.reason_code,
                            event.created_at,
                            revocation.binding_id,
                        ),
                    )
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
            with closing(connect_existing_database(self._database_file)) as connection:
                connection.execute(
                    "UPDATE local_shell_browser_bindings SET last_used_at = ? "
                    "WHERE binding_id = ? AND lifecycle_state = 'active'",
                    (_current_event_timestamp(), binding_id),
                )
        except sqlite3.Error:
            # Observational freshness can never decide authentication.
            return

    def rebuild_projection(self) -> int:
        try:
            with closing(connect_existing_database(self._database_file)) as connection:
                unit_of_work = SQLiteUnitOfWork(connection)
                with unit_of_work.transaction():
                    events = connection.execute(
                        "SELECT sequence, id, event_type, actor_id, source, payload_json, "
                        "created_at FROM events WHERE event_type IN (?, ?) ORDER BY sequence",
                        (BINDING_REGISTERED_EVENT_TYPE, BINDING_REVOKED_EVENT_TYPE),
                    ).fetchall()
                    rebuilt = _replay_events(connection, events)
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
                return len(rebuilt)
        except BindingStoreError:
            raise
        except (sqlite3.Error, ValueError, LocalShellBrowserBindingValidationError) as exc:
            raise BindingProjectionError(
                "browser-binding projection could not be rebuilt."
            ) from exc


def _registration_collision(
    connection: sqlite3.Connection,
    value: LocalShellBrowserBindingRegistration,
) -> LocalShellBrowserBinding | None:
    row = connection.execute(
        f"SELECT {_COLUMNS} FROM local_shell_browser_bindings "
        "WHERE binding_id = ? OR binding_brane_id = ? OR registration_request_id = ? "
        "OR registration_grant_id = ? LIMIT 1",
        (
            value.binding_id,
            value.binding_brane_id,
            value.registration_request_id,
            value.registration_grant_id,
        ),
    ).fetchone()
    return None if row is None else _binding(row)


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
    binding = _binding_by_column(connection, "binding_id", binding_id)
    if binding is None:
        raise BindingStoreError("browser-binding projection write was not confirmed.")
    return binding


def _binding(row: sqlite3.Row) -> LocalShellBrowserBinding:
    return binding_from_row(row)


def _replay_events(
    connection: sqlite3.Connection, events: list[sqlite3.Row]
) -> dict[str, LocalShellBrowserBinding]:
    import json

    rebuilt: dict[str, LocalShellBrowserBinding] = {}
    for event in events:
        if event["source"] != BINDING_EVENT_SOURCE:
            raise BindingProjectionError("browser-binding event source is invalid.")
        payload = json.loads(event["payload_json"])
        if event["event_type"] == BINDING_REGISTERED_EVENT_TYPE:
            expected = {
                "schema_version",
                "binding_id",
                "binding_brane_id",
                "installation_id",
                "actor_id",
                "shell_origin",
                "credential_schema",
                "public_spki_base64url",
                "registration_request_id",
                "registration_grant_id",
            }
            if (
                type(payload) is not dict
                or set(payload) != expected
                or payload["schema_version"] != 1
            ):
                raise BindingProjectionError("browser-binding registration event is invalid.")
            registration = LocalShellBrowserBindingRegistration(
                **{key: payload[key] for key in expected if key != "schema_version"}
            )
            if registration.binding_id in rebuilt:
                raise BindingProjectionError("browser binding was registered twice.")
            brane = connection.execute(
                "SELECT brane_type, source_event_id FROM branes WHERE id = ?",
                (registration.binding_brane_id,),
            ).fetchone()
            if (
                brane is None
                or brane["brane_type"] != BINDING_BRANE_TYPE
                or brane["source_event_id"] != event["id"]
                or event["actor_id"] != registration.actor_id
            ):
                raise BindingProjectionError("browser-binding brane is invalid.")
            rebuilt[registration.binding_id] = LocalShellBrowserBinding(
                **asdict(registration),
                registered_event_id=event["id"],
                registered_at=event["created_at"],
                lifecycle_state="active",
                latest_lifecycle_event_id=event["id"],
                revocation_request_id=None,
                revoked_event_id=None,
                revocation_reason_code=None,
                revoked_at=None,
                last_used_at=None,
            )
            continue
        expected = {
            "schema_version",
            "binding_id",
            "binding_brane_id",
            "prior_lifecycle_event_id",
            "revocation_request_id",
            "reason_code",
        }
        if type(payload) is not dict or set(payload) != expected or payload["schema_version"] != 1:
            raise BindingProjectionError("browser-binding revocation event is invalid.")
        current = rebuilt.get(payload["binding_id"])
        revocation = LocalShellBrowserBindingRevocation(
            binding_id=payload["binding_id"],
            revocation_request_id=payload["revocation_request_id"],
            reason_code=payload["reason_code"],
        )
        if (
            current is None
            or not current.active
            or payload["binding_brane_id"] != current.binding_brane_id
            or payload["prior_lifecycle_event_id"] != current.latest_lifecycle_event_id
            or event["actor_id"] != current.actor_id
        ):
            raise BindingProjectionError("browser-binding revocation transition is invalid.")
        rebuilt[current.binding_id] = LocalShellBrowserBinding(
            binding_id=current.binding_id,
            binding_brane_id=current.binding_brane_id,
            installation_id=current.installation_id,
            actor_id=current.actor_id,
            shell_origin=current.shell_origin,
            credential_schema=current.credential_schema,
            public_spki_base64url=current.public_spki_base64url,
            registration_request_id=current.registration_request_id,
            registration_grant_id=current.registration_grant_id,
            registered_event_id=current.registered_event_id,
            registered_at=current.registered_at,
            lifecycle_state="revoked",
            latest_lifecycle_event_id=event["id"],
            revocation_request_id=revocation.revocation_request_id,
            revoked_event_id=event["id"],
            revocation_reason_code=revocation.reason_code,
            revoked_at=event["created_at"],
            last_used_at=None,
        )
    return rebuilt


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
