"""Existing application contracts against Oracle, with native corruption fixtures."""

import json
import re
import shutil
import socket
import tempfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.backup_objects import capture_objects
from branespace.data_layer.oracle.runtime.objects import capture_object_roster
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.agents.function_tool_preparation.storage import fixture as profile_fixture
from tests.integration.agents.function_tool_preparation.storage.test_intake import IntakeContract
from tests.integration.agents.pending_inputs.test_managed_storage import (
    ManagedQueueInspectionContract,
)
from tests.integration.agents.pending_inputs.test_queue import PersonalPendingContract
from tests.integration.agents.pending_inputs.test_scheduled_tasks import ScheduledDeletionContract
from tests.integration.agents.runs.lifecycle.test_managed_execution_http import (
    ManagedContextualHttpContract,
)
from tests.integration.agents.runs.sequential.storage.test_computer_operations import (
    SelectedComputerOperationContract,
)
from tests.integration.domain_records.test_selected_records import SelectedRecordContract
from tests.integration.extensions.catalogs.test_selected_catalog_journal import (
    SelectedCatalogJournalContract,
)
from tests.integration.governance.managed_service.test_metadata_inspection import (
    ManagedMetadataInspectionContract,
)
from tests.integration.governance.managed_service.test_queue_http import QueueHttpContract
from tests.integration.memory.revectorization_storage.test_selected_authorizations import (
    SelectedAuthorizationContract as MemoryAuthorizationContract,
)
from tests.integration.substrate.restore.native import test_record_objects as record_scenario
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.oracle.test_relevance_contracts import (
    SelectedOracleFixture,
)


def native_fixture_execute(session, statement, values=()):
    from branespace.data_layer.oracle.database.statements import execute, numbered_bindings

    # Only the closed fixture statements use these scalar placeholders. This is
    # test-data corruption, not a production SQL compatibility layer.
    statement = statement.replace("mode =", '"MODE" =')
    before, separator, predicate = statement.partition(" WHERE ")
    if separator:
        predicate = re.sub(
            r"\b(relation_type|brane_type)='([^']+)'",
            lambda match: f"DBMS_LOB.COMPARE({match[1]},'{match[2]}')=0",
            predicate,
        )
        statement = before + separator + predicate
    parts = statement.replace("%s", "?").split("?")
    assert len(parts) == len(values) + 1
    native = parts[0] + "".join(f":{index}" + part for index, part in enumerate(parts[1:], 1))
    return execute(session._connection, native, numbered_bindings(values))


class OracleDomainRecordContractTests(SelectedRecordContract, SelectedOracleFixture):
    def test_http_read_uses_native_fields_without_decoding_the_retained_document(self):
        from branespace.data_layer.oracle.substrate.content import (
            OracleStructuredContentStore,
        )

        self.prepare()
        created, _ = self.create()
        with patch.object(
            OracleStructuredContentStore, "read", side_effect=AssertionError("JSON document read")
        ):
            response = self.send("read", record_id=created["record_id"])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["document"]["title"], "Private selected item")

    def edit_projection(self, statement, values):
        if statement.startswith("UPDATE command_idempotency "):
            statement = statement.replace(
                "idempotency_key=?", "DBMS_LOB.COMPARE(idempotency_key,?)=0"
            )
            statement = statement.replace(
                "command_name='domain.record.create'",
                "DBMS_LOB.COMPARE(command_name,'domain.record.create')=0",
            )
        with self.storage.session() as session, session.transaction():
            native_fixture_execute(session, statement, values)

    def assert_native_constraint_error(self, error):
        seen = set()
        while error is not None and id(error) not in seen:
            seen.add(id(error))
            if error.args and getattr(error.args[0], "code", None) in (2291, 2292, 20071):
                return
            error = error.__cause__ or error.__context__
        self.fail("A native Oracle integrity constraint must reject this write.")


class OracleComputerOperationContractTests(
    SelectedComputerOperationContract, SelectedOracleFixture
):
    fixture_execute = staticmethod(native_fixture_execute)

    def setUp(self):
        super().setUp()
        self.arrange_operations()

    def test_job_creation_lookup_seeks_and_keeps_duplicate_evidence(self):
        from branespace.data_layer.oracle.computer.quarantine import OracleComputerQuarantineReader

        with self.storage.session() as session, session.transaction():
            reader = OracleComputerQuarantineReader(session._connection, session.transactions)
            first = reader._canonical_job_created_events(job_id=self.claim.job.id)
            self.assertEqual(len(first), 1)
            event = first[0]
            session.events.append(
                event_type=event.event_type,
                actor_id=event.actor_id,
                source=event.source,
                payload=event.payload,
            )
            self.assertEqual(len(reader._canonical_job_created_events(job_id=self.claim.job.id)), 2)
        with self.native.admin() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT p.operation,p.options,p.object_name FROM v$sql s JOIN v$sql_plan p "
                "ON p.sql_id=s.sql_id AND p.child_number=s.child_number "
                "WHERE s.parsing_schema_name=:owner AND s.sql_text LIKE :prefix",
                owner=self.operator.namespace,
                prefix="SELECT /*+ INDEX(events events_job_identity) */%",
            )
            plan = cursor.fetchall()
        self.assertTrue(
            any(
                operation == "INDEX" and options == "RANGE SCAN" and name == "EVENTS_JOB_IDENTITY"
                for operation, options, name in plan
            ),
            plan,
        )
        self.assertFalse(any("FULL" in (options or "") for _, options, _ in plan), plan)

    def test_bound_move_prefix_keeps_exact_limits_and_fresh_rows(self):
        from types import SimpleNamespace

        from branespace.data_layer.common.agent_custody.currentness.parents import _parts, _read
        from branespace.data_layer.common.transactions.query_parts import statement
        from branespace.kernel.domain.extensions.runtime import MoveState

        request = SimpleNamespace(
            job_id=self.claim.job.id,
            run_id=self.claim.run.id,
            delegation_id=self.claim.delegation.delegation_id,
        )
        shapes = set()
        with self.storage.session() as session, session.transaction() as scope:
            for count in (1, 2, 3):
                move = session.runtime_commands.create_move_in_current_transaction(
                    scope=scope,
                    run_id=request.run_id,
                    move_type="fixture.prefix",
                    payload={},
                    actor_id="fixture.prefix",
                )
                for state in (MoveState.RUNNING, MoveState.COMPLETED):
                    session.runtime_commands.transition_move_in_current_transaction(
                        scope=scope,
                        move_id=move.id,
                        state=state,
                        actor_id="fixture.prefix",
                    )
                for limit in (1, 2, 3):
                    request.prefix_read_limit = limit
                    sql, parameters = statement(
                        (_parts(request, "oracle")[-1],), dialect="oracle", maximum_rows=limit
                    )
                    shapes.add(sql)
                    rows = _read(
                        session._connection, sql, parameters, dialect="oracle", bound=limit
                    )
                    self.assertEqual(
                        sorted(row["record_position"] for row in rows),
                        list(range(1, min(count, limit) + 1)),
                    )
        self.assertEqual(len(shapes), 1)


class OracleFunctionToolIntakeTests(IntakeContract, SelectedOracleFixture):
    engine = "oracle"

    def setUp(self):
        super().setUp()
        self.provider = self.storage
        del self.binding
        profile_fixture.arrange(self)

    def reopen(self):
        return self.storage


class OraclePendingInputContractTests(PersonalPendingContract, SelectedOracleFixture):
    placeholder = "?"
    fixture_execute = staticmethod(native_fixture_execute)

    def setUp(self):
        super().setUp()
        self.initialize()

    def test_scoped_queue_uses_session_and_identity_seeks(self):
        record = self.record()
        with self.transaction() as (_, store, __):
            store.put(record, content=self.input_content)
            self.assertEqual(store.list(record.session_id), (record,))
            self.assertIsNone(store.active_route(record.session_id))
            self.assertEqual(store.sessions(), (record.session_id,))
        with self.native.admin() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT p.operation,p.options,p.object_name FROM v$sql s JOIN v$sql_plan p "
                "ON p.sql_id=s.sql_id AND p.child_number=s.child_number "
                "WHERE s.parsing_schema_name=:owner AND s.sql_text LIKE :prefix",
                owner=self.operator.namespace,
                prefix="WITH candidates AS (%",
            )
            plan = cursor.fetchall()
        indexes = {name for operation, _, name in plan if operation == "INDEX"}
        self.assertTrue(
            {
                "EVENTS_CORRELATION_SESSION_ID",
                "EVENTS_CORRELATION_INPUT_ID",
                "EVENTS_CORRELATION_ATTEMPT_ID",
            }
            <= indexes,
            plan,
        )
        self.assertFalse(
            any(
                "FULL" in (options or "")
                and (
                    name == "EVENTS"
                    or name
                    in {
                        "EVENTS_CORRELATION_SESSION_ID",
                        "EVENTS_CORRELATION_INPUT_ID",
                        "EVENTS_CORRELATION_ATTEMPT_ID",
                    }
                )
                for operation, options, name in plan
            ),
            plan,
        )


class OracleCatalogJournalContractTests(SelectedCatalogJournalContract, SelectedOracleFixture):
    expected_commit_cleanup_error = "Oracle storage cleanup is unconfirmed."

    def setUp(self):
        super().setUp()
        del self.binding
        self.database_address = (self.runtime.host, self.runtime.port)
        self.provider = self.storage
        self.initialize()

    def reopen(self):
        return self.storage

    def test_saved_readiness_seeks_reservations_by_catalog_operation(self):
        self.prepare()
        observed, revision = self.observe()
        self.assertEqual(
            self.read("saved_observation_with_readiness", revision), (observed, revision, observed)
        )
        with self.native.admin() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT p.operation,p.options,p.object_name,p.object_alias FROM v$sql s JOIN v$sql_plan p "
                "ON p.sql_id=s.sql_id AND p.child_number=s.child_number "
                "WHERE s.parsing_schema_name=:owner "
                "AND s.sql_text LIKE :prefix",
                owner=self.operator.namespace,
                prefix="SELECT%later.sequence FROM events later%",
            )
            plan = cursor.fetchall()
        self.assertTrue(
            any(
                operation == "INDEX"
                and options == "RANGE SCAN"
                and name == "EVENTS_CATALOG_OPERATION_IDENTITY"
                for operation, options, name, _ in plan
            ),
            plan,
        )
        self.assertFalse(
            any(
                "FULL" in (options or "") and (alias or "").startswith('"RESERVED"@')
                for _, options, _, alias in plan
            ),
            plan,
        )

    def test_foreign_and_late_participant_changes_cannot_escape_the_envelope(self):
        from dataclasses import replace

        # This adversarial case needs two independent writers. A single native
        # connection owner correctly rejects that before the substitution.
        with patch.object(self, "storage", replace(self.storage, connection_owner=None)):
            super().test_foreign_and_late_participant_changes_cannot_escape_the_envelope()

    def test_catalog_graph_uses_keyed_participant_reads(self):
        self.prepare()
        observed, revision = self.observe()
        self.assertEqual(self.read("historical_observation_at", revision), observed)
        with self.native.admin() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT p.operation,p.options,p.object_name FROM v$sql s JOIN v$sql_plan p "
                "ON p.sql_id=s.sql_id AND p.child_number=s.child_number "
                "WHERE s.parsing_schema_name=:owner AND s.sql_text LIKE :prefix",
                owner=self.operator.namespace,
                prefix="WITH cg_history AS%",
            )
            plan = cursor.fetchall()
        self.assertTrue(plan)
        self.assertFalse(
            any(
                operation == "TABLE ACCESS"
                and options == "FULL"
                and name in {"BRANES", "EVENTS", "RELATIONS", "RELATION_PARTICIPANTS"}
                for operation, options, name in plan
            ),
            plan,
        )

    def raw(self, statement, parameters):
        with self.reopen().session() as session, session.transaction():
            native_fixture_execute(session, statement, parameters)

    def no_remote_resolution(self, diagnostic):
        resolve = socket.getaddrinfo

        def only_database(host, port, *args, **kwargs):
            if (host, port) != self.database_address:
                raise AssertionError(diagnostic)
            return resolve(host, port, *args, **kwargs)

        return patch("socket.getaddrinfo", side_effect=only_database)


class OracleMemoryAuthorizationContractTests(MemoryAuthorizationContract, SelectedOracleFixture):
    def setUp(self):
        super().setUp()
        self.provider = self.storage

    def reopen(self):
        return self.storage


class OracleManagedContextualHttpTests(ManagedContextualHttpContract, OracleRestoreFixture):
    def prepare_storage(self):
        native = OracleRestoreFixture()
        self.addCleanup(native.doCleanups)
        native.setUp()
        self.provider = native.provider()
        self.operator_provider = native.provider(operator=True)
        self.namespace = native.namespace


class OracleRecordContentBackupTests(OracleRestoreFixture):
    prepare_record_schema = SelectedRecordContract.prepare_record_schema
    arrange = record_scenario.PostgreSQLRecordObjectBackupTests.arrange
    prepare = record_scenario.PostgreSQLRecordObjectBackupTests.prepare
    create = record_scenario.PostgreSQLRecordObjectBackupTests.create
    send = record_scenario.PostgreSQLRecordObjectBackupTests.send
    current = record_scenario.PostgreSQLRecordObjectBackupTests.current
    record_versions = record_scenario.PostgreSQLRecordObjectBackupTests.record_versions
    database_document = record_scenario.PostgreSQLRecordObjectBackupTests.database_document

    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        self.storage = self.provider()
        self.prepare()

    @contextmanager
    def snapshot(self):
        history = self.enroll()
        self.storage = self.provider(history)
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            yield snapshot

    def test_historical_and_tombstoned_documents_are_database_data_without_plugin_files(self):
        first, current = self.record_versions()
        self.assertEqual(
            self.send(
                "tombstone",
                action_id=str(uuid4()),
                record_id=current.record_id,
                expected_revision=2,
            ).status_code,
            200,
        )
        shutil.rmtree(self.root)
        directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "archive"
        directory.mkdir(mode=0o700)
        with self.snapshot() as snapshot:
            roster = capture_object_roster(snapshot)
            self.assertEqual(roster, ())
            self.assertEqual(capture_objects(self.home, directory, roster).object_count, 0)
        for row, title in ((first, "Original record"), (current, "Revised record")):
            self.assertEqual(json.loads(self.database_document(row))["value"]["title"], title)
            self.assertFalse(self.objects.exists(ObjectId(row.content_object_id)))

    def test_native_foreign_key_protects_historical_database_reference(self):
        first, _ = self.record_versions()
        with (
            self.assertRaises(Exception) as caught,
            self.storage.session() as session,
            session.transaction() as scope,
        ):
            session.structured_content.remove_references(
                brane_id=first.current_version_brane_id, scope=scope
            )
        OracleDomainRecordContractTests.assert_native_constraint_error(self, caught.exception)
        with self.snapshot() as snapshot:
            self.assertEqual(capture_object_roster(snapshot), ())

    def test_missing_historical_graph_relation_blocks_capture_despite_database_body(self):
        first, _ = self.record_versions()
        with self.storage.session() as session, session.transaction():
            native_fixture_execute(
                session,
                "DELETE FROM relations WHERE id IN (SELECT relation_id FROM relation_participants "
                "WHERE role='content' AND target_type='object' AND target_id=?)",
                (first.content_object_id,),
            )
        with self.snapshot() as snapshot, self.assertRaises(CoreStorageUnavailable):
            capture_object_roster(snapshot)


class OracleScheduledDeletionTests(ScheduledDeletionContract, SelectedOracleFixture):
    fixture_execute = staticmethod(native_fixture_execute)

    def setUp(self):
        super().setUp()
        self.prepare_deletion(self.storage)


class OracleSessionTitlePageTests(SelectedOracleFixture):
    def test_first_submission_page_preserves_native_content_and_bounds(self):
        from tests.support.agents.runs.session_service import verify_native_session_title_page

        verify_native_session_title_page(self, self.storage, self.home)


class OracleIntakeProjectionTests(SelectedOracleFixture):
    families = (
        (
            "routing",
            "attempt_id",
            "kernel.profile_routing.attempt.updated",
            "kernel.profile_routing",
            "cancelled",
        ),
        (
            "pending",
            "input_id",
            "kernel.conversation_inputs.updated",
            "kernel.conversation_inputs",
            "removed",
        ),
        (
            "occurrence",
            "occurrence_id",
            "kernel.scheduling.occurrence",
            "kernel.scheduling",
            "skipped",
        ),
    )

    def conversation(self):
        from datetime import UTC, datetime

        from branespace.app.services.agents.sessions.lifecycle.storage import create_conversation

        return create_conversation(
            clock=lambda: datetime(2026, 10, 5, 12, tzinfo=UTC),
            authority_scope="proof",
            idempotency_key=str(uuid4()),
            actor_id="local.node.operator",
            origin="local.http",
            provider=self.storage,
        )[0].conversation_id

    @staticmethod
    def seed_route(session, scope, conversation, *, terminal=True):
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.kernel.domain.agents.routing.attempts import (
            ROUTING_ATTEMPT_BRANE,
            RoutingAttempt,
        )
        from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

        store = session.routing_attempts
        record = RoutingAttempt(
            attempt_id=str(uuid4()),
            session_id=conversation,
            router_profile_id="preset_" + "a" * 32,
            router_profile_revision="rev_" + "a" * 32,
            request_key_digest="sha256:" + uuid4().hex * 2,
            request_digest="sha256:" + "b" * 64,
            submitted_content_object_id="c" * 64,
        )
        event = store._append(record)
        session.branes.create_brane(
            brane_id=record.attempt_id, brane_type=ROUTING_ATTEMPT_BRANE, source_event_id=event.id
        )
        execute(
            session._connection,
            "INSERT INTO conversation_routing_attempts(attempt_id,conversation_id,"
            "request_key_digest,state,revision,turn_id,latest_event_id,payload_json) "
            "VALUES(:1,:2,:3,:4,:5,:6,:7,:8)",
            (
                record.attempt_id,
                conversation,
                record.request_key_digest,
                record.state,
                record.revision,
                None,
                event.id,
                canonical_json_bytes(record.payload()).decode(),
            ),
        )
        store._create_relation(record, "conversation", conversation, event.id)
        return store.advance(record, scope=scope, state="cancelled") if terminal else record

    @staticmethod
    def append_raw(
        connection,
        family,
        identity,
        conversation,
        state="pending",
        *,
        actor="local.node.operator",
        raw=None,
    ):
        from branespace.data_layer.oracle.database.statements import execute, row

        _, key, event_type, source, _ = family
        event_id = str(uuid4())
        execute(
            connection,
            "INSERT INTO events(id,event_type,actor_id,source,payload_json) VALUES(:1,:2,:3,:4,:5)",
            (
                event_id,
                event_type,
                actor,
                source,
                raw or json.dumps({key: identity, "session_id": conversation, "state": state}),
            ),
            clob_parameters=("5",),
        )
        return row(connection, "SELECT id,sequence FROM events WHERE id=:1", (event_id,))

    @staticmethod
    def head(connection, identity):
        from branespace.data_layer.oracle.database.statements import row

        return row(
            connection, "SELECT * FROM conversation_intake_heads WHERE record_id=:1", (identity,)
        )

    def test_terminal_history_keeps_direct_guard_bounded_and_owner_get_exact(self):
        from branespace.data_layer.oracle.agents.conversations import intake
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.kernel.domain.agents.routing.attempts import RoutingAttemptConflict

        conversation, prior, measured = self.conversation(), 0, []
        with self.storage.session() as session:
            for target in (1, 32, 512):
                with session.transaction() as scope:
                    for _ in range(prior, target):
                        route = self.seed_route(session, scope, conversation)
                    self.assertEqual(session.routing_attempts.get(route.attempt_id), route)
                prior = target
                with session.transaction() as scope:
                    session.require_participants(scope)
                    with patch.object(intake, "native_rows", wraps=intake.native_rows) as reads:
                        session.intake.require_direct_submission_available(
                            conversation, "direct", scope=scope
                        )
                    measured.append((target, reads.call_count))
                    self.assertEqual(reads.call_count, 4)
            with session.transaction() as scope:
                self.assertEqual(session.intake._facts(conversation), ([], [[], [], []]))
                events, projected = session.intake._facts(
                    conversation, claims={"routing": route.attempt_id}
                )
                self.assertEqual(len(events), 1)
                self.assertEqual(projected[0][0]["attempt_id"], route.attempt_id)
                execute(
                    session._connection,
                    "UPDATE branes SET brane_type='fixture.changed' WHERE id=:1",
                    (route.attempt_id,),
                )
                session.intake.require_direct_submission_available(
                    conversation, "direct", scope=scope
                )
                with self.assertRaises(RoutingAttemptConflict):
                    session.routing_attempts.get(route.attempt_id)
        print({"oracle_intake_application_candidate_reads": measured})

    def test_missing_projection_scope_drift_and_unknown_candidates_refuse_admission(self):
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.kernel.domain.agents.routing.attempts import RoutingAttemptConflict
        from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict
        from branespace.kernel.domain.agents.sessions.session_turns import (
            AgentSessionTurnValidationError,
        )

        first, second, unknown = (self.conversation() for _ in range(3))
        with self.storage.session() as session, session.transaction() as scope:
            route = self.seed_route(session, scope, first, terminal=False)
            self.assertEqual(session.routing_attempts.get(route.attempt_id), route)
            with (
                self.assertRaisesRegex(RuntimeError, "rollback projection"),
                session.transactions.savepoint(),
            ):
                execute(
                    session._connection,
                    "DELETE FROM conversation_routing_attempts WHERE attempt_id=:1",
                    (route.attempt_id,),
                )
                with self.assertRaises((RoutingAttemptConflict, AgentSessionTurnValidationError)):
                    session.intake.require_direct_submission_available(first, "direct", scope=scope)
                raise RuntimeError("rollback projection")
            self.assertEqual(session.routing_attempts.get(route.attempt_id), route)
            payload = route.payload()
            payload.update(session_id=second, state="cancelled", revision=2)
            session.events.append(
                event_type=self.families[0][2],
                source=self.families[0][3],
                actor_id="local.node.operator",
                payload=payload,
            )
            for conversation in (first, second):
                with self.assertRaises((RoutingAttemptConflict, AgentSessionTurnValidationError)):
                    session.intake.require_direct_submission_available(
                        conversation, "direct", scope=scope
                    )
            for _ in range(3):
                session.events.append(
                    event_type=self.families[0][2],
                    source=self.families[0][3],
                    actor_id="local.node.operator",
                    payload={"attempt_id": str(uuid4()), "session_id": unknown, "state": "unknown"},
                )
            with self.assertRaises(PendingInputConflict):
                session.intake.require_direct_submission_available(unknown, "direct", scope=scope)

    def test_typed_selectors_protected_heads_and_missing_head_preserve_fail_closed_behavior(self):
        from oracledb import DatabaseError

        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute, rows
        from branespace.data_layer.oracle.runtime.privileges import require_runtime_privileges
        from branespace.plugin_api.infrastructure.core_storage_v1 import StorageSetupProbeFailure

        conversation = str(uuid4())
        with open_connection(self.runtime) as connection:
            for family in self.families:
                identity = str(uuid4())
                first = self.append_raw(connection, family, identity, conversation)
                self.append_raw(connection, family, identity, conversation, family[-1])
                selected = self.head(connection, identity)
                self.assertEqual((selected["invalid"], selected["candidate"]), (0, 0))
                self.assertEqual(selected["first_event_id"], first["id"])
                # Duplicate scope selectors cannot erase the prior canonical
                # owner's scope, whichever occurrence Oracle selects.
                raw = (
                    json.dumps(
                        {family[1]: identity, "session_id": str(uuid4()), "state": family[-1]}
                    )[:-1]
                    + ',"session_id":'
                    + json.dumps(conversation)
                    + "}"
                )
                self.append_raw(connection, family, identity, conversation, raw=raw)
                selected = self.head(connection, identity)
                self.assertEqual((selected["invalid"], selected["candidate"]), (1, 1))
                self.assertEqual(selected["origin_session_id"], conversation)
            duplicate = str(uuid4())
            self.append_raw(
                connection,
                self.families[0],
                duplicate,
                conversation,
                raw=json.dumps(
                    {"attempt_id": duplicate, "session_id": conversation, "state": "cancelled"}
                )[:-1]
                + ',"state":"cancelled"}',
            )
            self.assertEqual(self.head(connection, duplicate)["invalid"], 1)
            for value in ("界" * 5000, [str(uuid4())], 12, None):
                self.append_raw(connection, self.families[0], value, conversation, "cancelled")
            malformed = rows(
                connection,
                "SELECT invalid,candidate FROM conversation_intake_heads WHERE record_id IS NULL",
            )
            self.assertEqual(len(malformed), 4)
            self.assertTrue(
                all((item["invalid"], item["candidate"]) == (1, 1) for item in malformed)
            )
            for statement in (
                "UPDATE conversation_intake_heads SET candidate=0",
                "DELETE FROM conversation_intake_heads",
            ):
                with self.assertRaises(DatabaseError):
                    execute(connection, statement)
            connection.commit()
        with open_connection(self.operator) as connection:
            execute(
                connection, "DELETE FROM conversation_intake_heads WHERE record_id=:1", (duplicate,)
            )
            connection.commit()
        with open_connection(self.runtime) as connection:
            before = rows(connection, "SELECT MAX(sequence) AS head FROM events")
            with self.assertRaises(DatabaseError):
                self.append_raw(connection, self.families[0], duplicate, conversation, "cancelled")
            self.assertEqual(rows(connection, "SELECT MAX(sequence) AS head FROM events"), before)
            connection.rollback()
        for privilege in (
            "EXECUTE ON intake_head_event",
            "UPDATE(candidate) ON conversation_intake_heads",
        ):
            with open_connection(self.operator) as connection:
                execute(connection, f'GRANT {privilege} TO "{self.runtime.user}"')
            try:
                with (
                    open_connection(self.runtime) as connection,
                    self.assertRaises(StorageSetupProbeFailure),
                ):
                    require_runtime_privileges(connection, self.runtime)
            finally:
                with open_connection(self.operator) as connection:
                    # Oracle revokes the entire UPDATE privilege, including its column grant.
                    revoke = (
                        "UPDATE ON conversation_intake_heads"
                        if privilege.startswith("UPDATE")
                        else privilege
                    )
                    execute(connection, f'REVOKE {revoke} FROM "{self.runtime.user}"')

    def test_forward_backfill_preserves_intermediate_scope_and_actor_drift(self):
        from branespace.data_layer.oracle.database import connection as connections
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.locks import session_lock
        from branespace.data_layer.oracle.database.migrations import (
            load_migrations,
            run_forward_migrations,
        )
        from branespace.data_layer.oracle.database.schema import _claim
        from tests.support.substrate.oracle_identity import initialize_fixture

        native = initialize_fixture(self, initialize=False)
        previous = tuple(item for item in load_migrations() if item.version < "0031.")
        conversation, other = str(uuid4()), str(uuid4())
        with (
            open_connection(native.owner, namespace_required=False) as connection,
            session_lock(connection, native.owner.namespace, "initialization") as custody,
        ):
            _claim(connection, native.identity, previous)
            with patch.object(
                connections,
                "_SUBSTRATE_TABLES",
                connections._SUBSTRATE_TABLES
                - {"CONVERSATION_INTAKE_HEADS", "NOTIFICATION_PROJECTION_STATE"},
            ):
                run_forward_migrations(
                    connection, require_custody=custody.require_held, migrations=previous
                )
            identities = []
            for family in self.families:
                identity = str(uuid4())
                first = self.append_raw(connection, family, identity, conversation)
                self.append_raw(connection, family, identity, other)
                self.append_raw(connection, family, identity, conversation, family[-1])
                identities.append((identity, first))
            stable = str(uuid4())
            self.append_raw(connection, self.families[0], stable, conversation)
            self.append_raw(connection, self.families[0], stable, conversation, "cancelled")
            actor = str(uuid4())
            self.append_raw(
                connection, self.families[1], actor, conversation, actor="principal-one"
            )
            self.append_raw(
                connection, self.families[1], actor, conversation, actor="principal-two"
            )
            self.append_raw(
                connection, self.families[1], actor, conversation, "removed", actor="principal-one"
            )
            connection.commit()
            run_forward_migrations(connection, require_custody=custody.require_held)
            for identity, first in identities:
                selected = self.head(connection, identity)
                self.assertEqual((selected["invalid"], selected["candidate"]), (1, 1))
                self.assertEqual(selected["first_event_id"], first["id"])
                self.assertEqual(
                    (selected["origin_session_id"], selected["session_id"]),
                    (conversation, conversation),
                )
            self.assertEqual(self.head(connection, stable)["candidate"], 0)
            self.assertEqual(self.head(connection, actor)["invalid"], 1)
            self.append_raw(connection, self.families[0], stable, conversation)
            self.assertEqual(self.head(connection, stable)["candidate"], 1)
            connection.rollback()

    def test_identity_indexes_roundtrip_native_ddl_and_preserve_full_typed_hashes(self):
        from hashlib import sha256

        from branespace.data_layer.oracle.database.catalog import identifier, require_catalog
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute, row, rows
        from branespace.data_layer.oracle.runtime.archive import compile_recovered_schema

        with open_connection(self.operator) as connection:
            for kind, key, *_ in self.families:
                documents = ({},) + tuple(
                    {key: value}
                    for value in (
                        None,
                        "",
                        "record",
                        12,
                        True,
                        ["record", 12],
                        {"nested": ["record", None]},
                        "界" * 5000,
                    )
                )
                for ordinal, document in enumerate(documents):
                    with self.subTest(family=kind, document=ordinal):
                        result = row(
                            connection,
                            "SELECT intake_record_key(:document,:kind) AS record_key,"
                            "scoped_fact_coordinate(TO_CLOB('intake/v1'),TO_CLOB(:kind),"
                            "intake_record_key(:document,:kind),TO_CLOB('record'),TO_CLOB('v1')) "
                            "AS coordinate_key FROM dual",
                            {"document": json.dumps(document, ensure_ascii=False), "kind": kind},
                            clob_parameters=("document",),
                        )
                        self.assertEqual(
                            json.loads(result["record_key"]),
                            [] if key not in document else [document[key]],
                        )
                        fields = ("intake/v1", kind, result["record_key"], "record", "v1")
                        expected = sha256(
                            "".join(f"{len(value)}:{value}" for value in fields).encode("utf-8")
                        ).digest()
                        self.assertEqual(len(result["coordinate_key"]), 32)
                        self.assertEqual(result["coordinate_key"], expected)
                with self.subTest(index_family=kind):
                    name = f"EVENTS_INTAKE_{kind.upper()}_IDENTITY"
                    expression_query = (
                        "SELECT column_position,column_expression FROM user_ind_expressions "
                        "WHERE index_name=:1 ORDER BY column_position"
                    )
                    before = rows(connection, expression_query, (name,))
                    self.assertEqual(len(before), 1)
                    ddl = row(
                        connection,
                        "SELECT DBMS_METADATA.GET_DDL('INDEX',:1) AS ddl FROM dual",
                        (name,),
                    )["ddl"]
                    execute(connection, "DROP INDEX " + identifier(name))
                    # Replay native metadata byte-for-byte. Rewriting qualified
                    # function calls would hide the Data Pump regression.
                    execute(connection, ddl)
                    self.assertEqual(rows(connection, expression_query, (name,)), before)
                    self.assertEqual(
                        row(
                            connection,
                            "SELECT status FROM user_indexes WHERE index_name=:1",
                            (name,),
                        ),
                        {"status": "VALID"},
                    )
            compile_recovered_schema(connection, lambda: None)
            require_catalog(connection)


class OracleManagedQueueInspectionTests(ManagedQueueInspectionContract, OracleRestoreFixture):
    prepare_storage = OracleManagedContextualHttpTests.prepare_storage


class OracleManagedMetadataInspectionTests(ManagedMetadataInspectionContract, OracleRestoreFixture):
    prepare_storage = OracleManagedContextualHttpTests.prepare_storage

    def test_small_metadata_selectors_preserve_warm_native_connections(self):
        import oracledb

        from branespace.data_layer.oracle.database import statements

        request = self.request()
        expected = self.inspect(request)
        parameters, bindings = statements._read_parameters, []

        def observed(connection, values, clobs):
            if isinstance(values, dict) and any(key in values for key in ("wanted", "excluded")):
                bindings.append(
                    (
                        tuple(
                            len(values[key].encode("utf-8"))
                            for key in ("wanted", "excluded")
                            if key in values
                        ),
                        clobs,
                    )
                )
            return parameters(connection, values, clobs)

        with (
            patch.object(statements, "_read_parameters", observed),
            patch.object(oracledb, "connect", wraps=oracledb.connect) as opened,
        ):
            self.assertEqual(self.inspect(request), expected)
            self.assertEqual(self.inspect(request), expected)
        self.assertEqual(len(bindings), 4)
        self.assertTrue(all(max(sizes) <= 4000 and clobs == () for sizes, clobs in bindings))
        self.assertEqual(opened.call_count, 0)


class OracleManagedQueueHttpTests(QueueHttpContract, OracleRestoreFixture):
    prepare_storage = OracleManagedContextualHttpTests.prepare_storage


class OracleConcurrentPublicationTests(OracleRestoreFixture):
    def test_shared_reader_allows_live_roots_to_finish_while_standalone_read_waits(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier, Event, current_thread

        from branespace.data_layer.oracle.transactions import fixed_reads

        reader = self.configuration_provider().preparation_reader()
        self.addCleanup(reader.close)
        cursor = reader.read().cursor
        roots_ready, standalone_started = Barrier(3), Event()
        confirm = fixed_reads.confirm_admission

        def observe(operation, **kwargs):
            if current_thread().name.startswith("standalone"):
                standalone_started.set()
            return confirm(operation, **kwargs)

        def dependent():
            with self.provider().session(readonly=True):
                roots_ready.wait(timeout=5)
                self.assertTrue(standalone_started.wait(5))
                return reader.read(cursor=cursor, runtime_only=True)

        with (
            patch.object(fixed_reads, "confirm_admission", observe),
            ThreadPoolExecutor(2, thread_name_prefix="dependent") as roots,
            ThreadPoolExecutor(1, thread_name_prefix="standalone") as other,
        ):
            futures = [roots.submit(dependent) for _ in range(2)]
            roots_ready.wait(timeout=5)
            futures.append(other.submit(reader.read, cursor=cursor, runtime_only=True))
            for future in futures:
                changes = future.result(timeout=5)
                self.assertEqual(changes.cursor, cursor)
                self.assertFalse(changes.invalidate_all)
                self.assertFalse(changes.changed_keys)
        self.assertEqual(self.connection_owner.state().active, 0)
        self.assertLessEqual(self.connection_owner.state().owned, 5)
