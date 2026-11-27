"""Same-phase turn facts are detached; fresh phases still observe canonical changes."""

from dataclasses import replace
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.data_layer.common.agent_custody.turns import personal_reads
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnValidationError
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.ports.substrate.events import EventReadWindow
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)
from tests.integration.substrate.persistence import test_personal_turn_storage as turns
from tests.integration.substrate.restore.contracts.test_ownership_observations import (
    OwnershipObservationContract,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class TurnObservationContract:
    initialize = turns.PersonalTurnContract.initialize
    create = turns.PersonalTurnContract.create
    args = turns.PersonalTurnContract.args
    claim = turns.PersonalTurnContract.claim

    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(TemporaryDirectory())) / "home"
        self.storage = self.provider()
        self.initialize()

    def event_provider(self):
        provider = self.storage
        if self.dialect == "postgresql":
            from branespace.kernel.domain.substrate.storage import CoreStorageRevision

            provider = replace(
                provider,
                expected_revision=CoreStorageRevision(
                    self.identity,
                    1,
                    "c" * 64,
                    self.identity.bootstrap_digest,
                ),
            )
        elif self.dialect == "mysql":
            from branespace.data_layer.mysql.transactions.connections import MySQLRuntimeConnections

            owner = MySQLRuntimeConnections(self.runtime, expected_revision=self.revision)
            self.addCleanup(owner.close)
            provider = replace(provider, resources=owner)
        return provider

    @staticmethod
    def append_event(session):
        return session.events.append(
            event_type="fixture.event.reuse",
            actor_id="fixture.actor",
            source="fixture.test",
            payload={"schema_version": 1},
        )

    def test_selection_window_uses_its_own_namespace_and_observes_later_writes(self):
        from branespace.kernel.domain.agents.sessions.session_turns import (
            AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
        )

        created = self.create()
        namespace, kind = created.conversation_id, AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE
        provider = self.event_provider()
        with provider.session() as store, store.transaction():
            history = store.admitted_history
            event = store.events.append(
                event_type=kind,
                source="fixture.history",
                actor_id=None,
                payload={"parent_operation_id": namespace},
            )
        with provider.phase_session(expected_history=history) as owner:
            owner.select_context_selection_window(namespace)
            with owner.admitted_transaction() as (session, scope, _):
                meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
                with meter.enabled(), meter.measure("history_window"):
                    window = session.events.read_context_record_window(
                        namespace=namespace, event_type=kind
                    )
                self.assertEqual(window, (event,))
                if self.dialect == "sqlite":
                    self.assertIsNotNone(
                        session.transactions._storage_phase.observation.selection_history
                    )
                if session.transactions._storage_phase.observation.selection_history is not None:
                    self.assertFalse(
                        any(
                            row["method"] == "execute" and not row["driver_internal"]
                            for row in meter.calls
                        )
                    )
                self.assertEqual(
                    session.events.read_context_record_window(
                        namespace=created.turn_id, event_type=kind
                    ),
                    (),
                )
                later = session.events.append_in_current_transaction(
                    scope=scope,
                    event_type=kind,
                    source="fixture.history",
                    actor_id=None,
                    payload={"parent_operation_id": namespace},
                )
                self.assertEqual(
                    session.events.read_context_record_window(namespace=namespace, event_type=kind),
                    (later, event),
                )

    def test_event_windows_keep_exact_correlations_bounds_and_repeated_groups(self):
        provider = self.event_provider()
        with provider.session() as session, session.transaction():
            values = (
                7,
                True,
                ["chosen"],
                {"nested": "chosen"},
                "chosen ",
                "CHOSEN",
                "chosen",
                "chosen",
            )
            events = tuple(
                session.events.append(
                    event_type="fixture.event.window",
                    actor_id="fixture.actor",
                    source="fixture.test",
                    payload={"schema_version": 1, "move_id": value, "invocation_id": "parent"},
                )
                for value in values
            )
        window = EventReadWindow(
            ("fixture.event.window",), 3, move_id="chosen", invocation_id="parent"
        )
        windows = (
            window,
            replace(window, limit=1),
            replace(window, move_id="absent"),
            replace(window, after_sequence=events[-2].sequence),
            replace(window, event_types=()),
            window,
        )
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with provider.session(readonly=True) as session, session.read_snapshot():
            with meter.enabled(), meter.measure("event_windows"):
                actual = session.events.read_event_windows(windows)
            self.assertEqual(
                actual, (events[-2:], (events[-2],), (), (events[-1],), (), events[-2:])
            )
            with meter.enabled(), meter.measure("chunked_windows"):
                self.assertEqual(
                    session.events.read_event_windows((window,) * 17), (events[-2:],) * 17
                )
            with meter.enabled(), meter.measure("empty_windows"):
                self.assertEqual(session.events.read_event_windows(()), ())
        report = meter.report()
        self.assertTrue(report["valid"])
        for name, count in (("event_windows", 1), ("chunked_windows", 2), ("empty_windows", 0)):
            calls = [
                call
                for call in report["calls"]
                if call["window"] == name
                and call["method"] == "execute"
                and not call["driver_internal"]
            ]
            reads = [
                call
                for call in calls
                if any("graph_sets/events.py:" in site for site in call["sites"])
            ]
            self.assertEqual(len(reads), count)
            # These ordinary native snapshots also verify lifetime once per API
            # call. Expose that protocol SQL separately from the batched reads.
            guards = 1 if self.dialect in {"oracle", "sqlserver"} and count else 0
            self.assertEqual(len(calls) - len(reads), guards)

    def test_event_windows_observe_preceding_writes_and_do_not_retain_absence(self):
        provider = self.event_provider()
        window = EventReadWindow(("fixture.event.reuse",), 3)
        with provider.session() as session, session.transaction():
            self.assertEqual(session.events.read_event_windows((window,)), ((),))
            first = self.append_event(session)
            self.assertEqual(session.events.read_event_windows((window,)), ((first,),))
            second = self.append_event(session)
            self.assertEqual(session.events.read_event_windows((window,)), ((first, second),))
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.read_event_windows((window,)), ((first, second),))

    def test_agent_event_window_correlations_are_exact_strings(self):
        fields = (
            "agent_run_invocation_id",
            "child_model_invocation_id",
            "relation_type",
            "plugin_id",
        )
        values = (7, True, ["chosen"], {"nested": "chosen"}, "chosen ", "CHOSEN", "chosen")
        provider = self.event_provider()
        expected = []
        with provider.session() as session, session.transaction():
            for field in fields:
                for value in values:
                    event = session.events.append(
                        event_type="fixture.event.agent.window",
                        actor_id="fixture.actor",
                        source="fixture.test",
                        payload={"schema_version": 1, field: value},
                    )
                expected.append((event,))
        windows = tuple(
            EventReadWindow(("fixture.event.agent.window",), 256, **{field: "chosen"})
            for field in fields
        )
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.read_event_windows(windows), tuple(expected))

    def test_native_identity_point_reads_preserve_types_order_and_duplicates(self):
        if self.dialect not in {"mysql", "oracle", "sqlserver"}:
            self.skipTest("This native point reader is owned by these three adapters.")
        queries = import_module(f"branespace.data_layer.{self.dialect}.database.event_queries")
        provider = self.event_provider()
        values = (7, True, ["chosen"], "chosen ", "CHOSEN", "chosen", "chosen")
        with provider.session() as session, session.transaction():
            events = tuple(
                session.events.append(
                    event_type="fixture.event.point",
                    actor_id="fixture.actor",
                    source="fixture.test",
                    payload={"run_id": value},
                )
                for value in values
            )
        with provider.session(readonly=True) as session, session.read_snapshot():

            def read(value, first, limit):
                return queries.identity_facts(
                    session._connection,
                    ("fixture.event.point",),
                    "run_id",
                    value,
                    first=first,
                    limit=limit,
                )

            self.assertEqual(read("chosen", True, 2), events[-2:])
            self.assertEqual(read("chosen", False, 1), (events[-1],))
            self.assertEqual(read("missing", True, 2), ())

    def test_committed_events_share_point_sequence_and_batch_reads_across_native_owners(self):
        provider = self.event_provider()
        with provider.session() as session, session.transaction():
            first, second = self.append_event(session), self.append_event(session)
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.events.get_events((first.id, second.id, first.id)), (first, second, first)
            )
            history = session.history.current()
            with meter.enabled(), meter.measure("same_snapshot"):
                self.assertEqual(session.events.get_event(first.id), first)
                self.assertEqual(session.events.get_event_at_sequence(second.sequence), second)
        for writer in (True, False):
            with (
                provider.session(readonly=not writer) as session,
                session.transaction() if writer else session.read_snapshot(),
                meter.enabled(),
                meter.measure("next_owner"),
            ):
                actual = session.events.get_events((second.id, first.id, second.id))
                self.assertEqual(actual, (second, first, second))
                object.__setattr__(actual[0], "source", "consumer mutation")
                self.assertEqual(session.events.get_event(second.id), second)
                self.assertEqual(session.events.get_event_at_sequence(first.sequence), first)
        for pin in (history, None):
            with (
                replace(provider, expected_history=pin).phase_session(readonly=True) as owner,
                owner.admitted_read() as (session, _),
                meter.enabled(),
                meter.measure("observed_phase"),
            ):
                self.assertEqual(session.events.get_event(first.id), first)
        report = meter.report()
        self.assertTrue(report["valid"])
        self.assertEqual(report["calls"], [])

    def test_event_absence_uncommitted_writes_and_failed_readers_are_not_retained(self):
        provider = self.event_provider()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with provider.session() as session, session.transaction():
            first = self.append_event(session)
            self.assertIsNone(session.events.get_event_at_sequence(first.sequence + 1))
            second = self.append_event(session)
            self.assertEqual(session.events.get_event_at_sequence(second.sequence), second)
            self.assertEqual(session.events.get_event(second.id), second)
        with (
            self.assertRaisesRegex(RuntimeError, "discard this read"),
            provider.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertEqual(session.events.get_event(first.id), first)
            raise RuntimeError("discard this read")
        with (
            provider.session(readonly=True) as session,
            session.read_snapshot(),
            meter.enabled(),
            meter.measure("first_committed_reads"),
        ):
            self.assertEqual(session.events.get_event(first.id), first)
            self.assertEqual(session.events.get_event(second.id), second)
        with (
            self.assertRaisesRegex(RuntimeError, "abort this write"),
            provider.session() as session,
            session.transaction(),
        ):
            rolled_back = self.append_event(session)
            self.assertEqual(session.events.get_event(rolled_back.id), rolled_back)
            raise RuntimeError("abort this write")
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.events.get_event(rolled_back.id))
        report = meter.report()
        self.assertTrue(report["valid"])
        self.assertEqual(report["windows"]["first_committed_reads"]["product"]["execute"], 2)

    def test_personal_inventory_joins_only_its_just_acquired_ownership(self):
        queued = self.create()
        selectors = dict(conversation_id=queued.conversation_id, limit=1, **self.args())
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            turns, ownership = session.personal_turns, session.ownership
            with (
                patch.object(turns, "_read_inventory_record", turns._read_owned_inventory_record),
                patch.object(ownership, "get_owned", wraps=ownership.get_owned) as acquired,
            ):
                self.assertEqual(turns.list_for_conversation(**selectors), (queued,))
                self.assertEqual(acquired.call_count, 1)
                self.assertEqual(turns.get(queued.turn_id, **self.args()), queued)
                self.assertEqual(acquired.call_count, 2)
            with self.storage.session(readonly=True) as foreign_session:
                identities = turns._identities
                turns._identities = foreign_session.local_identity
                try:
                    with self.assertRaises(TransactionScopeError):
                        turns.list_for_conversation(**selectors)
                finally:
                    turns._identities = identities
            original = turns._read_owned_inventory_record

            def foreign(turn_id, principal, current, raw):
                return original(
                    turn_id, principal, current, replace(raw, principal_id=str(uuid4()))
                )

            with (
                patch.object(turns, "_read_inventory_record", foreign),
                self.assertRaises(AgentSessionTurnValidationError),
            ):
                turns.list_for_conversation(**selectors)

        # An actual callback between public observations may change authority.
        # No raw owner value from the preceding call is retained by the store.
        def callback():
            with self.storage.session() as writer, writer.transaction():
                OwnershipObservationContract.delete_projection(self, writer, queued.conversation_id)

        callback()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            turns = session.personal_turns
            with (
                patch.object(turns, "_read_inventory_record", turns._read_owned_inventory_record),
                self.assertRaises(AgentSessionTurnValidationError),
            ):
                turns.list_for_conversation(**selectors)

    def test_turn_observation_is_detached_and_ends_with_its_read_phase(self):
        queued = self.create()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        selectors = dict(conversation_id=queued.conversation_id, limit=1, **self.args())
        job_id, run_id = str(uuid4()), str(uuid4())
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with (
            self.storage.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
        ):
            first = session.personal_turns.list_for_conversation(**selectors)
            self.assertEqual(first, (queued,))
            self.assertIsNone(session.function_tool_turns.for_run(job_id=job_id, run_id=run_id))
            object.__setattr__(first[0], "reason", "consumer mutation")
            with meter.enabled(), meter.measure("same_phase"):
                again = session.personal_turns.list_for_conversation(**selectors)
                absent = session.function_tool_turns.for_run(job_id=job_id, run_id=run_id)
            self.assertEqual(again, (queued,))
            self.assertIsNone(absent)
            for invalid in (True, 1.0):
                with (
                    self.subTest(limit=invalid),
                    self.assertRaises(AgentSessionTurnValidationError),
                ):
                    session.personal_turns.list_for_conversation(**(selectors | {"limit": invalid}))
            session.personal_turns.list_for_conversation(**(selectors | {"after_sequence": 0}))
            for invalid in (False, 0.0):
                with (
                    self.subTest(cursor=invalid),
                    self.assertRaises(AgentSessionTurnValidationError),
                ):
                    session.personal_turns.list_for_conversation(
                        **(selectors | {"after_sequence": invalid})
                    )
            with self.assertRaises(AgentSessionTurnValidationError):
                session.personal_turns.list_for_conversation(
                    **(selectors | {"principal_scope": PrincipalScope(str(uuid4()), str(uuid4()))})
                )
        report = meter.report()
        calls = report["windows"].get("same_phase", {}).get("product", {})
        self.assertTrue(report["valid"])
        self.assertEqual(calls.get("execute", 0), 0)
        self.assertEqual(calls.get("executemany", 0), 0)

        running = self.claim(queued)
        with (
            self.storage.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
        ):
            self.assertEqual(session.personal_turns.list_for_conversation(**selectors), (running,))
            self.assertNotEqual(running, queued)

    def test_personal_read_acquires_one_complete_graph_for_pinned_and_initial_history(self):
        queued = self.create()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        for pin in (None, history):
            with (
                self.subTest(pinned=pin is not None),
                replace(self.storage, expected_history=pin).session(readonly=True) as session,
                session.read_snapshot(),
            ):
                personal = session.personal_turns
                # Public dispatch must use the composed reader; neither the
                # initial unpinned provider nor its admitted pin may fall back.
                with patch.object(personal_reads, "_read", wraps=personal_reads._read) as acquired:
                    self.assertEqual(personal.get(queued.turn_id, **self.args()), queued)
                    self.assertEqual(acquired.call_count, 1)
                with personal._snapshot(**self.args()) as current:
                    meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
                    with meter.enabled(), meter.measure("complete_graph"):
                        actual = personal._read(queued.turn_id, self.principal, current)
                    self.assertEqual(actual, queued)
                    report = meter.report()
                    self.assertTrue(report["valid"])
                    self.assertEqual(report["windows"]["complete_graph"]["product"]["execute"], 1)
                    with patch.object(personal, "_read_adapter", None):
                        self.assertEqual(
                            personal._read(queued.turn_id, self.principal, current), actual
                        )
                    self.assertIsNone(personal._read(str(uuid4()), self.principal, current))
                    with self.assertRaises(AgentSessionTurnValidationError):
                        personal._read(
                            queued.turn_id,
                            self.principal,
                            current,
                            before_sequence=queued.accepted_event_sequence,
                        )

    def test_personal_composition_preserves_substituted_reader_dispatch(self):
        queued = self.create()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            method = "fact_history" if self.dialect == "sqlite" else "require_fact_history"
            with (
                patch.object(session.history, method, side_effect=RuntimeError("custom history")),
                self.assertRaisesRegex(RuntimeError, "custom history"),
            ):
                session.personal_turns.get(queued.turn_id, **self.args())
            with patch.object(personal_reads, "_read", wraps=personal_reads._read) as acquired:
                self.assertEqual(session.personal_turns.get(queued.turn_id, **self.args()), queued)
                self.assertEqual(acquired.call_count, 1)

    def test_personal_inventory_batch_acquires_the_selected_records_in_one_statement(self):
        from types import SimpleNamespace

        first = self.create()
        expected = [turns.PersonalTurnContract._cancel_for_history(self, first)]
        same_conversation = SimpleNamespace(
            session=SimpleNamespace(session_id=first.conversation_id)
        )
        for index in range(7):
            with patch.object(turns, "create_session", return_value=same_conversation):
                queued = self.create()
            expected.append(
                self.claim(queued)
                if index == 6
                else turns.PersonalTurnContract._cancel_for_history(self, queued)
            )
        expected = tuple(expected)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            personal = session.personal_turns
            with personal._snapshot(**self.args()) as current:
                meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
                with meter.enabled(), meter.measure("inventory"):
                    facts = personal_reads._inventory_rows(
                        session._connection,
                        tuple(record.turn_id for record in expected),
                        dialect=self.dialect,
                    )
                actual = tuple(
                    personal._read_adapter._decode(
                        personal,
                        rows,
                        self.principal,
                        current,
                        personal._ownership.get_owned(record.conversation_id, self.principal),
                    )
                    for record, rows in zip(expected, facts, strict=True)
                )
                self.assertEqual(actual, expected)
                self.assertEqual(
                    actual,
                    tuple(
                        personal._read(
                            record.turn_id,
                            self.principal,
                            current,
                        )
                        for record in expected
                    ),
                )
                self.assertTrue(meter.report()["valid"])
                calls = [
                    call
                    for call in meter.calls
                    if call["window"] == "inventory"
                    and call["method"] == "execute"
                    and not call["driver_internal"]
                ]
                self.assertEqual(len(calls), 1)
            with patch.object(
                personal_reads, "_inventory_rows", wraps=personal_reads._inventory_rows
            ) as acquired:
                self.assertEqual(
                    personal.list_for_conversation(
                        conversation_id=expected[0].conversation_id,
                        limit=10,
                        **self.args(),
                    ),
                    expected,
                )
                self.assertEqual(
                    personal.history_before(
                        conversation_id=first.conversation_id,
                        before_sequence=None,
                        limit=100,
                        **self.args(),
                    ),
                    tuple(reversed(expected[:-1])),
                )
                self.assertEqual(acquired.call_count, 2)

            from branespace.app.services.agents.sessions.context.history import (
                complete_history_before,
            )

            selectors = dict(
                conversation_id=first.conversation_id, before_sequence=None, **self.args()
            )
            for size, count in ((256, 1), (3, 3)):
                meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
                with (
                    self.subTest(batch_size=size),
                    patch.object(personal_reads, "_HISTORY_BATCH_SIZE", size),
                    meter.enabled(),
                    meter.measure("whole_history"),
                ):
                    self.assertEqual(
                        complete_history_before(personal, **selectors),
                        tuple(reversed(expected[:-1])),
                    )
                calls = [
                    call
                    for call in meter.calls
                    if call["method"] == "execute"
                    and not call["driver_internal"]
                    and any(site.endswith(":_inventory_rows") for site in call["sites"])
                ]
                self.assertEqual(len(calls), count)
            with (
                patch.object(
                    personal, "history_before", side_effect=ValueError("changed page reader")
                ),
                self.assertRaisesRegex(ValueError, "changed page reader"),
            ):
                tuple(complete_history_before(personal, **selectors))

    def test_personal_inventory_batch_preserves_custom_reader_and_lifecycle_overflow(self):
        queued = self.create()
        selectors = dict(conversation_id=queued.conversation_id, limit=10, **self.args())
        with self.storage.session() as session, session.transaction():
            personal = session.personal_turns
            self.assertEqual(personal.list_for_conversation(**selectors), (queued,))
            with (
                patch.object(
                    personal, "_read_inventory_record", side_effect=RuntimeError("custom inventory")
                ),
                self.assertRaisesRegex(RuntimeError, "custom inventory"),
            ):
                personal.list_for_conversation(**selectors)
            accepted = session.events.get_event(queued.accepted_event_id)
            for _ in range(10):
                session.events.append(
                    event_type=accepted.event_type,
                    actor_id=accepted.actor_id,
                    source=accepted.source,
                    payload=accepted.payload
                    | {
                        "submitted_message_id": str(uuid4()),
                    },
                )
            with self.assertRaises(AgentSessionTurnValidationError):
                personal.list_for_conversation(**selectors)
            with personal._snapshot(**self.args()) as current:
                facts = personal_reads._inventory_rows(
                    session._connection, (queued.turn_id,), dialect=self.dialect
                )
                self.assertEqual(sum(row["record_role"] == "ctx_lifecycle" for row in facts[0]), 9)
                with self.assertRaises(AgentSessionTurnValidationError):
                    personal._read_adapter._decode(
                        personal,
                        facts[0],
                        self.principal,
                        current,
                        personal._ownership.get_owned(queued.conversation_id, self.principal),
                    )

    def test_personal_composition_cannot_hide_removed_projection_or_ownership(self):
        queued, unowned = self.create(), self.create()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.personal_turns.get(queued.turn_id, **self.args()), queued)
            self.assertEqual(session.personal_turns.get(unowned.turn_id, **self.args()), unowned)
        with self.storage.session() as session, session.transaction():
            table = (
                "[__core__].[conversation_agent_turns]"
                if self.dialect == "sqlserver"
                else "conversation_agent_turns"
            )
            bind = ":turn_id" if self.dialect in ("sqlite", "oracle") else "%(turn_id)s"
            sql, parameters = (
                f"DELETE FROM {table} WHERE turn_id={bind}",
                {"turn_id": queued.turn_id},
            )
            if self.dialect in ("sqlite", "postgresql"):
                session._connection.execute(sql, parameters).close()
            else:
                module = import_module(f"branespace.data_layer.{self.dialect}.database.statements")
                module.execute(session._connection, sql, parameters)
            OwnershipObservationContract.delete_projection(self, session, unowned.conversation_id)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            for turn in (queued, unowned):
                with (
                    self.subTest(turn=turn.turn_id),
                    self.assertRaises(AgentSessionTurnValidationError),
                ):
                    session.personal_turns.get(turn.turn_id, **self.args())

    def test_personal_composition_keeps_duplicate_canonical_facts_visible(self):
        queued = self.create()
        with self.storage.session() as session, session.transaction():
            accepted = session.events.get_event(queued.accepted_event_id)
            session.events.append(
                event_type=accepted.event_type,
                actor_id=accepted.actor_id,
                source=accepted.source,
                payload=accepted.payload
                | {
                    "submitted_message_id": str(uuid4()),
                },
            )
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises(AgentSessionTurnValidationError),
        ):
            session.personal_turns.get(queued.turn_id, **self.args())


class SQLiteTurnObservationTests(TurnObservationContract, TestCase):
    dialect = "sqlite"

    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.storage = self.enterContext(select_core_storage(self.home)).conversation_storage()
        self.initialize()


class PostgreSQLTurnObservationTests(TurnObservationContract, PostgreSQLRestoreFixture):
    dialect = "postgresql"


class MySQLTurnObservationTests(TurnObservationContract, MySQLRestoreFixture):
    dialect = "mysql"


class OracleTurnObservationTests(TurnObservationContract, OracleRestoreFixture):
    dialect = "oracle"

    def test_queue_writer_reads_current_conversation_without_unusable_entry_pages(self):
        from branespace.app.services.agents.sessions.personal.storage import (
            PersonalExecutionStorage,
            personal_turn_session,
        )
        from branespace.kernel.ports.agents.personal_turns import PersonalConversationRead

        turn = self.create()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.admitted_history
        execution = PersonalExecutionStorage(self.storage, expected_history=history)
        with personal_turn_session(execution, readonly=True) as initial:
            self.assertEqual(initial.principal_scope, self.principal)
        for readonly, observe_work in ((True, False), (False, False), (False, True)):
            if observe_work:
                self.addCleanup(self.storage.local_changes.track_prompt_history())
                self.addCleanup(self.storage.local_changes.subscribe_agent_work(lambda: None))
            with (
                self.subTest(readonly=readonly, observe_work=observe_work),
                personal_turn_session(
                    execution,
                    readonly=readonly,
                    admitted_writer=True,
                    atomic=True,
                    wait_for_locks=False,
                    private_read=PersonalConversationRead(
                        turn.conversation_id, queue="inventory" if readonly else "claim"
                    ),
                    worker_read=not observe_work,
                ) as current,
            ):
                entry = current.session.transactions._storage_phase.observation
                self.assertEqual(entry.worker_candidates is not None, readonly)
                self.assertEqual(entry.private_session is not None, readonly)
                if observe_work:
                    queue = current.session.personal_inputs.bound(self.principal, current.scope)
                    self.assertEqual(
                        queue.snapshot_for_claim(turn.conversation_id).session.active_turn_id,
                        turn.turn_id,
                    )
                self.assertEqual(
                    current.session.personal_turns.active_for_conversation(
                        turn.conversation_id, **self.args(current.scope)
                    ),
                    turn,
                )


class SQLServerTurnObservationTests(TurnObservationContract, SQLServerRestoreFixture):
    dialect = "sqlserver"
