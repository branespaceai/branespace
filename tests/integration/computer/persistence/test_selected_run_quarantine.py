"""Server Job encodings and PostgreSQL quarantine against saved run-delegated evidence.

Existing SQLite/domain producers record the Job, intent and terminal without
invoking any computer provider. The disposable PostgreSQL copy proves only the
selected reader, not a PostgreSQL run-delegated execution writer.
"""

import json
import unittest
from unittest.mock import patch
from uuid import UUID

from branespace.app.services.computer_executions.direct.queries import (
    ComputerExecutionQueryUnavailableError,
    durable_quarantined_computer_resource_lock_ids,
)
from branespace.data_layer.common.agent_custody.computer.execution_records import (
    encode_canonical_json,
    recorded_job_actor,
)
from branespace.data_layer.common.agent_custody.terminal import runtime_batch
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.extensions.runtime import JOB_CREATED_EVENT_TYPE
from tests.integration.agents.runs.sequential.computer import (
    test_operation_sqlite_projection as run_evidence,
)
from tests.integration.substrate.restore.native import fixture


class RecordedJobEncodingTests(
    run_evidence._SequentialRunComputerOperationSQLiteFixture, unittest.TestCase
):
    def test_server_job_requires_exact_scalar_or_batch_encoding_and_unique_creation(self):
        make = run_evidence._agent_binding

        def unicode_binding(**kwargs):
            payload = dict(make(**kwargs).payload, model_id="modèle—🙂")
            return run_evidence.SequentialAgentRunBinding(payload)

        with patch.object(run_evidence, "_agent_binding", unicode_binding):
            setup = self._initialize_sequential_fixture(
                physical_resource_lock_id="sha256:" + "a" * 64, identity=1800
            )
        recorded = self._record_run_intent(setup)
        events = self.events.list_events()
        (created,) = (e for e in events if e.event_type == JOB_CREATED_EVENT_TYPE)
        intent = next(e for e in events if e.id == recorded.intent_event_id)
        metadata = created.payload["payload"]
        scalar = encode_canonical_json(metadata)
        batch = runtime_batch._json(metadata)
        self.assertNotEqual(batch, scalar)

        def actor(raw, matches=(created,)):
            row = dict(id=created.payload["job_id"], job_type="agent.run.v1", payload_json=raw)
            return recorded_job_actor(
                row, intent=recorded.intent, intent_event=intent, read_created=lambda **_: matches
            )

        for value in (scalar, batch):
            self.assertEqual(actor(value), intent.actor_id)
            self.assertIsNone(actor(value, (created, created)))
        self.assertIsNone(actor(batch.replace("\\u00e8", "è")))
        self.assertIsNone(actor(batch + " "))


class PostgreSQLSelectedRunQuarantineTests(fixture.PostgreSQLRestoreFixture):
    def setUp(self):
        super().setUp()
        self.evidence = run_evidence._SequentialRunComputerOperationSQLiteFixture()
        self.evidence.assertEqual = self.assertEqual
        self.evidence.setUp()
        self.addCleanup(self.evidence.tearDown)

    def operation(self, *, identity=1800, digit="a", terminal=False, actor="plugin.agent.example"):
        setup = self.evidence._initialize_sequential_fixture(
            physical_resource_lock_id="sha256:" + digit * 64, identity=identity
        )
        recorded = self.evidence._record_run_intent(setup)
        if terminal:
            self.evidence._terminalize_run_operation(recorded, actor_id=actor)
        return recorded

    def publish(self, *, fault=None):
        from psycopg import sql

        events = self.evidence.events.list_events()
        with self.provider(operator=True).session() as session, session.transaction():
            for event in events:
                if fault == "orphan_projection":
                    continue
                if fault == "missing_job_event" and event.event_type == JOB_CREATED_EVENT_TYPE:
                    continue
                actor = (
                    "plugin.forged"
                    if fault == "wrong_job_actor" and event.event_type == JOB_CREATED_EVENT_TYPE
                    else event.actor_id
                )
                with patch(
                    "branespace.data_layer.postgresql.substrate.events.uuid.uuid4",
                    return_value=UUID(event.id),
                ):
                    session.events.append(
                        event_type=event.event_type,
                        actor_id=actor,
                        source=event.source,
                        payload=event.payload,
                    )
            if fault == "duplicate_job_event":
                event = next(
                    event for event in events if event.event_type == JOB_CREATED_EVENT_TYPE
                )
                session.events.append(
                    event_type=event.event_type,
                    actor_id=event.actor_id,
                    source=event.source,
                    payload=event.payload,
                )
            for table in (
                "jobs",
                "agent_run_sequential_computer_operations",
                "computer_execution_physical_resource_reservations",
            ):
                if fault == "missing_job" and table == "jobs":
                    continue
                if (
                    fault in {"missing_operation", "no_projections"}
                    and table == "agent_run_sequential_computer_operations"
                ):
                    continue
                if (
                    fault in {"orphan_projection", "no_projections", "missing_operation"}
                    and table == "computer_execution_physical_resource_reservations"
                ):
                    continue
                for row in self.evidence.connection.execute(f"SELECT * FROM {table}").fetchall():
                    values = dict(row)
                    if fault == "stale_job" and table == "jobs":
                        payload = json.loads(values["payload_json"])
                        payload["authority_scope_digest"] = "sha256:" + "f" * 64
                        values["payload_json"] = json.dumps(
                            payload, sort_keys=True, separators=(",", ":")
                        )
                    session._connection.execute(
                        sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                            sql.Identifier(table),
                            sql.SQL(",").join(map(sql.Identifier, values)),
                            sql.SQL(",").join(sql.Placeholder() for _ in values),
                        ),
                        tuple(values.values()),
                    )

    def read(self):
        return durable_quarantined_computer_resource_lock_ids(
            home=None, storage_provider=self.provider()
        )

    def test_terminal_metadata_readers_preserve_operations_and_reservations(self):
        from branespace.kernel.ports.agents.sequential_computer_executions import (
            SequentialRunComputerExecutionPersistenceError,
        )

        unresolved = self.operation()
        completed = self.operation(identity=1900, digit="b", terminal=True)
        self.publish()
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            reader = session.sequential_computer_operations
            for recorded in (unresolved, completed):
                operation_id = recorded.intent.payload["operation_id"]
                lock_id = recorded.intent.payload["physical_resource_lock_id"]
                self.assertEqual(
                    reader.get_operation(operation_id),
                    self.evidence.run_operations.get_operation(operation_id),
                )
                self.assertEqual(
                    reader.get_physical_resource_reservation(lock_id),
                    self.evidence.run_operations.get_physical_resource_reservation(lock_id),
                )
            with self.assertRaises(SequentialRunComputerExecutionPersistenceError):
                reader.get_operation("invalid")
            with self.assertRaises(SequentialRunComputerExecutionPersistenceError):
                reader.get_physical_resource_reservation("invalid")
        with (
            self.provider().session() as session,
            self.provider().session() as other,
            patch.object(
                session.sequential_computer_operations, "_transactions", other.transactions
            ),
            self.assertRaises(SequentialRunComputerExecutionPersistenceError),
        ):
            session.sequential_computer_operations.get_operation(
                unresolved.intent.payload["operation_id"]
            )

    def test_exact_job_intent_terminal_releases_and_unresolved_run_remains(self):
        self.operation(terminal=True)
        unresolved = self.operation(identity=1900, digit="b")
        self.publish()
        self.assertEqual(self.read(), (unresolved.intent.payload["physical_resource_lock_id"],))
        self.assertEqual(
            self.read(), self.evidence.store.list_quarantining_physical_resource_lock_ids()
        )

    def test_missing_operation_and_reservation_do_not_release_canonical_intent(self):
        recorded = self.operation()
        self.publish(fault="missing_operation")
        self.assertEqual(self.read(), (recorded.intent.payload["physical_resource_lock_id"],))

    def test_exact_terminal_can_release_without_mutable_operation(self):
        self.operation(terminal=True)
        self.publish(fault="no_projections")
        self.assertEqual(self.read(), ())

    def test_missing_job_projection_retains_quarantine_after_terminal(self):
        recorded = self.operation(terminal=True)
        self.publish(fault="missing_job")
        self.assertEqual(self.read(), (recorded.intent.payload["physical_resource_lock_id"],))

    def test_stale_job_projection_retains_quarantine_after_terminal(self):
        recorded = self.operation(terminal=True)
        self.publish(fault="stale_job")
        self.assertEqual(self.read(), (recorded.intent.payload["physical_resource_lock_id"],))

    def test_missing_job_event_retains_quarantine_after_terminal(self):
        recorded = self.operation(terminal=True)
        self.publish(fault="missing_job_event")
        self.assertEqual(self.read(), (recorded.intent.payload["physical_resource_lock_id"],))

    def test_duplicate_job_event_retains_quarantine_after_terminal(self):
        recorded = self.operation(terminal=True)
        self.publish(fault="duplicate_job_event")
        self.assertEqual(self.read(), (recorded.intent.payload["physical_resource_lock_id"],))

    def test_wrong_job_actor_retains_quarantine_after_terminal(self):
        recorded = self.operation(terminal=True)
        self.publish(fault="wrong_job_actor")
        self.assertEqual(self.read(), (recorded.intent.payload["physical_resource_lock_id"],))

    def test_wrong_or_missing_terminal_actor_does_not_release_run_quarantine(self):
        first = self.operation(terminal=True, actor="plugin.forged")
        second = self.operation(identity=1900, digit="b", terminal=True, actor=None)
        self.publish()
        self.assertEqual(
            self.read(),
            tuple(item.intent.payload["physical_resource_lock_id"] for item in (first, second)),
        )
        self.assertEqual(
            self.read(), self.evidence.store.list_quarantining_physical_resource_lock_ids()
        )

    def test_common_reservation_retains_lock_after_exact_terminal(self):
        recorded = self.operation(terminal=True)
        self.publish()
        self.assertEqual(self.read(), ())
        value = recorded.operation
        with self.provider(operator=True).session() as session, session.transaction():
            session._connection.execute(
                "INSERT INTO computer_execution_physical_resource_reservations "
                "(physical_resource_lock_id,operation_schema_id,operation_id,reserved_at) VALUES (%s,%s,%s,%s)",
                (
                    value.payload["physical_resource_lock_id"],
                    value.payload["schema_id"],
                    value.operation_id,
                    value.payload["created_at"],
                ),
            )
        self.assertEqual(self.read(), (recorded.intent.payload["physical_resource_lock_id"],))

    def test_orphan_intact_run_projection_retains_lock_and_malformed_is_unavailable(self):
        recorded = self.operation()
        self.publish(fault="orphan_projection")
        self.assertEqual(self.read(), (recorded.intent.payload["physical_resource_lock_id"],))
        with self.provider(operator=True).session() as session, session.transaction():
            session._connection.execute(
                "UPDATE agent_run_sequential_computer_operations SET binding_digest='malformed' WHERE operation_id=%s",
                (recorded.operation.operation_id,),
            )
        with self.assertRaises(ComputerExecutionQueryUnavailableError):
            self.read()

    def test_duplicate_terminal_facts_never_release_an_ambiguous_run(self):
        recorded = self.operation(terminal=True)
        self.publish()
        event = next(
            event
            for event in self.evidence.events.list_events()
            if event.event_type == SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE
        )
        with self.provider(operator=True).session() as session, session.transaction():
            session.events.append(
                event_type=event.event_type,
                actor_id=event.actor_id,
                source=event.source,
                payload=event.payload,
            )
        self.assertEqual(self.read(), (recorded.intent.payload["physical_resource_lock_id"],))
