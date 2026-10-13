"""Native Oracle command receipt behavior and adversarial transaction transitions."""

from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from threading import Barrier, Event
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState as RecordState,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState as ReservationState,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyScope,
    CommandIdempotencyValidationError,
    command_idempotency_request_digest,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED, OracleFixture

NOW = "2026-10-11T10:00:00Z"
LATER = "2026-10-11T10:00:01Z"
EXPIRES = "2026-10-12T10:00:00Z"


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleCommandIdempotencyTests(OracleFixture, unittest.TestCase):
    def scope(self, **fields):
        return CommandIdempotencyScope(
            command_name="test.oracle." + str(uuid4()),
            command_origin="http.local",
            authority_scope="principal.test",
            **fields,
        )

    def reserve(self, session, scope, **fields):
        parameters = dict(
            scope=scope,
            idempotency_key="request-1",
            request_digest=command_idempotency_request_digest(scope=scope, payload={"test": 1}),
            selected_provider_id=None,
            invocation_id=None,
            now=NOW,
            expires_at=EXPIRES,
        )
        parameters.update(fields)
        return session.commands.reserve(**parameters)

    def finish(self, session, record, *, failed=False, **fields):
        parameters = dict(
            expected_reservation=record,
            scope=record.scope,
            idempotency_key=record.idempotency_key,
            selected_provider_id="provider.selected",
            invocation_id="invocation.finished",
            trace_event_id=None,
            trace_event_sequence=None,
            now=LATER,
        )
        if failed:
            parameters.update(failure_category="provider_error", failure_reason="timeout")
        parameters.update(fields)
        return (session.commands.fail if failed else session.commands.complete)(**parameters)

    def test_reservation_and_terminal_metadata_survive_fresh_connections(self):
        for failed in (False, True):
            with self.subTest(failed=failed):
                scope = self.scope()
                with self.session() as session, session.transactions.transaction():
                    reserved = self.reserve(session, scope)
                    self.assertEqual(reserved.state, ReservationState.RESERVED)
                with self.session() as session, session.transactions.transaction():
                    finished = self.finish(
                        session,
                        reserved.record,
                        failed=failed,
                        trace_event_id="event.test",
                        trace_event_sequence=17,
                    )
                with self.session() as session, session.transactions.transaction():
                    duplicate = self.reserve(session, scope, now=LATER)
                    self.assertEqual(
                        duplicate.state,
                        ReservationState.DUPLICATE_FAILED
                        if failed
                        else ReservationState.DUPLICATE_COMPLETED,
                    )
                    self.assertEqual(duplicate.record, finished)
                    self.assertEqual(finished.trace_event_sequence, 17)
                    self.assertEqual(finished.failure_reason, "timeout" if failed else None)

    def test_duplicate_and_conflict_keep_original_metadata(self):
        scope = self.scope()
        with self.session() as session, session.transactions.transaction():
            original = self.reserve(session, scope)
            duplicate = self.reserve(session, scope, selected_provider_id="different", now=LATER)
            conflict = self.reserve(session, scope, request_digest="sha256:" + "0" * 64)
            self.assertEqual(duplicate.state, ReservationState.DUPLICATE_IN_PROGRESS)
            self.assertEqual(conflict.state, ReservationState.CONFLICT)
            self.assertEqual(duplicate.record, original.record)
            self.assertEqual(conflict.record, original.record)

    def test_every_scope_component_and_key_is_exact_with_nulls_case_and_unicode(self):
        base = self.scope()
        variants = [base]
        for name in (
            "command_name",
            "command_origin",
            "authority_scope",
            "caller_plugin_id",
            "capability_name",
            "requested_provider_id",
        ):
            variants.extend(replace(base, **{name: value}) for value in ("0", "1", "E", "é", "é"))
        variants.append(replace(base, profile_namespace="agent.run.test"))
        with self.session() as session, session.transactions.transaction():
            for scope in variants:
                reserved = self.reserve(session, scope)
                self.assertEqual(reserved.state, ReservationState.RESERVED)
                self.assertEqual(reserved.record.scope, scope)
            for key in ("different", "é", "é", "1"):
                self.assertEqual(
                    self.reserve(session, base, idempotency_key=key).state,
                    ReservationState.RESERVED,
                )
        with self.session() as session, session.transactions.read_snapshot():
            for scope in variants:
                self.assertEqual(
                    session.commands.get(scope=scope, idempotency_key="request-1").scope, scope
                )

    def test_long_scope_and_provider_fields_do_not_gain_an_oracle_index_limit(self):
        long_value = "🪐é" * 12000
        scope = replace(
            self.scope(),
            authority_scope=long_value,
            caller_plugin_id=long_value,
            requested_provider_id=long_value,
        )
        with self.session() as session, session.transactions.transaction():
            reserved = self.reserve(
                session,
                scope,
                selected_provider_id=long_value,
                invocation_id=long_value,
                idempotency_key="🪐" * 128,
            )
        with self.session() as session, session.transactions.transaction():
            finished = self.finish(
                session,
                reserved.record,
                selected_provider_id=long_value,
                invocation_id=long_value,
                trace_event_id=long_value,
                trace_event_sequence=1,
            )
        with self.session() as session, session.transactions.read_snapshot():
            self.assertEqual(
                session.commands.get(scope=scope, idempotency_key="🪐" * 128), finished
            )

    def test_invalid_reservations_do_not_write(self):
        invalid = (
            {"now": EXPIRES},
            {"expires_at": NOW},
            {"expires_at": "2026-10-11T09:00:00Z"},
            {"now": "2026-10-11T10:00:00+00:00"},
            {"expires_at": "2026-10-12T10:00:00.000Z"},
            {"idempotency_key": "sk-live-not-metadata"},
            {"request_digest": "bad"},
            {"selected_provider_id": ""},
            {"invocation_id": ""},
        )
        with self.session() as session, session.transactions.transaction():
            for fields in invalid:
                scope = self.scope()
                with (
                    self.subTest(fields=tuple(fields)),
                    self.assertRaises(CommandIdempotencyValidationError),
                ):
                    self.reserve(session, scope, **fields)
                self.assertIsNone(session.commands.get(scope=scope, idempotency_key="request-1"))

    def test_invalid_terminal_metadata_keeps_original_record(self):
        invalid = (
            {"trace_event_id": "event-without-sequence"},
            {"trace_event_sequence": 1},
            {"trace_event_id": "event", "trace_event_sequence": True},
            {"trace_event_id": "event", "trace_event_sequence": 0},
            {"selected_provider_id": ""},
            {"invocation_id": ""},
            {"now": "invalid"},
            {"failure_reason": "Traceback (most recent call last):"},
            {"failure_category": "x" * 65},
            {"failure_reason": "x" * 257},
            {"failure_reason": None},
        )
        with self.session() as session, session.transactions.transaction():
            reserved = self.reserve(session, self.scope()).record
            for fields in invalid:
                with (
                    self.subTest(fields=tuple(fields)),
                    self.assertRaises(CommandIdempotencyValidationError),
                ):
                    self.finish(session, reserved, failed=True, **fields)
                self.assertEqual(
                    session.commands.get(
                        scope=reserved.scope, idempotency_key=reserved.idempotency_key
                    ),
                    reserved,
                )

    def test_exact_record_comparison_rejects_forged_expected_fields(self):
        changes = (
            {"request_digest": "sha256:" + "1" * 64},
            {"selected_provider_id": "forged"},
            {"invocation_id": "forged"},
            {"created_at": LATER},
            {"updated_at": LATER},
            {"expires_at": "2026-10-13T10:00:00Z"},
        )
        with self.session() as session, session.transactions.transaction():
            reserved = self.reserve(session, self.scope()).record
            for fields in changes:
                with (
                    self.subTest(fields=tuple(fields)),
                    self.assertRaisesRegex(CommandIdempotencyValidationError, "no longer current"),
                ):
                    self.finish(session, replace(reserved, **fields))
            self.assertEqual(self.finish(session, reserved).state, RecordState.COMPLETED)

    def test_expired_replacement_rejects_both_stale_finalizers(self):
        scope = self.scope()
        with self.session() as session, session.transactions.transaction():
            old = self.reserve(session, scope, now="2026-10-11T09:00:00Z", expires_at=NOW).record
            replacement = self.reserve(session, scope).record
            for failed in (False, True):
                with (
                    self.subTest(failed=failed),
                    self.assertRaisesRegex(CommandIdempotencyValidationError, "no longer current"),
                ):
                    self.finish(session, old, failed=failed)
            self.assertEqual(
                session.commands.get(scope=scope, idempotency_key="request-1"), replacement
            )

    def test_terminal_record_cannot_be_finalized_again(self):
        with self.session() as session, session.transactions.transaction():
            reserved = self.reserve(session, self.scope()).record
            finished = self.finish(session, reserved)
            with self.assertRaisesRegex(CommandIdempotencyValidationError, "no longer current"):
                self.finish(session, reserved, failed=True)
            self.assertEqual(
                session.commands.get(scope=reserved.scope, idempotency_key="request-1"), finished
            )

    def test_competing_native_reservations_have_one_winner(self):
        scope = self.scope()
        entered, release, attempted = Event(), Event(), Event()

        def first():
            with self.session() as session, session.transactions.transaction():
                result = self.reserve(session, scope)
                entered.set()
                if not release.wait(3):
                    raise AssertionError("competing reservation did not start")
                return result

        def second():
            with self.session() as session:
                attempted.set()
                with session.transactions.transaction():
                    return self.reserve(session, scope)

        with ThreadPoolExecutor(max_workers=2) as pool:
            winner = pool.submit(first)
            try:
                self.assertTrue(entered.wait(3))
                loser = pool.submit(second)
                self.assertTrue(attempted.wait(3))
            finally:
                release.set()
            original, duplicate = winner.result(5), loser.result(5)
        self.assertEqual(original.state, ReservationState.RESERVED)
        self.assertEqual(duplicate.state, ReservationState.DUPLICATE_IN_PROGRESS)
        self.assertEqual(original.record, duplicate.record)

    def test_competing_finalizers_cannot_overwrite_each_other(self):
        with self.session() as session, session.transactions.transaction():
            reserved = self.reserve(session, self.scope()).record
        barrier = Barrier(2, timeout=3)

        def finish(failed):
            with self.session() as session:
                barrier.wait()
                try:
                    with session.transactions.transaction():
                        return self.finish(session, reserved, failed=failed)
                except CommandIdempotencyValidationError:
                    return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = [pool.submit(finish, failed) for failed in (False, True)]
            results = [attempt.result(5) for attempt in attempts]
        self.assertEqual(sum(result is not None for result in results), 1)
        with self.session() as session:
            self.assertIn(
                session.commands.get(scope=reserved.scope, idempotency_key="request-1"), results
            )

    def test_receipt_ledger_and_projection_rollback_together(self):
        scope = self.scope()
        with (
            self.session() as session,
            self.assertRaisesRegex(RuntimeError, "abort command"),
            session.transactions.transaction(),
        ):
            reserved = self.reserve(session, scope)
            event = session.events.append(
                event_type="test.oracle.receipt", actor_id=None, source="test", payload={}
            )
            brane = session.branes.create_brane(
                brane_id=str(uuid4()), brane_type="test.receipt", source_event_id=event.id
            )
            self.finish(
                session,
                reserved.record,
                trace_event_id=event.id,
                trace_event_sequence=event.sequence,
            )
            raise RuntimeError("abort command")
        with self.session() as session, session.transactions.read_snapshot():
            self.assertIsNone(session.commands.get(scope=scope, idempotency_key="request-1"))
            self.assertIsNone(session.events.get_event(event.id))
            self.assertIsNone(session.branes.get_brane(brane.id))

    def test_lost_commit_ack_retains_receipt_without_automatic_replay(self):
        scope = self.scope()
        with (
            self.session(lost="commit") as session,
            self.assertRaises(TransactionCommitOutcomeUnknownError),
            session.transactions.transaction(),
        ):
            reserved = self.reserve(session, scope)
        with self.session() as session, session.transactions.transaction():
            duplicate = self.reserve(session, scope)
            self.assertEqual(duplicate.state, ReservationState.DUPLICATE_IN_PROGRESS)
            self.assertEqual(duplicate.record, reserved.record)

    def provider(self, *, lost=None):
        # Bind just the already-existing session members consumed by the real
        # application command. This is test composition, not startup admission.
        @contextmanager
        def session(*, readonly):
            with self.session(lost=None if readonly else lost) as native:
                yield SimpleNamespace(
                    idempotency=native.commands,
                    transaction=native.transactions.transaction,
                    read_snapshot=native.transactions.read_snapshot,
                )

        return SimpleNamespace(session=session)

    def test_application_command_returns_confirmed_receipt_across_sessions(self):
        from branespace.app.services.governance.local_access.command_idempotency import (
            complete_command_idempotency,
            read_command_idempotency,
            reserve_command_idempotency,
        )

        scope = self.scope()
        provider = self.provider()
        reserved = reserve_command_idempotency(
            scope=scope,
            idempotency_key="application-request",
            request_digest=command_idempotency_request_digest(scope=scope, payload={}),
            selected_provider_id=None,
            invocation_id=None,
            now=NOW,
            expires_at=EXPIRES,
            storage_provider=provider,
        )
        finished = complete_command_idempotency(
            expected_reservation=reserved.record,
            scope=scope,
            idempotency_key="application-request",
            selected_provider_id=None,
            invocation_id=None,
            trace_event_id=None,
            trace_event_sequence=None,
            now=LATER,
            storage_provider=provider,
        )
        self.assertEqual(finished.state, RecordState.COMPLETED)
        self.assertEqual(
            read_command_idempotency(
                scope=scope, idempotency_key="application-request", storage_provider=provider
            ),
            finished,
        )

    def test_application_preserves_unknown_commit_and_allows_inspection(self):
        from branespace.app.services.governance.local_access.command_idempotency import (
            CommandIdempotencyOutcomeUnknown,
            read_command_idempotency,
            reserve_command_idempotency,
        )

        scope = self.scope()
        with self.assertRaises(CommandIdempotencyOutcomeUnknown):
            reserve_command_idempotency(
                scope=scope,
                idempotency_key="application-unknown",
                request_digest=command_idempotency_request_digest(scope=scope, payload={}),
                selected_provider_id=None,
                invocation_id=None,
                now=NOW,
                expires_at=EXPIRES,
                storage_provider=self.provider(lost="commit"),
            )
        retained = read_command_idempotency(
            scope=scope, idempotency_key="application-unknown", storage_provider=self.provider()
        )
        self.assertEqual(retained.state, RecordState.IN_PROGRESS)

    def test_forced_lookup_collision_never_returns_or_overwrites_another_scope(self):
        from branespace.data_layer.oracle.governance.authority.commands import _storage_key

        first, second = self.scope(), self.scope()
        with self.session() as session, session.transactions.transaction():
            reserved = self.reserve(session, first).record
            with patch(
                "branespace.data_layer.oracle.governance.authority.commands._storage_key",
                return_value=_storage_key(first, "request-1"),
            ):
                for operation in (
                    lambda: session.commands.get(scope=second, idempotency_key="request-1"),
                    lambda: self.reserve(session, second),
                    lambda: self.finish(session, replace(reserved, scope=second)),
                ):
                    with self.assertRaisesRegex(
                        CommandIdempotencyValidationError, "identity is inconsistent"
                    ):
                        operation()
            self.assertEqual(
                session.commands.get(scope=first, idempotency_key="request-1"), reserved
            )

    def test_mutations_require_exact_active_transaction(self):
        with self.session() as session:
            scope = self.scope()
            with self.assertRaises(TransactionScopeError):
                self.reserve(session, scope)
            with session.transactions.transaction():
                reserved = self.reserve(session, scope).record
            for failed in (False, True):
                with self.subTest(failed=failed), self.assertRaises(TransactionScopeError):
                    self.finish(session, reserved, failed=failed)

    def test_schema_keeps_receipts_bounded_without_payload_response_or_credentials(self):
        with self.session() as session, session.connection.cursor() as cursor:
            cursor.execute(
                "SELECT column_name FROM all_tab_columns "
                "WHERE owner=:owner AND table_name='COMMAND_IDEMPOTENCY'",
                {"owner": self.owner.namespace},
            )
            names = [row[0].lower() for row in cursor]
        for forbidden in ("payload", "response", "token", "password"):
            self.assertFalse(any(forbidden in name for name in names))
