"""Native SQLServer local Shell binding lifecycle with method-owned sessions."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from uuid import RFC_4122, UUID

from pyodbc import Connection, Error

from branespace.data_layer.sqlserver.database.connection import (
    SQLServerCleanupReceipt,
    SQLServerDestination,
)
from branespace.data_layer.sqlserver.database.event_queries import identity_key, identity_match
from branespace.data_layer.sqlserver.database.statements import (
    execute as native_execute,
)
from branespace.data_layer.sqlserver.database.statements import (
    numbered_bindings as native_bindings,
)
from branespace.data_layer.sqlserver.database.statements import (
    row as native_row,
)
from branespace.data_layer.sqlserver.database.statements import (
    rows as native_rows,
)
from branespace.data_layer.sqlserver.runtime.provider_selection import (
    require_current_session_admission,
    require_session_admission,
)
from branespace.data_layer.sqlserver.substrate.branes import SQLServerBraneStore
from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore
from branespace.data_layer.sqlserver.substrate.events import _event as event_from_row
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.kernel.domain.governance.http_command_authority import (
    BINDING_BRANE_TYPE,
    BINDING_EVENT_SOURCE,
    BINDING_REGISTERED_EVENT_TYPE,
    BINDING_REVOKED_EVENT_TYPE,
    LocalShellBrowserBinding,
    LocalShellBrowserBindingRegistration,
    LocalShellBrowserBindingRevocation,
    LocalShellBrowserBindingValidationError,
    registration_payload,
    replay_browser_binding_events,
    revocation_payload,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.governance.browser_bindings import (
    BindingConflictError,
    BindingNotFoundError,
    BindingProjectionError,
    BindingQuotaExceededError,
    BindingStoreError,
    LocalShellBrowserBindingMutation,
    canonical_binding_is_active,
)

_COLUMNS = (
    "\n    binding_id, binding_brane_id, installation_id, actor_id, "
    "shell_origin,\n    credential_schema, public_spki_base64url, "
    "registration_request_id,\n    registration_grant_id, registered_event_id, "
    "registered_at,\n    lifecycle_state, latest_lifecycle_event_id, "
    "revocation_request_id,\n    revoked_event_id, revocation_reason_code, "
    "revoked_at, last_used_at\n"
)


class SQLServerLocalShellBrowserBindingStore:
    def __init__(
        self,
        destination: SQLServerDestination,
        expected_store_id: str,
        *,
        connections,
        expected_revision=None,
        expected_history=None,
    ) -> None:
        try:
            identity = UUID(expected_store_id) if type(expected_store_id) is str else None
        except ValueError:
            identity = None
        if identity is None or str(identity) != expected_store_id or identity.variant != RFC_4122:
            raise ValueError("An exact Core store identity is required.")
        self._destination = destination
        self._connections = connections
        self._expected_store_id = expected_store_id
        self._expected_revision = expected_revision
        self._expected_history = expected_history

    @contextmanager
    def _session(self, *, readonly=False):
        try:
            cleanup = SQLServerCleanupReceipt()
            with self._connections.borrow(
                self._destination,
                readonly=readonly,
                expected_revision=self._expected_revision,
                expected_history=self._expected_history,
                cleanup_receipt=cleanup if readonly else None,
            ) as connection:
                transactions = SQLServerUnitOfWork(connection, readonly=readonly)
                with (
                    transactions.read_snapshot()
                    if readonly
                    else transactions.transaction() as scope
                ):
                    admit = (
                        require_current_session_admission
                        if readonly and self._expected_revision is not None
                        else require_session_admission
                    )
                    history = admit(
                        connection,
                        expected_store_id=self._expected_store_id,
                        expected_revision=self._expected_revision,
                        expected_history=self._expected_history,
                        transactions=transactions,
                    )
                    if history.history_id != history.identity.history_id:
                        raise BindingStoreError("Restored browser authority is not admitted.")
                    yield (connection, transactions)
                    if not readonly:
                        transactions.require_active_for_connection(scope, connection=connection)
            if readonly and cleanup.confirmed is not True:
                raise BindingStoreError("Browser-binding read cleanup is unconfirmed.")
        except ValueError, CoreStorageUnavailable, ConversationStorageError:
            raise BindingStoreError("browser-binding persistence is unavailable.") from None

    def get(self, binding_id: str) -> LocalShellBrowserBinding | None:
        with self._session(readonly=True) as (connection, transactions):
            return _verified_binding_by_column(connection, transactions, "binding_id", binding_id)

    def get_by_registration_request(
        self, registration_request_id: str
    ) -> LocalShellBrowserBinding | None:
        with self._session(readonly=True) as (connection, transactions):
            return _verified_binding_by_column(
                connection, transactions, "registration_request_id", registration_request_id
            )

    is_active = canonical_binding_is_active

    def list_for_installation(
        self, installation_id: str, *, limit: int = 16
    ) -> tuple[LocalShellBrowserBinding, ...]:
        if type(limit) is not int or not 1 <= limit <= 16:
            raise ValueError("binding inventory limit is invalid.")
        with self._session(readonly=True) as (connection, transactions):
            return _inventory(connection, transactions, installation_id, limit)

    def register(
        self, registration: LocalShellBrowserBindingRegistration, *, active_binding_limit: int
    ) -> LocalShellBrowserBindingMutation:
        if type(registration) is not LocalShellBrowserBindingRegistration:
            raise TypeError("registration must be exact.")
        if type(active_binding_limit) is not int or not 1 <= active_binding_limit <= 1024:
            raise ValueError("active binding limit is invalid.")
        try:
            with self._session() as (connection, transactions):
                existing = _registration_collision(connection, transactions, registration)
                if existing is not None:
                    if _same_registration(existing, registration):
                        return LocalShellBrowserBindingMutation(existing, created=False)
                    raise BindingConflictError("browser-binding registration conflicts.")
                active_count = _active_bindings(
                    connection, transactions, registration.installation_id, maximum=1024
                )
                if active_count >= active_binding_limit:
                    raise BindingQuotaExceededError("active browser-binding quota exceeded.")
                event = SQLServerEventStore(connection, transactions).append(
                    event_type=BINDING_REGISTERED_EVENT_TYPE,
                    actor_id=registration.actor_id,
                    source=BINDING_EVENT_SOURCE,
                    payload=registration_payload(registration),
                )
                SQLServerBraneStore(connection, transactions).create_brane(
                    brane_id=registration.binding_brane_id,
                    brane_type=BINDING_BRANE_TYPE,
                    source_event_id=event.id,
                )
                _insert_registration(connection, registration, event.id, event.created_at)
                binding = _require_binding(connection, transactions, registration.binding_id)
                return LocalShellBrowserBindingMutation(binding=binding, created=True)
        except BindingStoreError:
            raise
        except (Error, LocalShellBrowserBindingValidationError) as exc:
            raise BindingStoreError("browser-binding registration is unavailable.") from exc

    def revoke(
        self, revocation: LocalShellBrowserBindingRevocation
    ) -> LocalShellBrowserBindingMutation:
        if type(revocation) is not LocalShellBrowserBindingRevocation:
            raise TypeError("revocation must be exact.")
        try:
            with self._session() as (connection, transactions):
                binding = _verified_binding_by_column(
                    connection, transactions, "binding_id", revocation.binding_id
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
                event = SQLServerEventStore(connection, transactions).append(
                    event_type=BINDING_REVOKED_EVENT_TYPE,
                    actor_id=binding.actor_id,
                    source=BINDING_EVENT_SOURCE,
                    payload=revocation_payload(
                        revocation,
                        binding_brane_id=binding.binding_brane_id,
                        prior_lifecycle_event_id=binding.latest_lifecycle_event_id,
                    ),
                )
                result = native_execute(
                    connection,
                    (
                        "\n                    UPDATE local_shell_browser_bindings\n         "
                        "           SET lifecycle_state = 'revoked',\n                      "
                        "  latest_lifecycle_event_id = %(1)s,\n                        "
                        "revocation_request_id = %(2)s,\n                        "
                        "revoked_event_id = %(3)s,\n                        "
                        "revocation_reason_code = %(4)s,\n                        "
                        "revoked_at = %(5)s\n                    WHERE binding_id = %(6)s "
                        "AND lifecycle_state = 'active'\n                        AND "
                        "latest_lifecycle_event_id = %(7)s\n                    "
                    ),
                    native_bindings(
                        (
                            event.id,
                            revocation.revocation_request_id,
                            event.id,
                            revocation.reason_code,
                            event.created_at,
                            revocation.binding_id,
                            binding.latest_lifecycle_event_id,
                        )
                    ),
                )
                if result != 1:
                    raise BindingConflictError("browser-binding revocation lost its race.")
                updated = _require_binding(connection, transactions, revocation.binding_id)
                if updated.active:
                    raise BindingConflictError("browser-binding revocation lost its race.")
                return LocalShellBrowserBindingMutation(updated, created=True)
        except BindingStoreError:
            raise
        except (Error, LocalShellBrowserBindingValidationError) as exc:
            raise BindingStoreError("browser-binding revocation is unavailable.") from exc

    def record_last_used(self, *, binding_id: str) -> None:
        try:
            with self._session() as (connection, transactions):
                _verified_binding_by_column(connection, transactions, "binding_id", binding_id)
                native_execute(
                    connection,
                    (
                        "UPDATE local_shell_browser_bindings SET last_used_at = %(1)s "
                        "WHERE binding_id = %(2)s AND lifecycle_state = 'active'"
                    ),
                    native_bindings((_current_event_timestamp(), binding_id)),
                )
        except BindingStoreError:
            return

    def rebuild_projection(self) -> int:
        try:
            with self._session() as (connection, transactions):
                rebuilt = _canonical_bindings(connection, transactions)
                native_execute(connection, "DELETE FROM local_shell_browser_bindings")
                for binding in rebuilt.values():
                    _insert_rebuilt(connection, binding)
                rows = native_row(
                    connection, "SELECT COUNT(*) AS count FROM local_shell_browser_bindings"
                )["count"]
                if rows != len(rebuilt):
                    raise BindingProjectionError("browser-binding projection check failed.")
                _verified_bindings(connection, transactions)
                return len(rebuilt)
        except BindingStoreError:
            raise
        except (Error, ValueError, LocalShellBrowserBindingValidationError) as exc:
            raise BindingProjectionError(
                "browser-binding projection could not be rebuilt."
            ) from exc


def _registered_candidates(connection, transactions, column, value):
    if column not in {
        "binding_id",
        "binding_brane_id",
        "registration_request_id",
        "registration_grant_id",
    }:
        raise ValueError("binding lookup column is unsupported.")
    rows = native_rows(
        connection,
        (
            f"SELECT * FROM events WHERE event_type=%(1)s AND "
            f"{identity_match(column, '2')}"
            f" ORDER BY sequence OFFSET 0 ROWS FETCH NEXT 2 ROWS ONLY"
        ),
        native_bindings((BINDING_REGISTERED_EVENT_TYPE, value)),
    )
    return tuple(event_from_row(row) for row in rows)


def _verified_binding_by_column(connection, transactions, column, value):
    projected = _binding_by_column(connection, column, value)
    facts = _registered_candidates(connection, transactions, column, value)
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
            else _registered_candidates(connection, transactions, identity_column, identity_value)
        )
        if len(canonical) != 1 or canonical[0] != facts[0]:
            raise BindingProjectionError("browser-binding registration provenance is ambiguous.")
    revoked = native_rows(
        connection,
        (
            f"SELECT * FROM events WHERE event_type=%(1)s AND "
            f"{identity_match('binding_id', '2')}"
            f" ORDER BY sequence OFFSET 0 ROWS FETCH NEXT 2 ROWS ONLY"
        ),
        native_bindings((BINDING_REVOKED_EVENT_TYPE, binding_id)),
    )
    if len(revoked) > 1:
        raise BindingProjectionError("browser-binding revocation provenance is ambiguous.")
    if revoked:
        revocation = event_from_row(revoked[0])
        request_id = revocation.payload.get("revocation_request_id")
        if type(request_id) is not str:
            raise BindingProjectionError("browser-binding revocation identity is invalid.")
        matching = native_rows(
            connection,
            f"SELECT TOP (2) id FROM events WHERE event_type=%(1)s AND {identity_match('revocation_request_id', '2')} ",
            native_bindings((BINDING_REVOKED_EVENT_TYPE, request_id)),
        )
        if len(matching) != 1 or matching[0]["id"] != revocation.id:
            raise BindingProjectionError("browser-binding revocation provenance is ambiguous.")
    events = facts + tuple(event_from_row(row) for row in revoked)
    brane_id = facts[0].payload.get("binding_brane_id")
    brane = (
        SQLServerBraneStore(connection, transactions).get_brane(brane_id)
        if type(brane_id) is str
        else None
    )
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
    return binding


def _registration_collision(connection, transactions, value):
    identities = (
        "binding_id",
        "binding_brane_id",
        "registration_request_id",
        "registration_grant_id",
    )
    parameters = tuple(getattr(value, name) for name in identities)
    projected = native_rows(
        connection,
        (
            f"SELECT TOP (5) binding_id FROM local_shell_browser_bindings WHERE "
            f"{' OR '.join((name + '=%(' + str(i) + ')s' for i, name in enumerate(identities, 1)))}"
            f" "
        ),
        native_bindings(parameters),
    )
    facts = native_rows(
        connection,
        (
            f"SELECT * FROM events WHERE event_type=%(1)s AND ("
            f"{' OR '.join((identity_match(name, str(i)) for i, name in enumerate(identities, 2)))}"
            f") ORDER BY sequence OFFSET 0 ROWS FETCH NEXT 5 ROWS ONLY"
        ),
        native_bindings((BINDING_REGISTERED_EVENT_TYPE, *parameters)),
    )
    ids = {row["binding_id"] for row in projected}
    for row in facts:
        binding_id = event_from_row(row).payload.get("binding_id")
        if type(binding_id) is not str:
            raise BindingProjectionError("browser-binding registration identity is invalid.")
        ids.add(binding_id)
    if len(facts) > 4 or len(projected) > 4:
        raise BindingProjectionError("browser-binding registration provenance is ambiguous.")
    bindings = tuple(
        _verified_binding_by_column(connection, transactions, "binding_id", key) for key in ids
    )
    if any(binding is None for binding in bindings):
        raise BindingProjectionError("browser-binding registration projection is missing.")
    if len(bindings) > 1:
        raise BindingConflictError("browser-binding registration conflicts.")
    return bindings[0] if bindings else None


_CANONICAL_REVOKED = (
    "EXISTS (SELECT 1 FROM events v WHERE v.event_type='kernel.local_shell_browser_binding.revo"
    "ked.v1' AND (CASE WHEN CONVERT(varbinary(max),([__core__].core_json_scalar(v.payload_json,"
    "N'$',N'binding_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),([_"
    "_core__].core_json_scalar(r.payload_json,N'$',N'binding_id',N'1') COLLATE "
    "Latin1_General_100_BIN2_UTF8)) THEN 0 WHEN ([__core__].core_json_scalar(v.payload_json,N'$"
    "',N'binding_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8) IS NULL OR "
    "([__core__].core_json_scalar(r.payload_json,N'$',N'binding_id',N'1') COLLATE "
    "Latin1_General_100_BIN2_UTF8) IS NULL THEN NULL ELSE 1 END)=0)"
)


def _active_bindings(connection, transactions, installation_id, *, maximum):
    canonical = native_rows(
        connection,
        (
            f"SELECT TOP (%(3)s) "
            f"{identity_key('binding_id').replace('payload_json', 'r.payload_json')}"
            f" AS binding_id FROM events r WHERE r.event_type=%(1)s AND "
            f"{identity_match('installation_id', '2').replace('payload_json', 'r.payload_json')}"
            f" AND NOT "
            f"{_CANONICAL_REVOKED}"
            f" "
        ),
        native_bindings((BINDING_REGISTERED_EVENT_TYPE, installation_id, maximum + 1)),
    )
    projected = native_rows(
        connection,
        (
            "SELECT TOP (%(2)s) binding_id FROM local_shell_browser_bindings WHERE "
            "installation_id = %(1)s AND lifecycle_state = 'active' "
        ),
        native_bindings((installation_id, maximum + 1)),
    )
    if len(canonical) > maximum or len(projected) > maximum:
        raise BindingStoreError("active browser-binding projection exceeds its closed limit.")
    canonical_ids = tuple(row["binding_id"] for row in canonical)
    projected_ids = tuple(row["binding_id"] for row in projected)
    if len(set(canonical_ids)) != len(canonical_ids) or set(canonical_ids) != set(projected_ids):
        raise BindingProjectionError(
            "active browser-binding projection contradicts canonical history."
        )
    for binding_id in canonical_ids:
        binding = _verified_binding_by_column(connection, transactions, "binding_id", binding_id)
        if binding is None or not binding.active or binding.installation_id != installation_id:
            raise BindingProjectionError("active browser-binding provenance is invalid.")
    return len(canonical_ids)


def _inventory(connection, transactions, installation_id, limit):
    _active_bindings(connection, transactions, installation_id, maximum=1024)
    binding_key = identity_key("binding_id").replace("payload_json", "r.payload_json")
    canonical = native_rows(
        connection,
        (
            f"SELECT "
            f"{binding_key}"
            f" AS binding_id FROM events r WHERE r.event_type=%(1)s AND "
            f"{identity_match('installation_id', '2').replace('payload_json', 'r.payload_json')}"
            f" ORDER BY CASE WHEN "
            f"{_CANONICAL_REVOKED}"
            f" THEN 1 ELSE 0 END, r.created_at DESC, CASE WHEN {binding_key} IS NULL THEN 1 ELSE 0 "
            f"END,binding_id OFFSET 0 ROWS FETCH NEXT %(3)s ROWS ONLY"
        ),
        native_bindings((BINDING_REGISTERED_EVENT_TYPE, installation_id, limit)),
    )
    projected = native_rows(
        connection,
        (
            "SELECT binding_id FROM local_shell_browser_bindings WHERE "
            "installation_id=%(1)s ORDER BY CASE WHEN lifecycle_state='active' THEN 1 ELSE "
            "0 END DESC, registered_at DESC, binding_id OFFSET 0 ROWS FETCH NEXT %(2)s "
            "ROWS ONLY"
        ),
        native_bindings((installation_id, limit)),
    )
    canonical_ids = tuple(row["binding_id"] for row in canonical)
    projected_ids = tuple(row["binding_id"] for row in projected)
    if len(set(canonical_ids)) != len(canonical_ids) or canonical_ids != projected_ids:
        raise BindingProjectionError("browser-binding inventory contradicts canonical history.")
    bindings = tuple(
        _verified_binding_by_column(connection, transactions, "binding_id", key)
        for key in canonical_ids
    )
    if any(binding is None or binding.installation_id != installation_id for binding in bindings):
        raise BindingProjectionError("browser-binding inventory provenance is invalid.")
    return bindings


def _same_registration(
    binding: LocalShellBrowserBinding, value: LocalShellBrowserBindingRegistration
) -> bool:
    return (
        binding.binding_id == value.binding_id
        and binding.binding_brane_id == value.binding_brane_id
        and (binding.installation_id == value.installation_id)
        and (binding.actor_id == value.actor_id)
        and (binding.shell_origin == value.shell_origin)
        and (binding.credential_schema == value.credential_schema)
        and (binding.public_spki_base64url == value.public_spki_base64url)
        and (binding.registration_request_id == value.registration_request_id)
        and (binding.registration_grant_id == value.registration_grant_id)
    )


def _insert_registration(
    connection: Connection,
    value: LocalShellBrowserBindingRegistration,
    event_id: str,
    registered_at: str,
) -> None:
    native_execute(
        connection,
        (
            "\n        INSERT INTO local_shell_browser_bindings (\n            binding_id, "
            "binding_brane_id, installation_id, actor_id, shell_origin,\n            "
            "credential_schema, public_spki_base64url, registration_request_id,\n           "
            " registration_grant_id, registered_event_id, registered_at,\n            "
            "lifecycle_state, latest_lifecycle_event_id\n        ) VALUES (%(1)s, %(2)s, "
            "%(3)s, %(4)s, %(5)s, %(6)s, %(7)s, %(8)s, %(9)s, %(10)s, %(11)s, 'active', "
            "%(12)s)\n        "
        ),
        native_bindings(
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
            )
        ),
    )


def _binding_by_column(
    connection: Connection, column: str, value: str
) -> LocalShellBrowserBinding | None:
    if column not in {"binding_id", "registration_request_id"}:
        raise ValueError("binding lookup column is unsupported.")
    row = native_row(
        connection,
        f"SELECT {_COLUMNS} FROM local_shell_browser_bindings WHERE {column} = %(1)s",
        native_bindings((value,)),
    )
    return None if row is None else _binding(row)


def _require_binding(
    connection: Connection, transactions, binding_id: str
) -> LocalShellBrowserBinding:
    binding = _verified_binding_by_column(connection, transactions, "binding_id", binding_id)
    if binding is None:
        raise BindingStoreError("browser-binding projection write was not confirmed.")
    return binding


def _binding(row: dict) -> LocalShellBrowserBinding:
    return LocalShellBrowserBinding(**dict(row))


def _canonical_bindings(connection, transactions):
    from branespace.kernel.domain.governance.http_command_authority import (
        replay_browser_binding_events,
    )

    events = SQLServerEventStore(connection, transactions).list_events_by_type(
        event_types=(BINDING_REGISTERED_EVENT_TYPE, BINDING_REVOKED_EVENT_TYPE)
    )
    branes = {}
    for event in events:
        brane_id = event.payload.get("binding_brane_id")
        if type(brane_id) is str:
            brane = SQLServerBraneStore(connection, transactions).get_brane(brane_id)
            if brane is not None:
                branes[brane_id] = brane
    try:
        return replay_browser_binding_events(events, branes)
    except ValueError, TypeError, KeyError:
        raise BindingProjectionError("browser-binding canonical history is invalid.") from None


def _verified_bindings(connection, transactions):
    canonical = _canonical_bindings(connection, transactions)
    rows = native_rows(connection, f"SELECT {_COLUMNS} FROM local_shell_browser_bindings")
    projected = {row["binding_id"]: _binding(row) for row in rows}
    if {key: replace(value, last_used_at=None) for key, value in projected.items()} != canonical:
        raise BindingProjectionError("browser-binding projection contradicts canonical history.")
    return projected


def _insert_rebuilt(connection: Connection, binding: LocalShellBrowserBinding) -> None:
    native_execute(
        connection,
        (
            f"INSERT INTO local_shell_browser_bindings ("
            f"{_COLUMNS}"
            f") VALUES (%(1)s, %(2)s, %(3)s, %(4)s, %(5)s, %(6)s, %(7)s, %(8)s, %(9)s, %(10)s, "
            f"%(11)s, %(12)s, %(13)s, %(14)s, %(15)s, %(16)s, %(17)s, NULL)"
        ),
        native_bindings(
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
            )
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
    "SQLServerLocalShellBrowserBindingStore",
)
