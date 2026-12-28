from __future__ import annotations

import os
import shutil
import tempfile
import threading
import unittest
from contextlib import ExitStack, closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

from branespace.app.services.governance.remote_channels.queries import _channel_records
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
)
from branespace.kernel.domain.governance.channel_transport import ChannelIncomingText
from branespace.kernel.domain.governance.remote_channels import (
    CHANNEL_EVENT_SOURCE,
    CHANNEL_LOCAL_ACTOR,
    ChannelRouteConfiguration,
    RemoteChannelUnavailable,
)
from branespace.kernel.services.permissions.remote_channels import RemoteChannelAuthority
from tests.integration.substrate.persistence import test_conversation_storage as storage


def compose(connection):
    uow = SQLiteUnitOfWork(connection)
    return RemoteChannelAuthority(
        SQLiteRemoteChannelRecords(connection),
        SQLiteEventStore(connection),
        SQLiteBraneStore(connection),
        SQLiteRelationStore(connection),
        uow,
    ), uow


class ChannelRecordsContract:
    def prepare_route(self):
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
            self.service.branes.create_brane(
                brane_id="session-a",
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

    def admit_source(self, authority, scope):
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

    def _local_transition(self, route_id, *, expected_revision, state, scope):
        return self.service.transition_route(
            route_id,
            expected_revision=expected_revision,
            state=state,
            actor_id=CHANNEL_LOCAL_ACTOR,
            scope=scope,
        )

    def enable(self):
        with self.uow.transaction() as scope:
            self.route = self._local_transition(
                self.route.configuration.route_id,
                expected_revision=self.route.revision,
                state="enabled",
                scope=scope,
            )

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
            self._local_transition("route-a", expected_revision=1, state="paused", scope=scope)
        self.assertEqual(self.service.routes(), (self.route,))
        self.assertEqual(len(self.service.relations.list_relations_for_brane("route-a")), 2)

    def test_inflight_delivery_can_settle_after_revocation_without_reactivation(self):
        self.enable()
        intent = self.begin()
        with self.uow.transaction() as scope:
            self.route = self._local_transition(
                "route-a", expected_revision=self.route.revision, state="revoked", scope=scope
            )
        self.finish(intent.delivery.delivery_id, "accepted")
        with self.assertRaises(RemoteChannelUnavailable):
            self.begin(chunk=1)
        with self.assertRaises(RemoteChannelUnavailable):
            self.enable()
        self.assertEqual(self.service.route("route-a").state, "revoked")


class ChannelRecordTests(ChannelRecordsContract, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = cls.enterClassContext(tempfile.TemporaryDirectory())
        cls.baseline = Path(folder) / "baseline.sqlite3"
        with closing(connect_database(cls.baseline)) as connection:
            run_migrations(connection, load_migrations())

    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(folder) / "channels.sqlite3"
        shutil.copyfile(self.baseline, self.path)
        self.connection = self.enterContext(closing(connect_database(self.path)))
        self.service, self.uow = compose(self.connection)
        self.prepare_route()

    def test_restart_preserves_pending_send_without_replay_authority(self):
        self.enable()
        initial = self.begin()
        self.assertTrue(initial.fresh)
        with closing(connect_database(self.path)) as reopened:
            service, uow = compose(reopened)
            again = self.begin(service=service, uow=uow)
            self.assertFalse(again.fresh)
            self.assertEqual(again.delivery, initial.delivery)
            self.assertEqual(again.delivery.state, "dispatching")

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
                    outcomes.append(self.admit_source(service, scope))
            except Exception as exc:
                failures.append(type(exc).__name__)
            finally:
                connection.close()

        threads = [threading.Thread(target=admit) for _ in range(2)]
        with ExitStack() as workers:
            for thread in threads:
                thread.start()
                workers.callback(thread.join, timeout=5)
            barrier.wait(timeout=3)
        self.assertFalse(any(thread.is_alive() for thread in threads))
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


class SelectedChannelRecordsContract(ChannelRecordsContract):
    def setUp(self):
        self.storage_fixture.setUp(self)
        self.service, self.uow = self.enterContext(_channel_records(self.provider, readonly=False))
        self.prepare_route()

    def reopen(self):
        return self.storage_fixture.reopen(self)

    def test_reopen_preserves_unknown_delivery_without_replay(self):
        self.enable()
        first = self.begin()
        self.finish(first.delivery.delivery_id, "outcome_unknown")
        with _channel_records(self.reopen(), readonly=False) as (authority, tx):
            again = self.begin(service=authority, uow=tx)
            self.assertFalse(again.fresh)
            self.assertEqual(again.delivery.state, "outcome_unknown")
            with self.assertRaises(RemoteChannelUnavailable):
                self.begin(service=authority, uow=tx, chunk=1)

    def test_concurrent_duplicate_admission_retains_one_receipt(self):
        from concurrent.futures import ThreadPoolExecutor

        self.enable()

        def admit(_):
            with (
                _channel_records(self.reopen(), readonly=False) as (authority, tx),
                tx.transaction() as scope,
            ):
                return self.admit_source(authority, scope)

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
    storage_fixture = storage.SQLiteConversationStorageTests


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedChannelRecordsTests(SelectedChannelRecordsContract, unittest.TestCase):
    storage_fixture = storage.PostgreSQLConversationStorageTests


if __name__ == "__main__":
    unittest.main()
