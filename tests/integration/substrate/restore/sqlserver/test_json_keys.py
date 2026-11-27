"""Native exact JSON selectors, current intake locators, and title sources."""

import json
import unittest
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

from pyodbc import Error

from branespace.app.services.agents.sessions.lifecycle.storage import create_conversation
from branespace.data_layer.sqlserver.database.connection import open_connection
from branespace.data_layer.sqlserver.database.records import insert
from branespace.data_layer.sqlserver.database.statements import execute, row, rows
from branespace.kernel.domain.agents.routing.attempts import (
    ROUTING_ATTEMPT_BRANE,
    RoutingAttempt,
    RoutingAttemptConflict,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnValidationError
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.integration.substrate.restore.sqlserver.test_relevance_contracts import (
    SelectedSQLServerFixture,
)
from tests.support.substrate.sqlserver import (
    SQLSERVER_AVAILABLE,
    SQLSERVER_REQUIRED,
    initialize_fixture,
)


class SQLServerJSONKeyTests(SQLServerRestoreFixture):
    def test_nested_identity_path_does_not_match_a_literal_dotted_key_or_wrong_type(self):
        from branespace.data_layer.sqlserver.database.event_queries import (
            identity_key,
            identity_match,
        )
        from branespace.data_layer.sqlserver.database.statements import rows

        identifier = str(uuid4())
        with self.provider().session() as session, session.transaction():
            expected = session.events.append(
                event_type="test.native.identity",
                source="test",
                actor_id=None,
                payload={"preparation": {"binding": {"operation_id": identifier}}},
            )
            for value in (
                {"preparation.binding.operation_id": identifier},
                {"preparation": {"binding": {"operation_id": 12}}},
                {"preparation": {"binding": {"operation_id": identifier + " "}}},
            ):
                session.events.append(
                    event_type="test.native.identity", source="test", actor_id=None, payload=value
                )
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            found = rows(
                session._connection,
                "SELECT id FROM events WHERE event_type='test.native.identity' AND "
                + identity_match("preparation.binding.operation_id", "identity"),
                {"identity": identifier},
            )
            self.assertEqual(found, ({"id": expected.id},))
            keys = rows(
                session._connection,
                "SELECT "
                + identity_key("preparation.binding.operation_id")
                + " AS value FROM events WHERE event_type='test.native.identity' ORDER BY sequence",
            )
            self.assertEqual(keys, tuple({"value": v} for v in (identifier, None, None, None)))

    def test_json_values_distinguish_null_boolean_number_string_and_long_unicode(self):
        from branespace.data_layer.sqlserver.database.statements import row

        value = "🧠" + "a" * 5000 + " "
        document = json.dumps({"value": value, "boolean": True, "number": 4, "null": None})
        with self.provider().session(readonly=True) as session:
            for key, kind, expected in (
                ("value", 1, json.dumps(value, ensure_ascii=False)),
                ("boolean", 3, "true"),
                ("number", 2, "4"),
                ("null", 0, "null"),
                ("missing", None, None),
            ):
                with self.subTest(key=key):
                    result = row(
                        session._connection,
                        "SELECT [__core__].core_json_type(%(doc)s,'$',%(key)s) AS kind, "
                        "[__core__].core_json_fragment(%(doc)s,'$',%(key)s) AS value",
                        {"doc": document, "key": key},
                    )
                    self.assertEqual(result, {"kind": kind, "value": expected})
            for left, right, equal in (
                ('{"x":[1,null,true]}', '{"x":[1.0,null,true]}', True),
                ('{"b":2,"a":1}', '{"a":1,"b":2}', True),
                ('"value "', '"value"', False),
                ("true", "1", False),
                ('{"a":1,"a":1}', '{"a":1}', False),
                ("100e-2", "1", True),
            ):
                with self.subTest(left=left, right=right):
                    result = row(
                        session._connection,
                        "SELECT [__core__].core_json_equal(%(left)s,%(right)s) AS value",
                        {"left": left, "right": right},
                    )
                    self.assertEqual(result, {"value": equal})


class SQLServerSessionTitlePageTests(SelectedSQLServerFixture):
    def test_first_submission_page_preserves_native_content_and_bounds(self):
        from tests.support.agents.runs.session_service import verify_native_session_title_page

        verify_native_session_title_page(self, self.storage, self.home)
        self._verify_ambiguous_source_candidates()

    def _verify_ambiguous_source_candidates(self):
        from branespace.data_layer.common.agent_custody.turns.submission_sources import (
            _acceptance_counts,
        )
        from branespace.kernel.domain.substrate.events import EventValidationError
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
        )

        target, other = str(uuid4()), str(uuid4())
        payloads = (
            '{"turn_id":' + json.dumps(target) + ',"turn_id":' + json.dumps(other) + "}",
            '{"turn_id":' + json.dumps(other) + ',"turn\\u005fid":' + json.dumps(target) + "}",
        )
        identifiers = tuple(str(uuid4()) for _ in payloads)
        keys = dict(zip(("first", "second"), identifiers, strict=True))

        def inject(connection):
            for identifier, payload in zip(identifiers, payloads, strict=True):
                execute(
                    connection,
                    "INSERT INTO events(id,event_type,actor_id,source,payload_json) "
                    "VALUES(%(id)s,'kernel.conversation.turn.accepted','local.node.operator',"
                    "'test.title.ambiguous',%(payload)s)",
                    {"id": identifier, "payload": payload},
                )

        def causes(error):
            pending, seen = [error], set()
            while pending:
                current = pending.pop()
                if id(current) in seen:
                    continue
                seen.add(id(current))
                yield current
                pending.extend(
                    linked
                    for linked in (current.__cause__, current.__context__)
                    if linked is not None
                )

        def require_unchanged():
            with self.storage.session(readonly=True) as session, session.read_snapshot():
                self.assertEqual(session.events.head_sequence(), head)
                self.assertEqual(
                    rows(
                        session._connection,
                        "SELECT id FROM events WHERE id IN (%(first)s,%(second)s)",
                        keys,
                    ),
                    (),
                )

        with self.storage.session(readonly=True) as session, session.read_snapshot():
            head = session.events.head_sequence()
        # Normal runtime admission refuses ambiguous canonical payloads before
        # commit. An unconfirmed rollback is not this expected known refusal.
        with (
            self.assertRaises(CoreStorageUnavailable) as refused,
            self.storage.session() as session,
            session.transaction(),
        ):
            inject(session._connection)
        self.assertTrue(
            any(isinstance(error, EventValidationError) for error in causes(refused.exception))
        )
        require_unchanged()

        # Probe the strict source selector while corruption is still uncommitted.
        # Let its native failure leave the complete transaction; never swallow it
        # inside the writer or reinterpret rollback-unknown as a proved rollback.
        with (
            self.assertRaises(
                (ConversationStorageError, TransactionRollbackOutcomeUnknownError, Error)
            ) as rejected,
            self.storage.session() as session,
            session.transaction(),
        ):
            inject(session._connection)
            candidates = rows(
                session._connection,
                "SELECT accepted_turn_prefix FROM events WHERE id IN (%(first)s,%(second)s)",
                keys,
            )
            self.assertEqual([value["accepted_turn_prefix"] for value in candidates], ["#", "#"])
            _acceptance_counts(
                "sqlserver",
                lambda sql, values: rows(session._connection, sql, values),
                ({"turn_id": target},),
            )
        self.assertTrue(
            any(
                isinstance(error, Error) and any("(512)" in str(value) for value in error.args)
                for error in causes(rejected.exception)
            ),
            "Exact native ambiguous-source refusal was not preserved",
        )
        require_unchanged()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            for malformed in ("7", "[]", '"text"', "null"):
                selected = rows(
                    session._connection,
                    "SELECT [__core__].core_event_selector_prefix(%(payload)s,N'turn_id') AS candidate",
                    {"payload": malformed},
                )
                self.assertEqual(selected, ({"candidate": "#"},))


_FAMILIES = (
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
    ("occurrence", "occurrence_id", "kernel.scheduling.occurrence", "kernel.scheduling", "skipped"),
)


def _append(
    connection, family, identity, conversation, state, *, actor="local.node.operator", raw=None
):
    _, key, event_type, source, _ = family
    insert(
        connection,
        "events",
        {
            "id": str(uuid4()),
            "event_type": event_type,
            "source": source,
            "actor_id": actor,
            "payload_json": raw
            or json.dumps({key: identity, "session_id": conversation, "state": state}),
        },
    )


def _head(connection, identity):
    return row(
        connection, "SELECT * FROM conversation_intake_heads WHERE record_id=%(1)s", (identity,)
    )


def verify_archived_intake_and_notifications(test, *, restore):
    """Keep populated projection state and runtime-only writers through RESTORE."""
    from branespace.data_layer.sqlserver.runtime.privileges import require_runtime_privileges
    from branespace.data_layer.sqlserver.substrate.notifications import (
        SQLServerNotificationRepository,
    )
    from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
    from branespace.kernel.domain.substrate.notifications import NotificationDraft
    from branespace.kernel.services.status.notifications import NotificationService

    identity, conversation = str(uuid4()), str(uuid4())
    state_sql = "SELECT * FROM notification_projection_state"
    with test.provider().session() as session, session.transaction() as scope:
        service = NotificationService(
            session.notifications, session.events, session.branes, session.relations, session
        )
        notice = service.publish(
            NotificationDraft(
                source_kind="kernel",
                source_id="notification.archive",
                source_key="retained",
                title="Retained notice",
                body="Native projection recovery.",
                severity="info",
                evidence=(),
            ),
            scope=scope,
        )
        _append(session._connection, _FAMILIES[0], identity, conversation, "cancelled")
        expected_head = _head(session._connection, identity)
        expected_state = row(session._connection, state_sql)

    def change():
        with open_connection(test.operator) as connection:
            _append(connection, _FAMILIES[0], identity, str(uuid4()), "active")
            execute(
                connection,
                "DELETE FROM notification_attention WHERE notification_id=%(1)s",
                (notice.notification_id,),
            )
            test.assertEqual(_head(connection, identity)["invalid"], 1)
            test.assertEqual(row(connection, state_sql)["actual_attention"], 0)

    restore(before_restore=change)
    with open_connection(test.runtime) as connection:
        require_runtime_privileges(connection, test.runtime)
        test.assertEqual(_head(connection, identity), expected_head)
        test.assertEqual(row(connection, state_sql), expected_state)
        notices = SQLServerNotificationRepository(connection, SQLServerUnitOfWork(connection))
        test.assertEqual(notices.get(notice.notification_id), notice)
        test.assertEqual(notices.list_page().items, (notice,))
        execute(connection, "BEGIN TRANSACTION")
        _append(connection, _FAMILIES[0], identity, conversation, "active")
        execute(
            connection,
            "DELETE FROM notification_attention WHERE notification_id=%(1)s",
            (notice.notification_id,),
        )
        test.assertEqual(_head(connection, identity)["candidate"], 1)
        test.assertEqual(row(connection, state_sql)["actual_attention"], 0)
        execute(connection, "ROLLBACK TRANSACTION")
        test.assertEqual(_head(connection, identity), expected_head)
        test.assertEqual(row(connection, state_sql), expected_state)


def _seed(session, scope, conversation, *, terminal=True):
    store = session.routing_attempts
    value = RoutingAttempt(
        attempt_id=str(uuid4()),
        session_id=conversation,
        router_profile_id="preset_" + "a" * 32,
        router_profile_revision="rev_" + "a" * 32,
        request_key_digest="sha256:" + uuid4().hex * 2,
        request_digest="sha256:" + "b" * 64,
        submitted_content_object_id="c" * 64,
    )
    event = store._append(value)
    session.branes.create_brane(
        brane_id=value.attempt_id,
        brane_type=ROUTING_ATTEMPT_BRANE,
        source_event_id=event.id,
    )
    insert(
        session._connection,
        "conversation_routing_attempts",
        {
            "attempt_id": value.attempt_id,
            "conversation_id": conversation,
            "request_key_digest": value.request_key_digest,
            "state": value.state,
            "revision": value.revision,
            "turn_id": None,
            "latest_event_id": event.id,
            "payload_json": canonical_json_bytes(value.payload()).decode(),
        },
    )
    store._create_relation(value, "conversation", conversation, event.id)
    return store.advance(value, scope=scope, state="cancelled") if terminal else value


class SQLServerIntakeHeadTests(SQLServerRestoreFixture):
    def test_structural_heads_keep_scope_actor_duplicate_and_rollback_evidence(self):
        conversation, other = str(uuid4()), str(uuid4())
        with open_connection(self.runtime) as connection:
            for family in _FAMILIES:
                identity = str(uuid4())
                _append(connection, family, identity, conversation, "active")
                _append(connection, family, identity, conversation, family[-1])
                settled = _head(connection, identity)
                self.assertEqual((settled["invalid"], settled["candidate"]), (0, 0))
                execute(connection, "BEGIN TRANSACTION")
                _append(connection, family, identity, other, family[-1])
                self.assertEqual(_head(connection, identity)["invalid"], 1)
                execute(connection, "ROLLBACK TRANSACTION")
                self.assertEqual(_head(connection, identity), settled)
                _append(connection, family, identity, other, family[-1])
                _append(connection, family, identity, conversation, family[-1])
                self.assertEqual(_head(connection, identity)["candidate"], 1)
            for raw in (
                '{"attempt_id":"%s","session_id":"%s","state":"cancelled","st\\u0061te":"cancelled"}',
                '{"attempt_id ":"%s","session_id":"%s","state":"cancelled"}',
            ):
                identity = str(uuid4())
                _append(
                    connection,
                    _FAMILIES[0],
                    identity,
                    conversation,
                    "cancelled",
                    raw=raw % (identity, conversation),
                )
            malformed = rows(
                connection,
                "SELECT invalid,candidate FROM conversation_intake_heads WHERE session_id=%(1)s AND kind='routing'",
                (conversation,),
            )
            self.assertTrue(all(value["invalid"] == value["candidate"] == 1 for value in malformed))
            with self.assertRaises(Error):
                execute(connection, "UPDATE conversation_intake_heads SET candidate=0")

    def test_missing_head_caught_source_error_cannot_commit(self):
        for old_duplicate, new_duplicate in ((False, False), (True, False), (False, True)):
            identity, conversation = str(uuid4()), str(uuid4())
            duplicate = (
                json.dumps(
                    {"attempt_id": identity, "session_id": conversation, "state": "cancelled"}
                )[:-1]
                + ',"attempt_id":'
                + json.dumps(identity)
                + "}"
            )
            with open_connection(self.runtime) as connection:
                _append(
                    connection,
                    _FAMILIES[0],
                    identity,
                    conversation,
                    "active",
                    raw=duplicate if old_duplicate else None,
                )
            with open_connection(self.operator) as connection:
                execute(
                    connection,
                    "DELETE FROM conversation_intake_heads WHERE record_id=%(1)s",
                    (identity,),
                )
            with open_connection(self.runtime) as connection:
                before = row(connection, "SELECT MAX(sequence) AS head FROM events")
                execute(connection, "BEGIN TRANSACTION")
                with self.assertRaises(Error):
                    _append(
                        connection,
                        _FAMILIES[0],
                        identity,
                        conversation,
                        "cancelled",
                        raw=duplicate if new_duplicate else None,
                    )
                with self.assertRaises(Error):
                    execute(connection, "COMMIT TRANSACTION")
                self.assertEqual(
                    row(connection, "SELECT MAX(sequence) AS head FROM events"), before
                )

    def test_actual_current_owner_and_terminal_history_have_bounded_work(self):
        from branespace.data_layer.sqlserver.agents.conversations import intake

        provider = self.provider()
        conversation = create_conversation(
            clock=lambda: datetime(2026, 10, 5, 12, tzinfo=UTC),
            authority_scope="proof",
            idempotency_key=str(uuid4()),
            actor_id="local.node.operator",
            origin="local.http",
            provider=provider,
        )[0].conversation_id
        count, metrics = 0, []
        for target in (1, 32, 512):
            with provider.session() as session, session.transaction() as scope:
                for _ in range(count, target):
                    _seed(session, scope, conversation)
            count = target
            with provider.session() as session, session.transaction() as scope:
                for sample in range(5):
                    before = row(
                        session._connection,
                        "SELECT logical_reads AS reads FROM sys.dm_exec_sessions WHERE session_id=@@SPID",
                    )["reads"]
                    with patch.object(intake, "native_rows", wraps=intake.native_rows) as observed:
                        session.intake.require_direct_submission_available(
                            conversation, "direct", scope=scope
                        )
                    after = row(
                        session._connection,
                        "SELECT logical_reads AS reads FROM sys.dm_exec_sessions WHERE session_id=@@SPID",
                    )["reads"]
                    metrics.append(
                        {
                            "terminal_owners": target,
                            "warmup": sample < 2,
                            "sql_count": observed.call_count,
                            "logical_reads": after - before,
                        }
                    )
        print("SQLServer intake work " + json.dumps(metrics), flush=True)
        self.assertEqual(len({value["sql_count"] for value in metrics}), 1, metrics)
        with provider.session() as session, session.transaction() as scope:
            active = _seed(session, scope, conversation, terminal=False)
            with self.assertRaises(AgentSessionTurnValidationError):
                session.intake.require_direct_submission_available(
                    conversation, "direct", scope=scope
                )
            execute(session._connection, "SAVE TRANSACTION missing_projection")
            execute(
                session._connection,
                "DELETE FROM conversation_routing_attempts WHERE attempt_id=%(1)s",
                (active.attempt_id,),
            )
            with self.assertRaises((AgentSessionTurnValidationError, RoutingAttemptConflict)):
                session.intake.require_direct_submission_available(
                    conversation, "direct", scope=scope
                )
            execute(session._connection, "ROLLBACK TRANSACTION missing_projection")
            settled = session.routing_attempts.advance(active, scope=scope, state="cancelled")
            self.assertEqual(session.routing_attempts.get(settled.attempt_id), settled)
            session.intake.require_direct_submission_available(conversation, "direct", scope=scope)
            facts, projected = session.intake._facts(
                conversation, claims={"routing": settled.attempt_id}
            )
            self.assertEqual((len(facts), len(projected[0])), (1, 1))
            execute(session._connection, "SAVE TRANSACTION padded_projection")
            execute(
                session._connection,
                "UPDATE conversation_routing_attempts SET state='cancelled ' WHERE attempt_id=%(1)s",
                (settled.attempt_id,),
            )
            with self.assertRaises(AgentSessionTurnValidationError):
                session.intake.require_direct_submission_available(
                    conversation, "direct", scope=scope
                )
            execute(session._connection, "ROLLBACK TRANSACTION padded_projection")
            payload = settled.payload()
            payload.update(state="cancelled ", revision=settled.revision + 1)
            session.events.append(
                event_type="kernel.profile_routing.attempt.updated",
                source="kernel.profile_routing",
                actor_id="local.node.operator",
                payload=payload,
            )
            self.assertEqual(_head(session._connection, settled.attempt_id)["candidate"], 1)
            with self.assertRaises(AgentSessionTurnValidationError):
                session.intake.require_direct_submission_available(
                    conversation, "direct", scope=scope
                )


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerIntakeBackfillTests(unittest.TestCase):
    def test_forward_backfill_preserves_intermediate_scope_and_actor_evidence(self):
        from branespace.data_layer.sqlserver.database import migrations, schema

        native = initialize_fixture(self, initialize=False)
        current = migrations.load_migrations()
        index = next(
            i for i, item in enumerate(current) if item.name == "agents/0036_current_intake_heads"
        )
        with (
            patch.object(migrations, "load_migrations", return_value=current[:index]),
            patch.object(schema, "load_migrations", return_value=current[:index]),
        ):
            schema.initialize_sqlserver_core(native.owner, native.identity)
        conversation, other = str(uuid4()), str(uuid4())
        with open_connection(native.owner, namespace_required=False) as connection:
            changed = []
            for family in _FAMILIES:
                identity = str(uuid4())
                _append(connection, family, identity, conversation, "active")
                _append(connection, family, identity, other, family[-1])
                _append(connection, family, identity, conversation, family[-1])
                changed.append(identity)
            actor = str(uuid4())
            for principal in ("first", "second", "first"):
                _append(connection, _FAMILIES[1], actor, conversation, "removed", actor=principal)
            settled = str(uuid4())
            _append(connection, _FAMILIES[0], settled, conversation, "cancelled")
            with schema._initialization_lock(connection, native.owner.namespace) as lease:
                self.assertEqual(
                    migrations.run_forward_migrations(
                        connection, require_custody=lease.require_held
                    ),
                    len(current) - index,
                )
            for identity in (*changed, actor):
                selected = _head(connection, identity)
                self.assertEqual((selected["invalid"], selected["candidate"]), (1, 1))
                self.assertEqual(
                    (selected["origin_session_id"], selected["session_id"]),
                    (conversation, conversation),
                )
            self.assertEqual(_head(connection, settled)["candidate"], 0)
            _append(connection, _FAMILIES[0], settled, conversation, "cancelled ")
            self.assertEqual(_head(connection, settled)["candidate"], 1)
