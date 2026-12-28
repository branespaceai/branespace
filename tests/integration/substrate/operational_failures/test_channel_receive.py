"""Receive availability follows exact durable channel admission, not UI state."""

import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.governance.permissions.commands import (
    grant_permission,
    revoke_permission,
)
from branespace.app.services.governance.remote_channels.commands import _ChannelRouteTransport
from branespace.app.services.governance.remote_channels.operational import (
    capture_receive_observation,
)
from branespace.app.services.governance.remote_channels.queries import _channel_records
from branespace.app.services.operational_failures.commands import record_observation
from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    database_path,
)
from branespace.data_layer.sqlite.operational_failures.store import SQLiteOperationalFailureStore
from branespace.kernel.domain.governance.channel_transport import (
    CHANNEL_RECEIVE_CAPABILITY,
    ChannelIncomingText,
)
from branespace.kernel.domain.governance.remote_channels import (
    CHANNEL_LOCAL_ACTOR,
    RemoteChannelUnavailable,
)
from branespace.kernel.domain.substrate.operational_failures import (
    FailureEvidence,
)
from tests.integration.governance.channels import test_runtime as runtime_fixture


class ChannelReceiveRecoveryTests(unittest.TestCase):
    # Reuse the real installed/mounted channel fixture without inheriting its tests.
    setUpClass = classmethod(runtime_fixture.ChannelRuntimeTests.setUpClass.__func__)
    prepare_storage = classmethod(runtime_fixture.ChannelRuntimeTests.prepare_storage.__func__)
    setUp = runtime_fixture.ChannelRuntimeTests.setUp
    paired = runtime_fixture.ChannelRuntimeTests.paired
    invocations = runtime_fixture.ChannelRuntimeTests.invocations

    def failure(self, failure_id):
        with SQLiteDatabaseSessionFactory(database_path(self.home)).readonly() as connection:
            return SQLiteOperationalFailureStore(connection).get(failure_id)

    def active(self):
        with SQLiteDatabaseSessionFactory(database_path(self.home)).readonly() as connection:
            return SQLiteOperationalFailureStore(connection).list_active(limit=256)

    def history(self, failure_id):
        with SQLiteDatabaseSessionFactory(database_path(self.home)).readonly() as connection:
            return SQLiteOperationalFailureStore(connection).history(failure_id)

    def fail_listener(self):
        transport, _ = self.paired()
        before = {failure.failure_id for failure in self.active()}
        with self.assertRaises(RemoteChannelUnavailable):
            transport.listen()
        created = tuple(failure for failure in self.active() if failure.failure_id not in before)
        self.assertEqual(len(created), 1, "the owner and fallback must not report twice")
        failure = created[0]
        self.assertEqual(failure.operation, CHANNEL_RECEIVE_CAPABILITY)
        self.assertEqual(failure.problem_key, transport.receiver._observation.key)
        self.assertEqual(failure.scope_id, failure.problem_key)
        self.assertEqual(failure.outcome, "failed")
        return transport, failure

    def reopen(self, transport, *, capture=True):
        with (
            _channel_records(self.storage_provider, readonly=False) as (authority, tx),
            tx.transaction() as scope,
        ):
            route = authority.route(transport.binding.route_id)
            authority.transition_route(
                route.configuration.route_id,
                expected_revision=route.revision,
                state="enabled",
                actor_id=CHANNEL_LOCAL_ACTOR,
                scope=scope,
            )
        opened = _ChannelRouteTransport(self.calls, transport.binding.route_id)
        self.addCleanup(opened.close)
        if capture:
            opened.receiver._observation = capture_receive_observation(opened)
            self.assertIsNotNone(opened.receiver._observation)
        return opened

    def message(self, transport, text="Private message sentinel"):
        binding = transport.binding
        return ChannelIncomingText(
            str(uuid4()),
            binding.account_id,
            binding.chat_id,
            binding.participant_id,
            transport.route.configuration.direction,
            datetime.now(UTC).isoformat(),
            text,
        )

    def admit_turn(self, transport, message, *, rollback=False):
        admission = transport.turn_admission(message)
        with (
            _channel_records(self.storage_provider, readonly=False) as (authority, tx),
            tx.transaction() as scope,
        ):
            result = authority.events.append(
                event_type="fixture.turn.accepted",
                source="fixture",
                actor_id=transport.binding.actor_id,
                payload={
                    "conversation_id": transport.binding.session_id,
                    "command_origin": "remote.channel",
                },
            )
            admission.record_in_session(tx, scope, now=datetime.now(UTC), result_event_id=result.id)
            if rollback:
                raise RuntimeError("fixture admission rollback")
        return result

    def test_rollback_preserves_failure_and_later_admission_can_resolve(self):
        transport, failure = self.fail_listener()
        reopened = self.reopen(transport)
        message = self.message(reopened)
        with self.assertRaisesRegex(RuntimeError, "fixture admission rollback"):
            self.admit_turn(reopened, message, rollback=True)
        self.assertEqual(self.failure(failure.failure_id), failure)
        with _channel_records(self.storage_provider) as (authority, _):
            self.assertIsNone(authority.admission(reopened.binding.route_id, message.external_id))
        self.admit_turn(reopened, message)
        self.assertFalse(self.failure(failure.failure_id).active)

    def test_projection_publication_failure_rolls_back_admission_and_resolution(self):
        transport, failure = self.fail_listener()
        reopened = self.reopen(transport)
        message = self.message(reopened)
        before = self.history(failure.failure_id)
        with (
            patch.object(
                SQLiteOperationalFailureStore,
                "put",
                side_effect=RuntimeError("fixture projection publication failure"),
            ),
            self.assertRaisesRegex(RuntimeError, "fixture projection publication failure"),
        ):
            self.admit_turn(reopened, message)
        self.assertEqual(self.failure(failure.failure_id), failure)
        self.assertEqual(self.history(failure.failure_id), before)
        with _channel_records(self.storage_provider) as (authority, _):
            self.assertIsNone(authority.admission(reopened.binding.route_id, message.external_id))

    def test_newer_failure_revision_wins_over_captured_recovery(self):
        transport, failure = self.fail_listener()
        reopened = self.reopen(transport)
        report = reopened.receiver._observation.reporter(str(uuid4()))
        report("provider_failed", "provider_failed")
        newer = self.failure(failure.failure_id)
        self.assertEqual(newer.revision, failure.revision + 1)
        self.admit_turn(reopened, self.message(reopened))
        self.assertEqual(self.failure(failure.failure_id), newer)

    def test_queued_unadmitted_and_stopped_receiver_supply_no_recovery(self):
        transport, failure = self.fail_listener()
        reopened = self.reopen(transport)
        message = self.message(reopened)
        reopened.receiver.offer(message)
        self.assertEqual(reopened.receiver.take(), message)
        with (
            _channel_records(self.storage_provider, readonly=False) as (authority, tx),
            tx.transaction() as scope,
        ):
            reopened.receive_admitted(tx, authority, message, scope)
        self.assertEqual(self.failure(failure.failure_id), failure)
        reopened.close()
        reopened.receiver._observation.reporter(str(uuid4()))("succeeded")
        self.assertEqual(self.failure(failure.failure_id), failure)

    def test_wrong_route_and_stale_message_do_not_supply_recovery(self):
        transport, failure = self.fail_listener()
        reopened = self.reopen(transport)
        valid = self.message(reopened)
        for message in (
            replace(valid, participant_id="different-participant"),
            replace(valid, created_at=(datetime.now(UTC) - timedelta(minutes=5)).isoformat()),
        ):
            with self.subTest(message=message.external_id):
                with self.assertRaises(RemoteChannelUnavailable):
                    self.admit_turn(reopened, message)
                self.assertEqual(self.failure(failure.failure_id), failure)

    def test_regranted_permission_is_a_different_scope(self):
        transport, failure = self.fail_listener()
        grant = dict(
            home=self.home,
            caller_plugin_id=runtime_fixture._PLUGIN,
            capability_name=CHANNEL_RECEIVE_CAPABILITY,
            risk_class="high",
            command_origin="local.cli",
        )
        revoke_permission(**grant)
        grant_permission(**grant)
        reopened = self.reopen(transport)
        self.assertIsNone(reopened.receiver._observation.prior)
        self.assertNotEqual(reopened.receiver._observation.key, failure.problem_key)
        self.admit_turn(reopened, self.message(reopened))
        self.assertEqual(self.failure(failure.failure_id), failure)

    def test_permission_change_after_capture_invalidates_recovery_proof(self):
        transport, failure = self.fail_listener()
        reopened = self.reopen(transport)
        self.assertEqual(reopened.receiver._observation.prior, failure)
        grant = dict(
            home=self.home,
            caller_plugin_id=runtime_fixture._PLUGIN,
            capability_name=CHANNEL_RECEIVE_CAPABILITY,
            risk_class="high",
            command_origin="local.cli",
        )
        revoke_permission(**grant)
        grant_permission(**grant)
        self.admit_turn(reopened, self.message(reopened))
        self.assertEqual(self.failure(failure.failure_id), failure)

    def test_unknown_and_legacy_failure_are_not_cleared_by_new_scoped_success(self):
        transport, failure = self.fail_listener()
        reopened = self.reopen(transport)
        unknown_id = str(uuid4())
        reopened.receiver._observation.reporter(unknown_id)("outcome_unknown")
        unknown = next(
            item
            for item in self.active()
            if item.problem_key == "channel-receive-unknown:" + unknown_id
        )
        legacy = record_observation(
            self.home,
            replace(
                failure.observation,
                problem_key="capability-v2:" + str(uuid4()),
                scope_id="capability-scope-v2:" + str(uuid4()),
                evidence=(FailureEvidence("object", "capability-invocation:" + str(uuid4())),),
            ),
            storage_provider=self.storage_provider,
        )
        self.assertIsNotNone(legacy)
        self.admit_turn(reopened, self.message(reopened))
        self.assertFalse(self.failure(failure.failure_id).active)
        self.assertEqual(unknown.outcome, "outcome_unknown")
        self.assertEqual(self.failure(unknown.failure_id), unknown)
        self.assertEqual(self.failure(legacy.failure_id), legacy)
        self.assertEqual(self.invocations, [CHANNEL_RECEIVE_CAPABILITY])
