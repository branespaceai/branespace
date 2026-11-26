"""Oracle writer custody and the lifetime of a confirmed storage history."""

from unittest.mock import patch


class OracleWriterHistoryChecks:
    def test_locked_entry_reads_each_check_the_native_writer_once_and_refuse_rollback_drift(self):
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError
        from tests.support.agents.performance.timer import StageTimer

        provider = self.selected()
        with provider.phase_session(readonly=True) as owner, owner.admitted_read() as (session, _):
            expected = session.observe_prompt_reads(dependency="history")
        self.assertIsNotNone(expected)
        self.addCleanup(provider.local_changes.track_prompt_history())
        reached_rollback = False
        with (
            self.assertRaises(TransactionScopeError),
            provider.phase_session() as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            timer = StageTimer()
            timer.watch(OracleUnitOfWork._native_witness, kind="count", label="writer_check")
            with timer:
                for _ in range(3):
                    self.assertEqual(session.observe_prompt_reads(dependency="history"), expected)
            self.assertEqual(
                sum(
                    item["calls"]
                    for item in timer.snapshot()["calls"]
                    if item["boundary"] == "writer_check"
                ),
                3,
            )
            checkpoint = session.transactions.phase_checkpoint(scope)
            execute(session._connection, "SAVEPOINT prompt_read_guard")
            execute(
                session._connection,
                "UPDATE relation_participants SET target_id=target_id WHERE ROWNUM=1",
            )
            execute(session._connection, "ROLLBACK TO prompt_read_guard")
            reached_rollback = True
            proof = session.observe_prompt_reads(dependency="history")
            self.assertIsNone(proof)
            session.transactions.require_phase_unchanged(scope, checkpoint)
        self.assertTrue(reached_rollback)

    def test_selected_current_reader_withholds_facts_after_substituted_acquisition_writes(self):
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.data_layer.oracle.runtime import history
        from branespace.data_layer.oracle.transactions.fixed_reads import fixed_current_reader
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        provider = self.selected()
        with provider.phase_session() as owner:
            self.assertTrue(fixed_current_reader(owner._session, owner._acquire_current))
            original = history._read_current_admission
            calls = []

            def supplied(connection, **options):
                facts = original(connection, **options)
                execute(connection, "UPDATE relation_participants SET target_id=target_id")
                calls.append(True)
                return facts

            with patch.object(history, "_read_current_admission", supplied):
                self.assertFalse(fixed_current_reader(owner._session, owner._acquire_current))
                with self.assertRaises(TransactionScopeError), owner.admitted_transaction():
                    self.fail("An acquisition that wrote disclosed its facts")
            self.assertEqual(calls, [True])

    def test_only_unchanged_locked_writer_shares_its_canonical_confirmation(self):
        from branespace.data_layer.oracle.runtime.history import read_current_admission
        from tests.support.agents.performance.timer import StageTimer

        provider = self.selected()
        self.addCleanup(provider.local_changes.track_prompt_history())
        for write, expected in ((False, 1), (True, 2)):
            timer = StageTimer()
            timer.watch(read_current_admission, kind="count", label="canonical")
            with (
                self.subTest(write=write),
                provider.phase_session() as owner,
                timer,
                owner.admitted_transaction() as (session, scope, _),
            ):
                self.assertIsNotNone(session.transactions._prompt_write_interval)
                if write:
                    session.runtime_commands.create_job_in_current_transaction(
                        scope=scope, job_type="fixture.prompt", payload={}, actor_id=None
                    )
            self.assertEqual(
                sum(
                    item["calls"]
                    for item in timer.snapshot()["calls"]
                    if item["boundary"] == "canonical"
                ),
                expected,
            )

    def test_first_history_observation_inside_callback_keeps_original_phase(self):
        provider = self.selected()
        self.assertFalse(provider.local_changes.prompt_reads_active)
        with provider.phase_session() as owner, owner.admitted_transaction() as (session, scope, _):
            checkpoint = session.transactions.phase_checkpoint(scope)
            first = session.observe_prompt_reads(dependency="history")
            self.assertIsNotNone(first)
            session.transactions.require_phase_unchanged(scope, checkpoint)
            self.assertEqual(session.observe_prompt_reads(dependency="history"), first)
            self.assertIsNone(session.transactions._prompt_write_interval)

    def test_retained_history_still_acquires_clock_before_phase_and_survives_owned_write(self):
        provider = self.selected()
        with provider.phase_session(readonly=True) as owner, owner.admitted_read() as (session, _):
            first = session.observe_prompt_reads(dependency="history")
        remove = provider.local_changes.track_prompt_history()
        self.addCleanup(remove)
        with provider.phase_session() as owner, owner.admitted_transaction() as (session, scope, _):
            self.assertIsNotNone(session.transactions._prompt_write_interval)
            checkpoint = session.transactions.phase_checkpoint(scope)
            self.assertEqual(session.observe_prompt_reads(dependency="history"), first)
            session.transactions.require_phase_unchanged(scope, checkpoint)
            session.runtime_commands.create_job_in_current_transaction(
                scope=scope,
                job_type="fixture.prompt.proof",
                payload={},
                actor_id=None,
            )
            self.assertEqual(session.observe_prompt_reads(dependency="history"), first)
        with provider.phase_session(readonly=True) as owner, owner.admitted_read() as (session, _):
            self.assertEqual(session.observe_prompt_reads(dependency="history"), first)

    def test_late_history_observation_cannot_hide_callback_dml_or_savepoint_rollback(self):
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        provider = self.selected()
        for rollback in (False, True):
            reached_mutation = False
            with (
                self.subTest(rollback=rollback),
                self.assertRaises(TransactionScopeError),
                provider.phase_session() as owner,
                owner.admitted_transaction() as (session, scope, _),
            ):
                checkpoint = session.transactions.phase_checkpoint(scope)
                session.observe_prompt_reads(dependency="history")
                session.transactions.require_phase_unchanged(scope, checkpoint)
                if rollback:
                    execute(session._connection, "SAVEPOINT callback_write")
                execute(session._connection, "UPDATE relation_participants SET target_id=target_id")
                reached_mutation = True
                if rollback:
                    execute(session._connection, "ROLLBACK TO callback_write")
                session.transactions.require_phase_unchanged(scope, checkpoint)
            self.assertTrue(reached_mutation)
