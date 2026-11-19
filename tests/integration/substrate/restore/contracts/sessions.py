"""Shared coherent-session history contracts exercised by all storage adapters."""

from contextlib import ExitStack, closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from branespace.kernel.domain.substrate.storage import (
    CoreStorageUnavailable,
)


class HistorySessionContract:
    """The same session, cursor and reporting behavior on independently native stores."""

    def test_direct_intake_refuses_missing_projection_of_retired_routing_parent(self):
        from importlib import import_module

        from branespace.app.services.agents.sessions.lifecycle.storage import create_conversation
        from branespace.kernel.domain.agents.routing.attempts import (
            RoutingAttempt,
            RoutingAttemptConflict,
        )
        from branespace.kernel.domain.agents.sessions.session_turns import (
            AgentSessionTurnValidationError,
        )

        history = self.enroll()
        provider = self.provider(history)
        conversation, _ = create_conversation(
            clock=lambda: datetime(2026, 10, 5, tzinfo=UTC), authority_scope="intake-recovery",
            idempotency_key=str(uuid4()), actor_id="local.node.operator", origin="local.http",
            provider=provider,
        )
        route = RoutingAttempt(
            attempt_id=str(uuid4()), session_id=conversation.conversation_id,
            router_profile_id="preset_" + "a" * 32, router_profile_revision="rev_" + "b" * 32,
            request_key_digest="sha256:" + uuid4().hex * 2, request_digest="sha256:" + "c" * 64,
            submitted_content_object_id="d" * 64,
        )
        with provider.session() as session, session.transaction() as scope:
            session.routing_attempts.reserve(route, scope=scope)
        restored = self.provider(self.publish_next(history))
        with restored.session() as session, session.transaction() as scope:
            session.intake.require_direct_submission_available(route.session_id, "new", scope=scope)
            # Remove exactly this fixture's projection, leaving its canonical reservation intact.
            dialect = type(session).__module__.split(".")[2]
            parameter = ":identity" if dialect in {"sqlite", "oracle"} else "%(identity)s"
            sql = f"DELETE FROM conversation_routing_attempts WHERE attempt_id={parameter}"
            params = {"identity": route.attempt_id}
            if dialect in {"sqlite", "postgresql"}:
                session._connection.execute(sql, params)
            else:
                statements = import_module(f"branespace.data_layer.{dialect}.database.statements")
                statements.execute(session._connection, sql, params)
        with (
            restored.session() as session,
            session.transaction() as scope,
            self.assertRaises((RoutingAttemptConflict, AgentSessionTurnValidationError)),
        ):
            session.intake.require_direct_submission_available(route.session_id, "new", scope=scope)

    def test_composed_read_owners_withhold_unconfirmed_cleanup_and_preserve_body_errors(self):
        from contextlib import contextmanager
        from types import SimpleNamespace
        from unittest.mock import patch

        from branespace.app.services.agents.sessions.personal.storage import (
            PersonalExecutionStorage,
            personal_turn_session,
        )
        from branespace.app.services.feedback.commands import LocalFeedbackCommands
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.app.services.operational_failures.storage import operational_storage
        from branespace.kernel.domain.substrate.operational_failures import (
            OperationalStatusUnavailable,
        )
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
        from branespace.kernel.ports.substrate.feedback import FeedbackUnavailable

        provider = self.provider()
        with provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
            history = session.history.require_current(None, scope=scope)
        execution = PersonalExecutionStorage(provider, expected_history=history)
        feedback = LocalFeedbackCommands(Path("."), storage_provider=provider, expected_history=history)
        original, exited = type(provider).phase_session, []

        @contextmanager
        def unconfirmed(owner, **options):
            with original(owner, **options) as selected:
                yield selected
            selected._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)
            exited.append(selected)

        contexts = (
            (lambda: operational_storage(provider=provider, readonly=True, expected_history=history),
             OperationalStatusUnavailable),
            (lambda: feedback._storage(readonly=True), FeedbackUnavailable),
            (lambda: personal_turn_session(execution, readonly=True), ConversationStorageError),
        )
        with patch.object(type(provider), "phase_session", unconfirmed):
            for acquire, error in contexts:
                reached = []
                with self.subTest(owner=error.__name__), self.assertRaises(error), acquire():
                    reached.append(True)
                self.assertEqual(reached, [True])
                with self.assertRaisesRegex(RuntimeError, "original body failure"), acquire():
                    raise RuntimeError("original body failure")
        self.assertEqual(len(exited), 3)

    def test_personal_read_phase_keeps_exact_history_and_retires_its_participants(self):
        from branespace.app.services.agents.sessions.personal.storage import (
            PersonalExecutionStorage,
            personal_turn_session,
        )
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        provider = self.provider()
        with provider.session() as session, session.transaction() as scope:
            identity = initialize_local_identity_in_session(session, scope=scope)
            history = session.history.require_current(None, scope=scope)
        execution = PersonalExecutionStorage(provider, expected_history=history)
        missing = str(uuid4())
        for _ in range(2):
            with personal_turn_session(execution, readonly=True) as context:
                context.session.require_coherent_read()
                self.assertIsNone(context.scope)
                self.assertEqual(context.principal_scope.principal_id, identity.principal_id)
                self.assertEqual(context.session.require_observed_history(history), history)
                self.assertIsNone(context.turns.get(missing))
                phase = context.session.transactions._storage_phase
                checkpoint = phase.checkpoint(None)
            with self.assertRaises(TransactionScopeError):
                phase.require_unchanged(None, checkpoint)
        foreign_identity = replace(history.identity, history_id=str(uuid4()))
        foreign = replace(history, identity=foreign_identity, history_id=foreign_identity.history_id)
        with (
            self.assertRaises((
                CoreStorageUnavailable, ConversationStorageError, TransactionScopeError,
            )),
            personal_turn_session(replace(execution, expected_history=foreign), readonly=True),
        ):
            self.fail("A personal read adopted a different selected history")

    def test_operational_status_read_phase_preserves_current_owner_facts(self):
        from tempfile import TemporaryDirectory

        from tests.integration.substrate.operational_failures.test_status import (
            verify_selected_operational_read_phase,
        )

        home = Path(self.enterContext(TemporaryDirectory()))
        verify_selected_operational_read_phase(self, self.provider(), home)

    def test_operational_readiness_reuses_raw_rows_only_in_owned_read_phases(self):
        from tests.integration.substrate.operational_failures.test_status import (
            verify_operational_readiness_rows,
        )

        verify_operational_readiness_rows(self, self.provider())

    def test_current_pulse_uses_independent_confirmation_and_keeps_generic_reader(self):
        provider = self.provider()
        reader = provider.preparation_reader()
        self.addCleanup(reader.close)
        first = reader.observe_current()
        with provider.session() as writer, writer.transaction() as scope:
            writer.events.append_in_current_transaction(
                scope=scope, event_type="fixture.uncommitted_pulse", source="fixture",
                actor_id=None, payload={},
            )
            with provider.session(readonly=True) as nested, nested.read_snapshot():
                current = reader.observe_current(cursor=first.cursor)
                self.assertEqual(current.cursor, first.cursor)
        committed = reader.observe_current(cursor=first.cursor)
        self.assertGreater(committed.cursor.sequence, first.cursor.sequence)
        # A fixed current observation does not turn this general reader into a
        # permanently restricted transport or expose its borrowed native handle.
        changes = reader.read(cursor=first.cursor, runtime_only=False)
        self.assertEqual(changes.cursor, committed.cursor)

    def test_repository_reads_share_the_observed_snapshot(self):
        from contextlib import nullcontext
        from unittest.mock import patch

        provider = self.provider(self.enroll())
        with provider.phase_session(readonly=True) as owner, owner.admitted_read() as (session, _):
            manager = session.transactions
            name = next(
                (n for n in ("_native_read_state", "_native_witness") if hasattr(manager, n)), None
            )
            boundary = (
                nullcontext()
                if name is None
                else patch.object(manager, name, wraps=getattr(manager, name))
            )
            with boundary as witness:
                for _ in range(10):
                    self.assertEqual(
                        session.scoped_permissions.get_current_with_event_revision(
                            caller_plugin_id="fixture.snapshot",
                            capability_name="fixture.read",
                            risk_class="low",
                            authority_scope_schema_id="fixture.scope.v1",
                            authority_scope_digest="sha256:" + "1" * 64,
                        ),
                        (None, None),
                    )
                if witness is not None:
                    witness.assert_not_called()
                phase = manager._storage_phase
                checkpoint = phase.checkpoint(None)
                phase.require_unchanged(None, checkpoint)
                if witness is not None:
                    self.assertEqual(witness.call_count, 2)

    def test_native_created_values_match_persisted_rows_and_relation_failure_is_atomic(self):
        from importlib import import_module

        from branespace.kernel.domain.substrate.branes import (
            BraneValidationError,
            RelationParticipant,
            RelationTargetType,
        )

        provider = self.provider()
        with provider.session() as session, session.transaction():
            event = session.events.append(
                event_type="fixture.write_return",
                source="fixture",
                actor_id=None,
                payload={"ordinal": 7},
            )
            first = session.branes.create_brane(
                brane_id=str(uuid4()),
                brane_type="fixture",
                source_event_id=event.id,
            )
            second = session.branes.create_brane(
                brane_id=str(uuid4()),
                brane_type="fixture",
                source_event_id=event.id,
            )
            relation = session.relations.create_relation(
                relation_id=str(uuid4()),
                relation_type="fixture.linked",
                source_event_id=event.id,
                participants=(
                    RelationParticipant("first", RelationTargetType.BRANE, first.id, 1),
                    RelationParticipant("second", RelationTargetType.BRANE, second.id, 2),
                ),
            )
            self.assertEqual(session.events.get_event(event.id), event)
            self.assertEqual(session.branes.get_brane(first.id), first)
            self.assertEqual(session.relations.get_relation(relation.id), relation)
            failed_id = str(uuid4())
            adapter = type(session.events).__module__.split(".")[2]
            driver, error = {
                "sqlite": ("sqlite3", "IntegrityError"),
                "postgresql": ("psycopg", "Error"),
                "mysql": ("pymysql", "MySQLError"),
                "oracle": ("oracledb", "Error"),
                "sqlserver": ("pyodbc", "Error"),
            }[adapter]
            with self.assertRaises((BraneValidationError, getattr(import_module(driver), error))):
                session.relations.create_relation(
                    relation_id=failed_id,
                    relation_type="fixture.failed",
                    source_event_id=event.id,
                    participants=(
                        RelationParticipant("first", RelationTargetType.BRANE, first.id, 1),
                        RelationParticipant("missing", RelationTargetType.BRANE, str(uuid4()), 2),
                    ),
                )
            self.assertIsNone(session.relations.get_relation(failed_id))
            self.assertEqual(session.relations.get_relation(relation.id), relation)
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.get_event(event.id), event)
            self.assertEqual(session.branes.get_brane(first.id), first)
            self.assertEqual(session.relations.get_relation(relation.id), relation)
            self.assertIsNone(session.relations.get_relation(failed_id))

    def test_current_admission_fence_advances_only_across_unrelated_events(self):
        from branespace.kernel.domain.extensions.plugins import (
            PLUGIN_DISABLED_EVENT_TYPE,
            PLUGIN_EVENT_SOURCE,
        )
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangesUnavailable,
        )

        provider = self.provider()
        reader = provider.preparation_reader()
        self.addCleanup(reader.close)
        restrict = getattr(reader, "restrict_to_current_admission", None)
        if restrict is not None:
            restrict()
        first = reader.observe_current()
        self.assertEqual(first.history.identity, self.identity)
        with provider.session() as session, session.transaction():
            session.events.append(
                event_type="fixture.unrelated", source="fixture", actor_id=None, payload={}
            )
        later = reader.observe_current(cursor=first.cursor)
        self.assertGreater(later.cursor.sequence, first.cursor.sequence)
        with provider.session() as session, session.transaction():
            session.events.append(
                event_type=PLUGIN_DISABLED_EVENT_TYPE,
                source=PLUGIN_EVENT_SOURCE,
                actor_id=None,
                payload={"plugin_id": "ai.fixture.current_admission"},
            )
        with self.assertRaises(ProfilePreparationChangesUnavailable):
            reader.observe_current(cursor=later.cursor)
        current = reader.observe_current()
        self.assertGreater(current.cursor.sequence, later.cursor.sequence)

    def test_current_admission_requires_exact_enrollment_and_restore_history(self):
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangesUnavailable,
        )

        initial_reader = self.provider().preparation_reader()
        self.addCleanup(initial_reader.close)
        first = initial_reader.observe_current()
        enrolled = self.enroll()
        with self.assertRaises(ProfilePreparationChangesUnavailable):
            initial_reader.observe_current(cursor=first.cursor)
        reader = self.provider(enrolled).preparation_reader()
        self.addCleanup(reader.close)
        current = reader.observe_current()
        self.assertEqual(current.history, enrolled)
        restored = self.publish_next(enrolled)
        with self.assertRaises(ProfilePreparationChangesUnavailable):
            reader.observe_current(cursor=current.cursor)
        replacement = self.provider(restored).preparation_reader()
        self.addCleanup(replacement.close)
        self.assertEqual(replacement.observe_current().history, restored)

    def test_callback_checkpoint_rejects_raw_dml_and_savepoint_rollback(self):
        from importlib import import_module

        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with self.provider().session() as session:
            adapter = type(session).__module__.split(".")[2]

            def execute(statement):
                if adapter in {"sqlite", "postgresql"}:
                    return session._connection.execute(statement)
                return import_module(
                    f"branespace.data_layer.{adapter}.database.statements"
                ).execute(session._connection, statement)

            with session.transaction() as scope:
                manager = session.transactions
                checkpoint = manager.phase_checkpoint(scope)
                session.events.head_sequence()
                manager.require_phase_unchanged(scope, checkpoint)
                # A semantic no-op is still raw DML and must invalidate the witness.
                execute("UPDATE branes SET brane_type=brane_type")
                with self.assertRaises(TransactionScopeError):
                    manager.require_phase_unchanged(scope, checkpoint)
                checkpoint = manager.phase_checkpoint(scope)
                execute(
                    "SAVE TRANSACTION callback_guard"
                    if adapter == "sqlserver"
                    else "SAVEPOINT callback_guard"
                )
                execute("UPDATE branes SET brane_type=brane_type")
                execute(
                    "ROLLBACK TRANSACTION callback_guard"
                    if adapter == "sqlserver"
                    else "ROLLBACK TO callback_guard"
                )
                if adapter not in {"oracle", "sqlserver"}:
                    execute("RELEASE SAVEPOINT callback_guard")
                with self.assertRaises(TransactionScopeError):
                    manager.require_phase_unchanged(scope, checkpoint)
            with self.assertRaises(TransactionScopeError):
                manager.require_phase_unchanged(scope, checkpoint)
            with session.transaction() as next_scope, self.assertRaises(TransactionScopeError):
                manager.require_phase_unchanged(next_scope, checkpoint)
        if adapter == "postgresql":
            # Maintenance fixtures can have DDL privilege. Their accidental DML
            # must still be detected; hostile operator DDL is outside this witness.
            with self.provider(operator=True).session() as session, session.transaction() as scope:
                manager = session.transactions
                checkpoint = manager.phase_checkpoint(scope)
                session._connection.execute("SAVEPOINT operator_callback")
                session._connection.execute("UPDATE branes SET brane_type=brane_type")
                session._connection.execute("ROLLBACK TO operator_callback")
                with self.assertRaises(TransactionScopeError):
                    manager.require_phase_unchanged(scope, checkpoint)

    def test_current_observation_phase_owns_reads_and_acknowledges_only_owner_writes(self):
        from importlib import import_module

        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        history = self.enroll()
        provider = self.provider(history)
        reader = provider.preparation_reader()
        self.addCleanup(reader.close)
        ids = []
        with provider.phase_session() as owner:
            adapter = type(provider).__module__.split(".")[2]
            current = import_module(
                f"branespace.data_layer.{adapter}.runtime.history"
            ).read_current_admission

            def acquire(session, scope):
                args = (session._connection,)
                if adapter not in {"sqlite", "postgresql"}:
                    args += (session.transactions,)
                return current(
                    *args,
                    expected_identity=self.identity,
                    expected_revision=getattr(provider, "expected_revision", None),
                    expected_history=history,
                ), "current facts"

            def confirm(cursor):
                return reader.observe_current(cursor=cursor)

            with owner.observation_phase(acquire, confirm) as (session, scope, facts):
                self.assertIsNone(scope)
                self.assertEqual(facts, "current facts")
                session.require_coherent_read()
                with (
                    self.assertRaises(TransactionScopeError),
                    owner.observation_phase(acquire, confirm),
                ):
                    self.fail("A nested observation inherited the old snapshot.")
            with owner.observation_phase(acquire, confirm, writer=True) as (session, scope, _):
                session.require_participants(scope)
                ids.append(
                    session.events.append(
                        event_type="fixture.phase", source="fixture", actor_id=None, payload={}
                    ).id
                )
                session.transactions.accept_phase_owned_writes(scope)
            with (
                self.assertRaises(TransactionScopeError),
                owner.observation_phase(acquire, confirm, writer=True) as (session, _, _),
            ):
                ids.append(
                    session.events.append(
                        event_type="fixture.phase", source="fixture", actor_id=None, payload={}
                    ).id
                )
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNotNone(session.events.get_event(ids[0]))
            self.assertIsNone(session.events.get_event(ids[1]))

    def test_deferred_storage_owner_releases_only_admitted_phase_participants(self):
        from importlib import import_module
        from unittest.mock import patch

        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        history = self.enroll()
        provider = self.provider(history)
        reader = provider.preparation_reader()
        self.addCleanup(reader.close)
        module = import_module(type(provider).__module__)
        adapter = type(provider).__module__.split(".")[2]
        current = import_module(
            f"branespace.data_layer.{adapter}.runtime.history"
        ).read_current_admission
        acquired = []

        def acquire(session, scope):
            acquired.append(session)
            args = (session._connection,)
            if adapter not in {"sqlite", "postgresql"}:
                args += (session.transactions,)
            return current(
                *args,
                expected_identity=self.identity,
                expected_revision=getattr(provider, "expected_revision", None),
                expected_history=history,
            ), "current facts"

        def confirm(cursor):
            return reader.observe_current(cursor=cursor)

        # Opening a phase transport must not call the ordinary replay-based
        # admission path. Participants stay opaque until current facts validate.
        with (
            patch.object(
                module,
                "require_session_admission",
                create=True,
                side_effect=AssertionError("Repeated startup admission"),
            ) as startup,
            provider.phase_session(readonly=True) as owner,
        ):
            startup.assert_not_called()
            self.assertFalse(acquired)
            self.assertFalse(hasattr(owner, "events"))
            self.assertFalse(hasattr(owner, "transaction"))
            with owner.observation_phase(acquire, confirm) as (session, scope, facts):
                self.assertIs(session, acquired[0])
                self.assertIsNone(scope)
                self.assertEqual(facts, "current facts")
                session.require_coherent_read()
                with (
                    self.assertRaises(TransactionScopeError),
                    owner.observation_phase(acquire, confirm),
                ):
                    self.fail("An opaque owner allowed nested phase entry.")
            startup.assert_not_called()
        with self.assertRaises(TransactionScopeError), owner.observation_phase(acquire, confirm):
            self.fail("A closed transport owner released participants.")
        self.assertEqual(len(acquired), 1)

    def test_history_reader_reuses_only_its_live_admitted_owner(self):
        from importlib import import_module
        from unittest.mock import patch

        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        history = self.enroll()
        provider = self.provider(history)
        with provider.phase_session() as owner:
            for writer in (False, True):
                boundary = owner.admitted_transaction if writer else owner.admitted_read
                with self.subTest(writer=writer), boundary() as observed:
                    session = observed[0]
                    scope = observed[1] if writer else None
                    reader, manager = session.history, session.transactions
                    phase = manager._storage_phase
                    module = import_module(type(reader).__module__)
                    target, method = (
                        (module.SQLiteHistoryStore, "_inspect")
                        if type(reader).__name__ == "SQLiteHistoryReader"
                        else (module, "inspect_current_history")
                    )
                    with patch.object(
                        target, method, side_effect=AssertionError("Repeated history acquisition")
                    ) as legacy:
                        for _ in range(3):
                            self.assertIs(reader.current(), phase.observation.history)
                            self.assertIs(
                                reader.require_current(history, scope=scope),
                                phase.observation.history,
                            )
                        with self.assertRaises(CoreStorageUnavailable):
                            reader.require_current(replace(history, history_id=str(uuid4())))
                        # Repository helpers can bind the same native owner;
                        # they must consume its observation rather than replay.
                        same_owner = type(reader)(session._connection, manager)
                        self.assertIs(same_owner.current(), phase.observation.history)
                        exclusions = import_module(module.__name__.replace("history", "exclusions"))
                        self.assertEqual(
                            exclusions.current_exclusions(session._connection, manager), ()
                        )
                        foreign = type(reader)(object(), manager)
                        with self.assertRaises(TransactionScopeError):
                            foreign.current(scope=scope)
                        with self.assertRaises(TransactionScopeError):
                            reader.current(scope=object())
                        with (
                            patch.object(reader, "_connection", object()),
                            self.assertRaises(TransactionScopeError),
                        ):
                            reader.current()
                        with (
                            patch.object(manager, "_storage_phase", object()),
                            self.assertRaises(TransactionScopeError),
                        ):
                            reader.current()
                        legacy.assert_not_called()
                # A retained reference cannot revive a closed read or writer.
                with (
                    patch.object(manager, "_storage_phase", phase),
                    self.assertRaises(TransactionScopeError),
                ):
                    reader.current()
        # An ordinary session independently acquires history; deferred owners do
        # not expose usable participants outside their admitted phase.
        with (
            provider.session(readonly=True) as session,
            patch.object(
                target, method, autospec=True, side_effect=getattr(target, method)
            ) as legacy,
        ):
            self.assertEqual(session.history.current(), history)
            legacy.assert_called_once()

        # A serialized generic writer proved history at entry. Pure metadata
        # helpers reuse that proof while its exact native scope remains active.
        with (
            provider.session() as session,
            session.transaction(),
            patch.object(session.history, "require_current",
                         side_effect=AssertionError("Repeated writer history read")),
        ):
            self.assertEqual(session.require_observed_history(history), history)
            with self.assertRaises(CoreStorageUnavailable):
                session.require_observed_history(replace(history, history_id=str(uuid4())))

        restored = self.publish_next(history)
        with self.provider(restored).session(readonly=True) as session:
            self.assertEqual(session.history.current(), restored)
        # A managed adapter can reject the still-closed restore namespace
        # before checking the old history pin. Neither path may release facts.
        with (
            provider.phase_session() as owner,
            self.assertRaises((CoreStorageUnavailable, TransactionScopeError)),
            owner.admitted_read(),
        ):
            self.fail("A new phase reused history from before its transition.")

    def test_current_observation_exit_fence_observes_committed_revocation(self):
        from importlib import import_module

        from branespace.kernel.domain.extensions.plugins import (
            PLUGIN_DISABLED_EVENT_TYPE,
            PLUGIN_EVENT_SOURCE,
        )
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangesUnavailable,
        )

        history = self.enroll()
        provider = self.provider(history)
        reader = provider.preparation_reader()
        self.addCleanup(reader.close)
        # Reserve the independent writer root first; its transaction still starts
        # and commits inside the reader's already-open snapshot below.
        with provider.session() as writer, provider.phase_session(readonly=True) as owner:
            adapter = type(provider).__module__.split(".")[2]
            if adapter == "sqlite":
                # This fixture normally uses a rollback journal; the scenario
                # deliberately commits an independent writer during a read.
                self.connection.execute("PRAGMA journal_mode=WAL")
            current = import_module(
                f"branespace.data_layer.{adapter}.runtime.history"
            ).read_current_admission

            def acquire(session, scope):
                args = (session._connection,)
                if adapter not in {"sqlite", "postgresql"}:
                    args += (session.transactions,)
                return current(
                    *args,
                    expected_identity=self.identity,
                    expected_revision=getattr(provider, "expected_revision", None),
                    expected_history=history,
                ), None

            def confirm(cursor):
                self.assertIsNone(session.transactions._storage_phase)
                return reader.observe_current(cursor=cursor)

            with (
                self.assertRaises(ProfilePreparationChangesUnavailable),
                owner.observation_phase(acquire, confirm) as (session, _, _),
            ):
                with writer.transaction():
                    writer.events.append(
                        event_type=PLUGIN_DISABLED_EVENT_TYPE,
                        source=PLUGIN_EVENT_SOURCE,
                        actor_id=None,
                        payload={"plugin_id": "ai.fixture.phase"},
                    )
                acquire(session, None)  # The snapshot still sees the admitted prefix.

    def test_committed_phase_frontier_checks_current_storage_before_release(self):
        from importlib import import_module

        from branespace.data_layer.transactions.schema_current import installed_schema
        from branespace.kernel.domain.extensions.plugins import (
            PLUGIN_DISABLED_EVENT_TYPE,
            PLUGIN_EVENT_SOURCE,
        )
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangesUnavailable,
        )

        history = self.enroll()
        provider = self.provider(history)
        reader = provider.preparation_reader()
        self.addCleanup(reader.close)
        adapter = type(provider).__module__.split(".")[2]
        current = import_module(f"branespace.data_layer.{adapter}.runtime.history")
        migrations = {} if adapter == "sqlite" else {"migrations": installed_schema(adapter)[0]}
        acquisitions = []

        def acquire(
            connection, *, dialect, expected_identity, expected_revision, expected_history, cursor
        ):
            self.assertEqual(dialect, adapter)
            self.assertEqual(expected_identity, self.identity)
            if dialect == "oracle":
                native_rows = import_module(
                    "branespace.data_layer.oracle.database.statements"
                ).rows
                records = current.acquire_current_admission_records(
                    read=lambda sql, parameters: native_rows(connection, sql, parameters),
                    expected_history=expected_history, cursor=cursor,
                )
            else:
                ctes, keys, columns, joins, parameters = current.current_admission_query_parts(
                    expected_history=expected_history, cursor=cursor,
                )
                statement = (
                    "WITH "
                    + ",\n".join((*ctes, "test_keys AS (" + " UNION ALL ".join(keys) + ")"))
                    + " SELECT k.record_role,k.record_key,k.record_position,"
                    + ",".join(columns) + " FROM test_keys k " + "\n".join(joins)
                )
                records = (
                    connection.execute(statement, parameters).fetchall()
                    if dialect in {"sqlite", "postgresql"}
                    else import_module(f"branespace.data_layer.{adapter}.database.statements").rows(
                        connection, statement, parameters,
                    )
                )
            observation = current.decode_current_admission_records(
                records,
                expected_identity=expected_identity,
                expected_revision=expected_revision,
                expected_history=expected_history,
                cursor=cursor,
                **migrations,
            )
            acquisitions.append(observation)
            return observation, observation.cursor

        first = reader.observe_phase(acquire)
        self.assertEqual(first, acquisitions[-1].cursor)
        with provider.session() as session, session.transaction():
            session.events.append(
                event_type="fixture.unrelated", source="fixture", actor_id=None, payload={}
            )
        later = reader.observe_phase(acquire, cursor=first)
        self.assertGreater(later.sequence, first.sequence)
        with provider.session() as session, session.transaction():
            session.events.append(
                event_type=PLUGIN_DISABLED_EVENT_TYPE,
                source=PLUGIN_EVENT_SOURCE,
                actor_id=None,
                payload={"plugin_id": "ai.fixture.phase_frontier"},
            )
        with self.assertRaises(ProfilePreparationChangesUnavailable):
            reader.observe_phase(acquire, cursor=later)
        self.assertEqual(len(acquisitions), 2)

    def test_transaction_clock_returns_canonical_utc_seconds(self):
        with self.provider().session() as session, session.transaction() as scope:
            stamp = session.transaction_utc_timestamp(scope)
            parsed = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")
            self.assertEqual(parsed.strftime("%Y-%m-%dT%H:%M:%SZ"), stamp)

    def test_causality_recording_retains_explicitly_admitted_enrolled_history(self):
        import tempfile

        from branespace.app.services.agents.conversations import (
            inspect_model_invocation_capability_request_links,
            record_model_capability_request_causality,
        )
        from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
        from tests.support.conversations.events import (
            capability_trace_payload,
            model_terminal_payload,
        )
        from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT

        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with self.provider().session() as session, session.transaction() as scope:
            session.require_participants(scope)
            model = session.events.append(
                event_type="kernel.model.invocation.completed",
                actor_id=None,
                source="kernel.model.invocation",
                payload=model_terminal_payload(terminal_state="completed"),
            )
            trace = session.events.append(
                event_type="kernel.capability.invocation.traced",
                actor_id=None,
                source="kernel.capabilities.invocation",
                payload=capability_trace_payload(),
            )
        admitted = self.provider(self.enroll())
        values = dict(
            home=home,
            storage_provider=admitted,
            plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
            model_invocation_event_id=model.id,
            capability_invocation_trace_event_id=trace.id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        first = record_model_capability_request_causality(**values)
        again = record_model_capability_request_causality(**values)
        self.assertEqual((first.state, again.state), ("created", "found"))
        self.assertEqual(first.relation_id, again.relation_id)
        inspected = inspect_model_invocation_capability_request_links(
            home=home,
            storage_provider=admitted,
            model_invocation_event_id=model.id,
        )
        self.assertIsNone(inspected.database_error)
        self.assertEqual(inspected.relation_count, 1)
        self.assertEqual(inspected.relations[0].relation_id, first.relation_id)

    def test_capability_result_recording_retains_explicitly_admitted_enrolled_history(self):
        import tempfile

        from branespace.app.services.agents.conversations import (
            append_capability_result_message,
            create_text_message,
            inspect_capability_invocation_message_links,
            inspect_message_capability_result_provenance,
        )
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.bootstrap.home.paths import ensure_home
        from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
        from tests.support.conversations.events import capability_trace_payload
        from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT

        home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())) / "home")
        provider = self.provider()
        with provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
            trace = session.events.append(
                event_type="kernel.capability.invocation.traced",
                actor_id=None,
                source="kernel.capabilities.invocation",
                payload=capability_trace_payload(),
            )
        seed = create_text_message(
            home=home,
            storage_provider=provider,
            plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
            text="private seed",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        history = self.enroll()
        admitted = self.provider(history)
        result = append_capability_result_message(
            home=home,
            storage_provider=admitted,
            plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
            conversation_id=seed.conversation_id,
            trace_event_id=trace.id,
            text_blocks=("private enrolled result",),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        for inspected in (
            inspect_capability_invocation_message_links(
                home=home, storage_provider=admitted, trace_event_id=trace.id
            ),
            inspect_message_capability_result_provenance(
                home=home, storage_provider=admitted, message_id=result.message_id
            ),
        ):
            self.assertIsNone(inspected.database_error)
            self.assertEqual(inspected.relation_count, 1)
            self.assertEqual(inspected.relations[0].message_id, result.message_id)

    def _statistics_observation(self):
        from branespace.kernel.domain.substrate.native_stats import (
            INPUT_TOKENS,
            NativeStatsObservation,
        )

        return NativeStatsObservation(
            str(uuid4()),
            "test.agent",
            "model.infer",
            "test.model",
            "test.provider",
            {INPUT_TOKENS: 7},
        )

    def _statistics_summary(self, repository):
        from branespace.kernel.services.substrate.events.token_usage import token_usage_summary

        return token_usage_summary(repository, days=30, today=datetime.now(UTC).date())

    def _history_head(self, history):
        with self.provider(history).session(readonly=True) as session, session.read_snapshot():
            return session.events.head_sequence()

    def _assert_statistics_unavailable(self, repository, current):
        from branespace.kernel.domain.substrate.native_stats import AgentRunStatsScope

        head = self._history_head(current)
        for operation in (
            lambda: repository.record(self._statistics_observation()),
            lambda: self._statistics_summary(repository),
            lambda: repository.read_agent_runs((AgentRunStatsScope("invocation", "job", "run"),)),
            repository.rebuild,
        ):
            with self.assertRaises(CoreStorageUnavailable):
                operation()
        self.assertEqual(self._history_head(current), head)

    def test_statistics_round_trip_retains_current_history_after_transition(self):
        history = self.publish_next(self.enroll())
        repository = self.statistics_repository(history)
        observation = self._statistics_observation()
        repository.record(observation)
        repository.record(observation)
        expected = self._statistics_summary(repository)
        self.assertEqual(expected.input_tokens, 7)
        self.assertEqual(expected.reported_calls, 1)
        reopened = self.statistics_repository(history)
        reopened.rebuild()
        self.assertEqual(self._statistics_summary(reopened), expected)

    def test_statistics_captured_before_enrollment_reject_late_optional_reporting(self):
        from branespace.kernel.services.substrate.events.native_stats import InvocationNativeStats

        repository = self.statistics_repository()
        observation = self._statistics_observation()
        recorder = InvocationNativeStats(
            repository,
            **{
                key: value
                for key, value in observation.payload.items()
                if key not in {"metrics", "schema_version"}
            },
        )
        recorder.record(observation.metrics)
        current = self.enroll()
        head = self._history_head(current)
        recorder.finish()
        recorder.finish()
        self.assertEqual(self._history_head(current), head)
        self._assert_statistics_unavailable(repository, current)
        self.assertEqual(
            self._statistics_summary(self.statistics_repository(current)).reported_calls, 0
        )

    def test_statistics_pinned_before_transition_cannot_read_or_change_new_history(self):
        history = self.enroll()
        repository = self.statistics_repository(history)
        repository.record(self._statistics_observation())
        current = self.publish_next(history)
        self._assert_statistics_unavailable(repository, current)
        self.assertEqual(
            self._statistics_summary(self.statistics_repository(current)).reported_calls, 1
        )

    def test_statistics_reject_foreign_history_without_disclosure_or_mutation(self):
        current = self.publish_next(self.enroll())
        for foreign in (
            replace(current, history_id=str(uuid4())),
            replace(current, identity=replace(current.identity, store_id=str(uuid4()))),
            replace(current, transition_digest="0" * 64),
        ):
            self._assert_statistics_unavailable(self.statistics_repository(foreign), current)

    def test_configuration_round_trip_retains_current_history_after_transition(self):
        history = self.publish_next(self.enroll())
        coordinate = dict(scope_type="test", scope_id="history-proof", key="message")
        provider = self.configuration_provider(history)
        with provider.session() as session, session.transaction():
            session.events.append(
                event_type="test.configuration.changed",
                source="test",
                actor_id="test",
                payload={"history_id": history.history_id},
            )
            session.settings_registry.set_value(**coordinate, value=history.history_id)
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.settings_registry.get(**coordinate).value, history.history_id)
            self.assertEqual(
                session.preparation_changes.read().cursor.history_id, history.history_id
            )
        with closing(provider.preparation_reader()) as reader:
            self.assertEqual(reader.read().cursor.history_id, history.history_id)

    def test_already_open_selected_sessions_reject_enrollment_before_new_work(self):
        with ExitStack() as stack:
            sessions = [
                stack.enter_context(provider.session())
                for provider in (self.provider(), self.configuration_provider())
            ]
            self.enroll()
            for session in sessions:
                with self.subTest(session=type(session).__name__):
                    with self.assertRaises(CoreStorageUnavailable), session.transaction():
                        self.fail("an unpinned session admitted work after enrollment")
                    with self.assertRaises(CoreStorageUnavailable), session.read_snapshot():
                        self.fail("an unpinned session read enrolled history")

    def test_already_open_pinned_sessions_reject_later_history_before_reads_and_writes(self):
        history = self.enroll()
        with ExitStack() as stack:
            sessions = [
                stack.enter_context(provider.session())
                for provider in (self.provider(history), self.configuration_provider(history))
            ]
            current = self.publish_next(history)
            for session in sessions:
                with self.subTest(session=type(session).__name__):
                    with self.assertRaises(CoreStorageUnavailable), session.transaction():
                        self.fail("a stale session admitted a mutation")
                    with self.assertRaises(CoreStorageUnavailable), session.read_snapshot():
                        self.fail("a stale session disclosed a new history")
        with self.provider(current).session() as session, session.read_snapshot():
            self.assertEqual(session.history.current(), current)

    def test_retained_preparation_readers_reject_stale_history_and_new_pins_reset_cursors(self):
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangesUnavailable,
        )

        history = self.enroll()
        with ExitStack() as stack:
            readers = [
                stack.enter_context(closing(provider.preparation_reader()))
                for provider in (self.provider(history), self.configuration_provider(history))
            ]
            cursors = [reader.read().cursor for reader in readers]
            current = self.publish_next(history)
            for reader, cursor in zip(readers, cursors, strict=True):
                with self.assertRaises(ProfilePreparationChangesUnavailable):
                    reader.read(cursor=cursor)
            for provider in (self.provider(current), self.configuration_provider(current)):
                with closing(provider.preparation_reader()) as reader:
                    observation = reader.read(cursor=cursors[0])
                    self.assertTrue(observation.invalidate_all)
                    self.assertEqual(observation.cursor.history_id, current.history_id)
                with (
                    provider.session() as session,
                    session.transaction() as scope,
                    self.assertRaises(ProfilePreparationChangesUnavailable),
                ):
                    session.preparation_changes.require_runtime_current(cursors[0], scope=scope)
