from __future__ import annotations

import tempfile
import unittest
from contextlib import closing, contextmanager

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.command_idempotency import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
    CommandIdempotencyValidationError,
)
from tests.support.substrate.command_idempotency import (
    EXPIRES_AT,
    LATER,
    NOW,
    command_scope,
    digest_for,
    initialize_home,
    reserved_record,
)
from tests.support.substrate.home import sqlite_schema_home


@contextmanager
def _temporary_registry(*, run_migrations: bool = False):
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialize_home(tmpdir) if run_migrations else sqlite_schema_home(tmpdir)
        with closing(connect_database(database_path(app_home))) as connection:
            yield SQLiteCommandIdempotencyRegistry(connection), connection


def _reserve_unassigned(registry, scope, key, digest, *, now, expires_at=EXPIRES_AT):
    return registry.reserve(
        scope=scope,
        idempotency_key=key,
        request_digest=digest,
        selected_provider_id=None,
        invocation_id=None,
        now=now,
        expires_at=expires_at,
    )


def _finalize(registry, reservation, scope, key, *, failed: bool, stale: bool = False):
    sequence = 8 if failed else 7
    fields = {
        "expected_reservation": reserved_record(reservation),
        "scope": scope,
        "idempotency_key": key,
        "selected_provider_id": "provider.stale" if stale else "provider.selected",
        "invocation_id": "invocation-stale" if stale else "invocation-1",
        "trace_event_id": None if stale else "event-1",
        "trace_event_sequence": None if stale else sequence,
    }
    if failed:
        return registry.fail(
            **fields, failure_category="provider_error", failure_reason="timeout", now=LATER
        )
    return registry.complete(**fields, now=LATER)


class CommandIdempotencySQLiteIntegrationTests(unittest.TestCase):
    def test_stale_completion_cannot_overwrite_same_digest_null_identity_replacement(
        self,
    ) -> None:
        self._assert_stale_rejected(failed=False)

    def test_stale_failure_cannot_overwrite_same_digest_null_identity_replacement(self) -> None:
        self._assert_stale_rejected(failed=True)

    def _assert_stale_rejected(self, *, failed: bool) -> None:
        with _temporary_registry() as (registry, _):
            scope = command_scope()
            digest = digest_for(scope, value=1)
            original = _reserve_unassigned(
                registry,
                scope,
                "request-1",
                digest,
                now="2026-06-24T09:00:00Z",
                expires_at="2026-06-24T09:30:00Z",
            )
            replacement = _reserve_unassigned(registry, scope, "request-1", digest, now=NOW)
            with self.assertRaisesRegex(
                CommandIdempotencyValidationError,
                "reservation is no longer current",
            ):
                _finalize(registry, original, scope, "request-1", failed=failed, stale=True)
            current = registry.get(scope=scope, idempotency_key="request-1")

        self.assertEqual(replacement.state, CommandIdempotencyReservationState.RESERVED)
        self.assertEqual(current, replacement.record)


if __name__ == "__main__":
    unittest.main()
