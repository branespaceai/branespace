"""Existing application contracts against MySQL, with native corruption fixtures."""

import socket
from unittest.mock import patch

from tests.integration.agents.pending_inputs.test_managed_storage import (
    ManagedQueueInspectionContract,
    ManagedQueueStorageContract,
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
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.mysql.test_relevance_contracts import (
    SelectedMySQLFixture,
)


def native_fixture_execute(session, statement, values=()):
    from branespace.data_layer.mysql.database.statements import execute

    parts = statement.replace("%s", "?").split("?")
    assert len(parts) == len(values) + 1
    return execute(session._connection, "%s".join(parts), values)


class MySQLDomainRecordContractTests(SelectedRecordContract, SelectedMySQLFixture):
    def test_http_read_uses_native_fields_without_decoding_the_retained_document(self):
        from branespace.data_layer.mysql.substrate.content import (
            MySQLStructuredContentStore,
        )

        self.prepare()
        created, _ = self.create()
        with patch.object(
            MySQLStructuredContentStore, "read", side_effect=AssertionError("JSON document read")
        ):
            response = self.send("read", record_id=created["record_id"])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["document"]["title"], "Private selected item")

    def edit_projection(self, statement, values):
        with self.storage.session() as session, session.transaction():
            native_fixture_execute(session, statement, values)


class MySQLComputerOperationContractTests(SelectedComputerOperationContract, SelectedMySQLFixture):
    fixture_execute = staticmethod(native_fixture_execute)

    def setUp(self):
        super().setUp()
        self.arrange_operations()


class MySQLPendingInputContractTests(PersonalPendingContract, SelectedMySQLFixture):
    placeholder = "?"
    fixture_execute = staticmethod(native_fixture_execute)

    def setUp(self):
        super().setUp()
        self.initialize()

    def test_changed_input_pages_preserve_distinct_keys_and_reject_missing_ids(self):
        from uuid import UUID

        from branespace.data_layer.common.agent_custody.inputs.intake_candidates import _changed
        from branespace.data_layer.common.agent_custody.turns.graph import _Native
        from branespace.kernel.domain.agents.sessions.pending_inputs import INPUT_EVENT
        from branespace.kernel.domain.agents.sessions.session_turns import (
            AgentSessionTurnValidationError,
        )

        expected = tuple(str(UUID(int=i)) for i in range(1, 102))
        native = _Native("mysql")
        with self.storage.session() as session, session.transaction():
            prior = (None, session.events.head_sequence(), None, 0)
            for input_id in (*reversed(expected), expected[0]):
                session.events.append(
                    event_type=INPUT_EVENT,
                    actor_id=None,
                    source="fixture.input",
                    payload={"input_id": input_id},
                )
            self.assertEqual(
                tuple(_changed(session._connection, prior, native)),
                (expected[:100], expected[100:]),
            )
            session.events.append(
                event_type=INPUT_EVENT, actor_id=None, source="fixture.input", payload={}
            )
            with self.assertRaises(AgentSessionTurnValidationError):
                next(_changed(session._connection, prior, native))


class MySQLCatalogJournalContractTests(SelectedCatalogJournalContract, SelectedMySQLFixture):
    def setUp(self):
        super().setUp()
        del self.binding
        self.database_address = (self.runtime.host, self.runtime.port)
        self.provider = self.storage
        self.initialize()

    def reopen(self):
        return self.storage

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


class MySQLMemoryAuthorizationContractTests(MemoryAuthorizationContract, SelectedMySQLFixture):
    def setUp(self):
        super().setUp()
        self.provider = self.storage

    def reopen(self):
        return self.storage


class MySQLManagedContextualHttpTests(ManagedContextualHttpContract, MySQLRestoreFixture):
    def prepare_storage(self):
        native = MySQLRestoreFixture()
        self.addCleanup(native.doCleanups)
        native.setUp()
        self.provider = native.provider()
        self.operator_provider = native.provider(operator=True)
        self.namespace = native.namespace


class MySQLScheduledDeletionTests(ScheduledDeletionContract, SelectedMySQLFixture):
    fixture_execute = staticmethod(native_fixture_execute)

    def setUp(self):
        super().setUp()
        self.prepare_deletion(self.storage)


class MySQLManagedQueueReviewTests(MySQLRestoreFixture):
    setUp = ManagedQueueStorageContract.setUp
    prepare_storage = MySQLManagedContextualHttpTests.prepare_storage
    transaction = ManagedQueueStorageContract.transaction
    test_review_cannot_acknowledge_running_or_unrelated_future_turn = (
        ManagedQueueStorageContract.test_review_cannot_acknowledge_running_or_unrelated_future_turn
    )


class MySQLSessionTitlePageTests(SelectedMySQLFixture):
    def test_first_submission_page_preserves_native_content_and_bounds(self):
        from tests.support.agents.runs.session_service import verify_native_session_title_page

        verify_native_session_title_page(self, self.storage, self.home)


class MySQLIntakeProjectionTests(SelectedMySQLFixture):
    def conversation(self):
        from datetime import UTC, datetime
        from uuid import uuid4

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
        from uuid import uuid4

        from branespace.data_layer.mysql.database.statements import execute
        from branespace.kernel.domain.agents.routing.attempts import (
            ROUTING_ATTEMPT_BRANE,
            RoutingAttempt,
        )
        from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

        # Match the shared current-intake fixture's exact canonical graph. Only
        # setup inventory is bypassed; native advance/get still audit every fact.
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
            brane_id=record.attempt_id,
            brane_type=ROUTING_ATTEMPT_BRANE,
            source_event_id=event.id,
        )
        execute(
            session._connection,
            "INSERT INTO conversation_routing_attempts(attempt_id,conversation_id,"
            "request_key_digest,state,revision,turn_id,latest_event_id,payload_json) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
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

    def test_terminal_history_keeps_direct_guard_bounded_and_owner_get_exact(self):
        from branespace.data_layer.mysql.agents.conversations import intake
        from branespace.data_layer.mysql.database.statements import execute, rows
        from branespace.kernel.domain.agents.routing.attempts import RoutingAttemptConflict

        conversation = self.conversation()
        observed, prior = [], 0
        with self.storage.session() as session:

            def counters():
                return sum(
                    int(record["Value"])
                    for record in rows(
                        session._connection,
                        "SHOW SESSION STATUS WHERE Variable_name IN "
                        "('Handler_read_first','Handler_read_key','Handler_read_last',"
                        "'Handler_read_next','Handler_read_prev','Handler_read_rnd',"
                        "'Handler_read_rnd_next')",
                    )
                )

            for target in (1, 32, 512):
                with session.transaction() as scope:
                    for _ in range(prior, target):
                        route = self.seed_route(session, scope, conversation)
                    self.assertEqual(session.routing_attempts.get(route.attempt_id), route)
                prior = target
                with session.transaction() as scope:
                    session.require_participants(scope)
                    before = counters()
                    query_samples = []
                    original_read = intake.native_rows

                    def measured_read(
                        connection,
                        statement,
                        parameters=None,
                        *,
                        original_read=original_read,
                        query_samples=query_samples,
                    ):
                        start = counters()
                        result = original_read(connection, statement, parameters)
                        query_samples.append((statement, parameters, counters() - start))
                        return result

                    with patch.object(intake, "native_rows", side_effect=measured_read) as reads:
                        session.intake.require_direct_submission_available(
                            conversation, "direct", scope=scope
                        )
                    observed.append((target, counters() - before))
                    if target == 512:
                        print(
                            {
                                "intake_query_work": [
                                    {
                                        "query": index,
                                        "row_reads": work,
                                        "plan": [
                                            {
                                                key: record.get(key)
                                                for key in ("table", "type", "key", "rows", "Extra")
                                            }
                                            for record in rows(
                                                session._connection,
                                                "EXPLAIN " + statement,
                                                parameters,
                                            )
                                        ],
                                    }
                                    for index, (statement, parameters, work) in enumerate(
                                        query_samples
                                    )
                                ]
                            }
                        )
                    # One history boundary plus three empty candidate families.
                    # Native row-work, including other required guard reads, is
                    # independently measured below; this is not its substitute.
                    self.assertEqual(reads.call_count, 4)
            with session.transaction() as scope:
                self.assertEqual(session.intake._facts(conversation), ([], [[], [], []]))
                events, projected = session.intake._facts(
                    conversation, claims={"routing": route.attempt_id}
                )
                self.assertEqual(len(events), 1)
                self.assertEqual(projected[0][0]["attempt_id"], route.attempt_id)
                self.assertNotIn("intake_candidate", projected[0][0])
                execute(
                    session._connection,
                    "UPDATE branes SET brane_type='fixture.changed' WHERE id=%s",
                    (route.attempt_id,),
                )
                session.intake.require_direct_submission_available(
                    conversation, "direct", scope=scope
                )
                with self.assertRaises(RoutingAttemptConflict):
                    session.routing_attempts.get(route.attempt_id)
        # Frozen before native execution: index-height overhead may vary, but
        # another 511 settled receipts must not add historical row visits.
        self.assertLessEqual(max(work for _, work in observed), observed[0][1] + 64, observed)
        print({"intake_terminal_history_row_reads": observed})

    def test_missing_projection_scope_drift_and_unknown_candidates_refuse_admission(self):
        from uuid import uuid4

        from branespace.data_layer.mysql.database.statements import execute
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
                    "DELETE FROM conversation_routing_attempts WHERE attempt_id=%s",
                    (route.attempt_id,),
                )
                with self.assertRaises((RoutingAttemptConflict, AgentSessionTurnValidationError)):
                    session.intake.require_direct_submission_available(first, "direct", scope=scope)
                raise RuntimeError("rollback projection")
            self.assertEqual(session.routing_attempts.get(route.attempt_id), route)
            payload = route.payload()
            payload.update(session_id=second, state="cancelled", revision=2)
            session.events.append(
                event_type="kernel.profile_routing.attempt.updated",
                source="kernel.profile_routing",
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
                    event_type="kernel.profile_routing.attempt.updated",
                    source="kernel.profile_routing",
                    actor_id="local.node.operator",
                    payload={"attempt_id": str(uuid4()), "session_id": unknown, "state": "unknown"},
                )
            with self.assertRaises(PendingInputConflict):
                session.intake.require_direct_submission_available(unknown, "direct", scope=scope)

    def test_heads_are_runtime_protected_and_missing_head_refuses_source_append(self):
        from pymysql import Error

        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute

        conversation = self.conversation()
        with self.storage.session() as session, session.transaction() as scope:
            route = self.seed_route(session, scope, conversation, terminal=False)
            for statement in (
                "UPDATE conversation_intake_heads SET candidate=0",
                "DELETE FROM conversation_intake_heads",
            ):
                with self.assertRaises(Error):
                    execute(session._connection, statement)
        with open_connection(self.operator) as connection:
            self.assertEqual(
                execute(
                    connection,
                    "DELETE FROM conversation_intake_heads WHERE record_id=%s",
                    (route.attempt_id,),
                ),
                1,
            )
        with self.storage.session() as session, session.transaction():
            before = session.events.head_sequence()
            with self.assertRaises(Error):
                session.routing_attempts._append(route.advance(state="cancelled"))
            self.assertEqual(session.events.head_sequence(), before)

    def test_raw_selector_scanner_counts_decoded_top_level_names_only(self):
        import json

        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import row

        cases = (
            (r'{"attempt_id":"a","attempt\u005fid":"b"}', "attempt_id", 2),
            (r'{"input_id":"a","input\u005fid":"b"}', "input_id", 2),
            (r'{"occurrence_id":"a","occurrence\u005fid":"b"}', "occurrence_id", 2),
            ('{"nested":{"attempt_id":"a"},"items":[{"attempt_id":"b"}]}', "attempt_id", 0),
            ('{"attempt_id":{"attempt_id":"a"},"Attempt_id":"b"}', "attempt_id", 1),
            (
                json.dumps({"attempt_id": "a", "text": 'quoted "attempt_id": \\"value: { [ ] }'}),
                "attempt_id",
                1,
            ),
        )
        with open_connection(self.operator) as connection:
            for ordinal, (document, key, expected) in enumerate(cases):
                with self.subTest(case=ordinal):
                    json.loads(document)
                    result = row(
                        connection,
                        "SELECT intake_json_key_count(%s,%s) AS count_value",
                        (document, key),
                    )
                    self.assertEqual(result["count_value"], expected)


class MySQLManagedQueueInspectionTests(ManagedQueueInspectionContract, MySQLRestoreFixture):
    prepare_storage = MySQLManagedContextualHttpTests.prepare_storage


class MySQLManagedMetadataInspectionTests(ManagedMetadataInspectionContract, MySQLRestoreFixture):
    prepare_storage = MySQLManagedContextualHttpTests.prepare_storage


class MySQLManagedQueueHttpTests(QueueHttpContract, MySQLRestoreFixture):
    prepare_storage = MySQLManagedContextualHttpTests.prepare_storage
