from __future__ import annotations

import os
import shutil
import tempfile
import threading
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    load_migrations,
    run_migrations,
)
from branespace.data_layer.sqlite.governance.remote_channels.records import (
    SQLiteRemoteChannelRecords,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
)
from branespace.kernel.domain.governance.channel_transport import ChannelIncomingText
from branespace.kernel.domain.governance.remote_channels import (
    CHANNEL_EVENT_SOURCE,
    CHANNEL_LOCAL_ACTOR,
    ChannelHostPolicy,
    ChannelRouteConfiguration,
    RemoteActionBinding,
    RemoteChannelUnavailable,
    text_commitment,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.permissions.remote_channels import RemoteChannelAuthority


def compose(connection):
    uow = SQLiteUnitOfWork(connection)
    return RemoteChannelAuthority(
        SQLiteRemoteChannelRecords(connection),
        SQLiteEventStore(connection),
        SQLiteBraneStore(connection),
        SQLiteRelationStore(connection),
        uow,
    ), uow


class ChannelRecordTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.baseline_directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.baseline_directory.cleanup)
        cls.baseline = Path(cls.baseline_directory.name) / "baseline.sqlite3"
        connection = connect_database(cls.baseline)
        try:
            run_migrations(connection, load_migrations())
        finally:
            connection.close()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "channels.sqlite3"
        shutil.copyfile(self.baseline, self.path)
        self.connection = connect_database(self.path)
        self.addCleanup(self.connection.close)
        self.service, self.uow = compose(self.connection)
        self.configuration = ChannelRouteConfiguration(
            "route-a",
            "provider-a",
            "plugin-a",
            "release-a",
            "account-a",
            "chat-a",
            "participant-a",
            "session-a",
            "profile-a",
            "revision-a",
            {},
            True,
            True,
            True,
            direction="incoming",
        )
        self.now = datetime.now(UTC)
        self.message = ChannelIncomingText(
            "external-message",
            "account-a",
            "chat-a",
            "participant-a",
            "incoming",
            self.now.isoformat(),
            "Private goal",
        )
        with self.uow.transaction():
            self.source = self.service.events.append(
                event_type="fixture.source",
                source="fixture",
                actor_id=self.configuration.binding(
                    revision=1, host_generation="generation-a"
                ).actor_id,
                payload={"conversation_id": "session-a", "command_origin": "remote.channel"},
            )
            for brane_id in ("session-a",):
                self.service.branes.create_brane(
                    brane_id=brane_id,
                    brane_type="fixture",
                    source_event_id=self.source.id,
                )
            self.service.events.append(
                event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
                source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                actor_id=CHANNEL_LOCAL_ACTOR,
                payload={"preset_id": "profile-a", "revision": "revision-a", "status": "active"},
            )
        with self.uow.transaction() as scope:
            self.route = self.service.create_route(
                self.configuration,
                actor_id=CHANNEL_LOCAL_ACTOR,
                scope=scope,
            )

    def enable(self):
        with self.uow.transaction() as scope:
            self.route = self.service.transition_route(
                self.route.configuration.route_id,
                expected_revision=self.route.revision,
                state="enabled",
                actor_id=CHANNEL_LOCAL_ACTOR,
                scope=scope,
            )

    def test_managed_host_policy_is_durable_and_legacy_routes_remain_cli_only(self):
        self.assertIsNone(self.service.route("route-a").configuration.host_policy)
        self.assertNotIn("host_policy", self.configuration.payload())
        policy = ChannelHostPolicy(
            (
                {
                    "schema_id": "computer.execute.predicate.run_delegated.v1",
                    "schema_version": 1,
                    "predicate_ordinal": 1,
                    "approval_requirement": "per_operation",
                    "predicate_kind": "exact_executable",
                    "executable": "/bin/echo",
                },
            ),
            16,
            900,
        )
        configuration = replace(self.configuration, route_id="route-managed", host_policy=policy)
        with self.uow.transaction() as scope:
            created = self.service.create_route(
                configuration, actor_id=CHANNEL_LOCAL_ACTOR, scope=scope
            )
        self.assertEqual(created.configuration.host_policy, policy)
        rebuilt, _ = compose(self.connection)
        read = rebuilt.route("route-managed")
        self.assertEqual(read.configuration, configuration)
        self.assertEqual(read.configuration.transport_settings, {})

    def test_control_receipt_and_dedup_are_atomic_and_bound_to_original_action(self):
        self.enable()
        route = self.configuration.binding(revision=self.route.revision, host_generation="host-a")
        action = RemoteActionBinding(
            route, "turn-a", "run-a", "operation-a", text_commitment("Review")
        )
        message = replace(self.message, text="/approve ABCD2345")
        with self.uow.transaction() as scope:
            event, fresh = self.service.record_control(
                route,
                message,
                action=action,
                not_before=self.now,
                now=self.now,
                scope=scope,
            )
            self.assertTrue(fresh)
            proof = self.service.require_control_decision(
                action,
                message_id=message.external_id,
                decision="approve",
                message_commitment=text_commitment(message.text),
                scope=scope,
            )
            self.assertTrue(proof.startswith("sha256:"))
        self.assertNotIn("ABCD2345", repr(event.payload))
        with self.uow.transaction() as scope:
            same, fresh = self.service.record_control(
                route,
                message,
                action=action,
                not_before=self.now,
                now=self.now,
                scope=scope,
            )
            self.assertFalse(fresh)
            self.assertEqual(same.id, event.id)
            for change in ({"turn_id": "other"}, {"run_id": "other"}, {"operation_id": "other"}):
                with self.subTest(change=change), self.assertRaises(RemoteChannelUnavailable):
                    self.service.require_control_decision(
                        replace(action, **change),
                        message_id=message.external_id,
                        decision="approve",
                        message_commitment=text_commitment(message.text),
                        scope=scope,
                    )
        with self.assertRaisesRegex(RuntimeError, "rollback"), self.uow.transaction() as scope:
            self.service.record_control(
                route,
                replace(message, external_id="rolled-back"),
                action=action,
                not_before=self.now,
                now=self.now,
                scope=scope,
            )
            raise RuntimeError("rollback")
        self.assertIsNone(self.service.admission(route.route_id, "rolled-back"))

    def begin(self, *, service=None, uow=None, chunk=0, purpose="answer", content="Private reply"):
        service, uow = service or self.service, uow or self.uow
        with uow.transaction() as scope:
            return service.begin_delivery(
                "route-a",
                expected_revision=self.route.revision,
                source_event_id=self.source.id,
                purpose=purpose,
                chunk=chunk,
                content=content,
                scope=scope,
            )

    def finish(self, delivery_id, state):
        with self.uow.transaction() as scope:
            return self.service.finish_delivery(delivery_id, state=state, scope=scope)

    def test_pairing_is_inactive_and_only_local_revision_fenced_commands_enable(self):
        self.assertEqual(self.route.state, "inactive")
        with self.assertRaises(RemoteChannelUnavailable):
            self.begin()
        with self.uow.transaction() as scope, self.assertRaises(RemoteChannelUnavailable):
            self.service.transition_route(
                "route-a",
                expected_revision=1,
                state="enabled",
                actor_id="remote.channel:x",
                scope=scope,
            )
        self.enable()
        with self.uow.transaction() as scope, self.assertRaises(RemoteChannelUnavailable):
            self.service.transition_route(
                "route-a",
                expected_revision=1,
                state="paused",
                actor_id=CHANNEL_LOCAL_ACTOR,
                scope=scope,
            )
        self.assertEqual(self.service.routes(), (self.route,))
        self.assertEqual(len(self.service.relations.list_relations_for_brane("route-a")), 2)

    def test_creation_requires_transaction_and_canonical_targets(self):
        with self.assertRaises(TransactionScopeError):
            self.service.create_route(self.configuration, actor_id=CHANNEL_LOCAL_ACTOR, scope=None)
        with self.uow.transaction() as scope, self.assertRaises(RemoteChannelUnavailable):
            self.service.create_route(
                replace(self.configuration, route_id="other", session_id="missing"),
                actor_id=CHANNEL_LOCAL_ACTOR,
                scope=scope,
            )

    def test_changed_profile_revision_invalidates_an_enabled_route(self):
        self.enable()
        with self.uow.transaction():
            self.service.events.append(
                event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
                source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                actor_id=CHANNEL_LOCAL_ACTOR,
                payload={"preset_id": "profile-a", "revision": "revision-b", "status": "active"},
            )
        with self.assertRaises(RemoteChannelUnavailable):
            self.begin()

    def test_only_one_enabled_route_can_own_an_exact_destination(self):
        self.enable()
        with self.uow.transaction() as scope:
            other = self.service.create_route(
                replace(self.configuration, route_id="other-route"),
                actor_id=CHANNEL_LOCAL_ACTOR,
                scope=scope,
            )
        with (
            self.uow.transaction() as scope,
            self.assertRaisesRegex(RemoteChannelUnavailable, "channel_destination_already_paired"),
        ):
            self.service.transition_route(
                "other-route",
                expected_revision=other.revision,
                state="enabled",
                actor_id=CHANNEL_LOCAL_ACTOR,
                scope=scope,
            )

    def test_restart_preserves_pending_send_without_replay_authority(self):
        self.enable()
        initial = self.begin()
        self.assertTrue(initial.fresh)
        reopened = connect_database(self.path)
        try:
            service, uow = compose(reopened)
            again = self.begin(service=service, uow=uow)
            self.assertFalse(again.fresh)
            self.assertEqual(again.delivery, initial.delivery)
            self.assertEqual(again.delivery.state, "dispatching")
        finally:
            reopened.close()

    def test_unknown_send_stays_unknown_and_blocks_later_chunks(self):
        self.enable()
        initial = self.begin()
        result = self.finish(initial.delivery.delivery_id, "outcome_unknown")
        self.assertEqual(result.state, "outcome_unknown")
        self.assertFalse(self.begin().fresh)
        with self.assertRaises(RemoteChannelUnavailable):
            self.begin(chunk=1)
        with self.assertRaises(RemoteChannelUnavailable):
            self.finish(initial.delivery.delivery_id, "accepted")

    def test_ordered_chunks_require_prior_acceptance_and_never_replace_content(self):
        self.enable()
        first = self.begin()
        with self.assertRaises(RemoteChannelUnavailable):
            self.begin(chunk=1)
        self.finish(first.delivery.delivery_id, "accepted")
        self.assertTrue(self.begin(chunk=1).fresh)
        with self.assertRaises(RemoteChannelUnavailable):
            self.begin(content="Different reply")

    def test_inflight_delivery_can_settle_after_revocation_without_reactivation(self):
        self.enable()
        intent = self.begin()
        with self.uow.transaction() as scope:
            self.route = self.service.transition_route(
                "route-a",
                expected_revision=self.route.revision,
                state="revoked",
                actor_id=CHANNEL_LOCAL_ACTOR,
                scope=scope,
            )
        self.finish(intent.delivery.delivery_id, "accepted")
        with self.assertRaises(RemoteChannelUnavailable):
            self.begin(chunk=1)
        with self.assertRaises(RemoteChannelUnavailable):
            self.enable()
        self.assertEqual(self.service.route("route-a").state, "revoked")

    def test_approval_disclosure_is_independent_of_reply_disclosure(self):
        config = replace(self.configuration, route_id="no-reviews", allow_review=False)
        with self.uow.transaction() as scope:
            route = self.service.create_route(config, actor_id=CHANNEL_LOCAL_ACTOR, scope=scope)
            route = self.service.transition_route(
                config.route_id,
                expected_revision=route.revision,
                state="enabled",
                actor_id=CHANNEL_LOCAL_ACTOR,
                scope=scope,
            )
        with self.uow.transaction() as scope, self.assertRaises(RemoteChannelUnavailable):
            self.service.begin_delivery(
                config.route_id,
                expected_revision=route.revision,
                source_event_id=self.source.id,
                purpose="approval",
                chunk=0,
                content="Exact review",
                scope=scope,
            )

    def test_admission_commits_or_rolls_back_with_original_event(self):
        self.enable()
        with self.assertRaisesRegex(RuntimeError, "abort"), self.uow.transaction() as scope:
            original = self.service.events.append(
                event_type="fixture.accepted",
                source="fixture",
                actor_id=self.route.configuration.binding(
                    revision=self.route.revision, host_generation="generation-a"
                ).actor_id,
                payload={"conversation_id": "session-a", "command_origin": "remote.channel"},
            )
            self.service.record_admission(
                self.configuration.binding(
                    revision=self.route.revision, host_generation="generation-a"
                ),
                self.message,
                not_before=self.now - timedelta(seconds=1),
                now=self.now,
                result_event_id=original.id,
                scope=scope,
            )
            raise RuntimeError("abort")
        self.assertIsNone(self.service.admission("route-a", "external-message"))
        self.assertIsNone(self.service.records.event(original.id))

    def test_concurrent_duplicate_admission_returns_original_without_new_record(self):
        self.enable()
        outcomes, failures = [], []
        barrier = threading.Barrier(3)

        def admit():
            connection = connect_database(self.path)
            try:
                service, uow = compose(connection)
                barrier.wait(timeout=3)
                with uow.transaction() as scope:
                    outcomes.append(
                        service.record_admission(
                            self.configuration.binding(
                                revision=self.route.revision, host_generation="generation-a"
                            ),
                            self.message,
                            not_before=self.now - timedelta(seconds=1),
                            now=self.now,
                            result_event_id=self.source.id,
                            scope=scope,
                        )
                    )
            except Exception as exc:
                failures.append(type(exc).__name__)
            finally:
                connection.close()

        threads = [threading.Thread(target=admit) for _ in range(2)]
        for thread in threads:
            thread.start()
        barrier.wait(timeout=3)
        for thread in threads:
            thread.join(timeout=5)
        self.assertEqual(failures, [])
        self.assertEqual(outcomes, [self.source.id, self.source.id])
        events = self.service.events.list_events()
        admissions = [
            event
            for event in events
            if event.source == CHANNEL_EVENT_SOURCE and event.payload["kind"] == "admission"
        ]
        self.assertEqual(len(admissions), 1)
        self.assertNotIn("Private goal", str(admissions[0].payload))
        self.assertNotIn("external-message", str(admissions[0].payload))

    def test_delivery_facts_do_not_contain_reply_body(self):
        self.enable()
        intent = self.begin(content="Private reply never belongs in a send receipt")
        event = self.service.records.event(intent.delivery.event_id)
        self.assertNotIn("Private reply", str(event.payload))
        self.assertEqual(
            self.service.branes.get_brane(intent.delivery.delivery_id).brane_type,
            "channel.delivery",
        )

    def test_atomic_admission_rechecks_identity_freshness_and_original_remote_actor(self):
        self.enable()
        binding = self.configuration.binding(
            revision=self.route.revision, host_generation="generation-a"
        )
        cases = (
            (binding, replace(self.message, participant_id="other"), self.now, self.source.id),
            (binding, self.message, self.now + timedelta(seconds=121), self.source.id),
            (replace(binding, session_id="other"), self.message, self.now, self.source.id),
        )
        for route, message, now, result in cases:
            with (
                self.subTest(case=now),
                self.uow.transaction() as scope,
                self.assertRaises(RemoteChannelUnavailable),
            ):
                self.service.record_admission(
                    route,
                    message,
                    not_before=self.now - timedelta(seconds=1),
                    now=now,
                    result_event_id=result,
                    scope=scope,
                )
        with self.uow.transaction() as scope:
            local = self.service.events.append(
                event_type="fixture.accepted",
                source="fixture",
                actor_id=CHANNEL_LOCAL_ACTOR,
                payload={"conversation_id": "session-a", "command_origin": "local.cli"},
            )
            with self.assertRaises(RemoteChannelUnavailable):
                self.service.record_admission(
                    binding,
                    self.message,
                    not_before=self.now - timedelta(seconds=1),
                    now=self.now,
                    result_event_id=local.id,
                    scope=scope,
                )


class SelectedChannelRecordsContract:
    enable = ChannelRecordTests.enable
    begin = ChannelRecordTests.begin
    finish = ChannelRecordTests.finish
    test_pairing_is_inactive_and_only_local_revision_fenced_commands_enable = (
        ChannelRecordTests.test_pairing_is_inactive_and_only_local_revision_fenced_commands_enable
    )
    test_creation_requires_transaction_and_canonical_targets = (
        ChannelRecordTests.test_creation_requires_transaction_and_canonical_targets
    )
    test_changed_profile_revision_invalidates_an_enabled_route = (
        ChannelRecordTests.test_changed_profile_revision_invalidates_an_enabled_route
    )
    test_only_one_enabled_route_can_own_an_exact_destination = (
        ChannelRecordTests.test_only_one_enabled_route_can_own_an_exact_destination
    )
    test_unknown_send_stays_unknown_and_blocks_later_chunks = (
        ChannelRecordTests.test_unknown_send_stays_unknown_and_blocks_later_chunks
    )
    test_ordered_chunks_require_prior_acceptance_and_never_replace_content = (
        ChannelRecordTests.test_ordered_chunks_require_prior_acceptance_and_never_replace_content
    )
    test_inflight_delivery_can_settle_after_revocation_without_reactivation = (
        ChannelRecordTests.test_inflight_delivery_can_settle_after_revocation_without_reactivation
    )
    test_approval_disclosure_is_independent_of_reply_disclosure = (
        ChannelRecordTests.test_approval_disclosure_is_independent_of_reply_disclosure
    )
    test_admission_commits_or_rolls_back_with_original_event = (
        ChannelRecordTests.test_admission_commits_or_rolls_back_with_original_event
    )
    test_delivery_facts_do_not_contain_reply_body = (
        ChannelRecordTests.test_delivery_facts_do_not_contain_reply_body
    )

    def test_atomic_admission_rechecks_identity_freshness_and_original_remote_actor(self):
        ChannelRecordTests.test_atomic_admission_rechecks_identity_freshness_and_original_remote_actor(
            self
        )

    test_control_receipt_and_dedup_are_atomic_and_bound_to_original_action = (
        ChannelRecordTests.test_control_receipt_and_dedup_are_atomic_and_bound_to_original_action
    )

    def prepare_records(self):
        from branespace.app.services.governance.remote_channels.queries import _channel_records

        self.service, self.uow = self.enterContext(_channel_records(self.provider, readonly=False))
        self.configuration = ChannelRouteConfiguration(
            "route-a",
            "provider-a",
            "plugin-a",
            "release-a",
            "account-a",
            "chat-a",
            "participant-a",
            "session-a",
            "profile-a",
            "revision-a",
            {},
            True,
            True,
            True,
            direction="incoming",
        )
        self.now = datetime.now(UTC)
        self.message = ChannelIncomingText(
            "external-message",
            "account-a",
            "chat-a",
            "participant-a",
            "incoming",
            self.now.isoformat(),
            "Private goal",
        )
        with self.uow.transaction():
            self.source = self.service.events.append(
                event_type="fixture.source",
                source="fixture",
                actor_id=self.configuration.binding(
                    revision=1, host_generation="generation-a"
                ).actor_id,
                payload={"conversation_id": "session-a", "command_origin": "remote.channel"},
            )
            for brane_id in ("session-a",):
                self.service.branes.create_brane(
                    brane_id=brane_id,
                    brane_type="fixture",
                    source_event_id=self.source.id,
                )
            self.service.events.append(
                event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
                source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                actor_id=CHANNEL_LOCAL_ACTOR,
                payload={"preset_id": "profile-a", "revision": "revision-a", "status": "active"},
            )
        with self.uow.transaction() as scope:
            self.route = self.service.create_route(
                self.configuration,
                actor_id=CHANNEL_LOCAL_ACTOR,
                scope=scope,
            )

    def test_foreign_participant_or_closed_scope_cannot_change_routes(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with self.reopen().session() as other:
            with self.uow.transaction() as scope:
                participant = self.uow.channel_records
                self.uow.channel_records = other.channel_records
                with self.assertRaises(TransactionScopeError):
                    self.uow.require_participants(scope)
                self.uow.channel_records = participant
            with self.assertRaises(TransactionScopeError):
                self.service.transition_route(
                    self.configuration.route_id,
                    expected_revision=self.route.revision,
                    state="enabled",
                    actor_id=CHANNEL_LOCAL_ACTOR,
                    scope=scope,
                )
        self.assertEqual(self.service.route(self.configuration.route_id), self.route)

    def test_reopen_preserves_unknown_delivery_without_replay(self):
        from branespace.app.services.governance.remote_channels.queries import _channel_records

        self.enable()
        first = self.begin()
        self.finish(first.delivery.delivery_id, "outcome_unknown")
        with _channel_records(self.reopen(), readonly=False) as (authority, tx):
            again = self.begin(service=authority, uow=tx)
            self.assertFalse(again.fresh)
            self.assertEqual(again.delivery.state, "outcome_unknown")
            with self.assertRaises(RemoteChannelUnavailable):
                self.begin(service=authority, uow=tx, chunk=1)

    def test_latest_route_pagination_and_exact_destination(self):
        self.enable()
        with self.uow.transaction() as scope:
            other = self.service.create_route(
                replace(self.configuration, route_id="other", chat_id="Chat-a"),
                actor_id=CHANNEL_LOCAL_ACTOR,
                scope=scope,
            )
            other = self.service.transition_route(
                "other",
                expected_revision=other.revision,
                state="enabled",
                actor_id=CHANNEL_LOCAL_ACTOR,
                scope=scope,
            )
        page = self.service.routes(limit=1)
        self.assertEqual(page, (other,))
        cursor = self.service.records.event(other.source_event_id).sequence
        self.assertEqual(self.service.routes(limit=1, before=cursor), (self.route,))
        self.assertEqual(
            self.service.records.enabled_destination("plugin-a", "account-a", "chat-a").id,
            self.route.source_event_id,
        )
        with self.uow.transaction() as scope:
            self.service.transition_route(
                "other",
                expected_revision=other.revision,
                state="paused",
                actor_id=CHANNEL_LOCAL_ACTOR,
                scope=scope,
            )
        self.assertIsNone(
            self.service.records.enabled_destination("plugin-a", "account-a", "Chat-a")
        )
        self.assertEqual(self.service.routes(limit=1, before=cursor), (self.route,))

    def test_concurrent_duplicate_admission_retains_one_receipt(self):
        from concurrent.futures import ThreadPoolExecutor

        from branespace.app.services.governance.remote_channels.queries import _channel_records

        self.enable()

        def admit(_):
            with (
                _channel_records(self.reopen(), readonly=False) as (authority, tx),
                tx.transaction() as scope,
            ):
                return authority.record_admission(
                    self.configuration.binding(
                        revision=self.route.revision, host_generation="generation-a"
                    ),
                    self.message,
                    not_before=self.now - timedelta(seconds=1),
                    now=self.now,
                    result_event_id=self.source.id,
                    scope=scope,
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(admit, range(2)))
        self.assertEqual(results, [self.source.id, self.source.id])
        events = self.service.events.list_events()
        self.assertEqual(
            sum(
                event.source == CHANNEL_EVENT_SOURCE and event.payload["kind"] == "admission"
                for event in events
            ),
            1,
        )


class SQLiteSelectedChannelRecordsTests(SelectedChannelRecordsContract, unittest.TestCase):
    def setUp(self):
        from tests.integration.substrate.persistence.test_conversation_storage import (
            SQLiteConversationStorageTests,
        )

        SQLiteConversationStorageTests.setUp(self)
        self.prepare_records()

    def reopen(self):
        from tests.integration.substrate.persistence.test_conversation_storage import (
            SQLiteConversationStorageTests,
        )

        return SQLiteConversationStorageTests.reopen(self)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedChannelRecordsTests(SelectedChannelRecordsContract, unittest.TestCase):
    def setUp(self):
        from tests.integration.substrate.persistence.test_conversation_storage import (
            PostgreSQLConversationStorageTests,
        )

        PostgreSQLConversationStorageTests.setUp(self)
        self.prepare_records()

    def reopen(self):
        from tests.integration.substrate.persistence.test_conversation_storage import (
            PostgreSQLConversationStorageTests,
        )

        return PostgreSQLConversationStorageTests.reopen(self)


if __name__ == "__main__":
    unittest.main()
