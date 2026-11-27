"""Fixed prompt reads across native commits, callbacks and confirmation failures."""

import subprocess
import sys
from unittest.mock import patch

from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class FixedPromptLoanChecks:
    def fresh_read(self, session):
        from branespace.data_layer.common.transactions.canonical_commands import (
            read_phase_authority,
        )

        result = {}
        for domain in self.sql_reads:

            def acquire(domain=domain):
                self.sql_reads[domain] += 1
                return int(
                    session._connection.execute("SELECT display_name FROM connections").fetchone()[
                        0
                    ]
                )

            result[domain] = read_phase_authority(
                session.transactions, session._connection, domain, acquire
            )
        return result

    def fixed(self, *, absent_proof=False):
        from contextlib import contextmanager, nullcontext

        from branespace.data_layer.common.transactions.canonical_commands import (
            FixedPromptObservation,
        )
        from branespace.data_layer.common.transactions.observations import prompt_domain_command
        from branespace.data_layer.common.transactions.phase import _ClosedCommandPhase

        @contextmanager
        def owned():
            with (
                self.provider.phase_session() as owner,
                owner.admitted_transaction() as (session, scope, _),
                self.observed.bind_session(session),
            ):
                admitted = session.transactions._storage_phase
                fixed = _ClosedCommandPhase(session, scope, admitted.observation, "sqlite")
                self.program_current = True
                with (
                    patch.object(session, "observe_prompt_reads", return_value=None)
                    if absent_proof
                    else nullcontext()
                ):
                    loan = FixedPromptObservation(
                        admitted,
                        fixed,
                        domains=("catalog", "authorization"),
                        program=lambda: self.program_current,
                    )
                session.transactions._storage_phase = fixed
                try:
                    with (
                        prompt_domain_command(
                            session.transactions, preserved=("catalog", "authorization")
                        ),
                        loan.activate(),
                    ):
                        yield session, scope, loan
                    admitted._accepted = admitted, fixed.witness()
                finally:
                    fixed.close()
                    session.transactions._storage_phase = admitted

        return owned()

    def test_another_writer_start_retires_reuse_during_an_unchanged_native_read(self):
        self.read()
        with self.fixed() as (session, scope, loan):
            phase = loan.phase
            cut = phase.read_checkpoint(scope)
            self.assertIs(cut[1], loan)
            changes = loan.proofs["authorization"].local_owner
            writer = changes.begin()
            try:
                row = session._connection.execute("SELECT display_name FROM connections").fetchone()
                self.assertEqual(row[0], "1")
                self.assertIsNone(loan.proof("authorization"))
                self.assertNotEqual(phase.read_checkpoint(scope), cut)
                phase.require_read_unchanged(scope, cut)
                self.assertEqual(self.fresh_read(session), {"catalog": 1, "authorization": 1})
                self.assertEqual(self.sql_reads, {"catalog": 2, "authorization": 2})
            finally:
                changes.settle(writer, outcome="committed", changed=False)

    def test_retiring_prompt_reuse_cannot_mask_a_native_mutation(self):
        self.read()
        with self.assertRaises(TransactionScopeError), self.fixed() as (session, scope, loan):
            cut = loan.phase.read_checkpoint(scope)
            changes = loan.proofs["authorization"].local_owner
            writer = changes.begin()
            try:
                session._connection.execute("UPDATE connections SET display_name='0'")
                loan.phase.require_read_unchanged(scope, cut)
            finally:
                changes.settle(writer, outcome="committed", changed=False)
        self.assertEqual(self.read(), {"catalog": 1, "authorization": 1})

    def test_loan_survives_exact_owned_bookkeeping_without_repeating_fact_sql(self):
        self.read()
        with self.fixed() as (session, scope, loan):
            self.assertEqual(self.read(session), {"catalog": 1, "authorization": 1})
            with loan.owned_fragment():
                session.runtime_commands.create_job_in_current_transaction(
                    scope=scope, job_type="fixture.fixed.loan", payload={}, actor_id=None
                )
            self.assertEqual(self.read(session), {"catalog": 1, "authorization": 1})
        self.assertEqual(self.sql_reads, {"catalog": 1, "authorization": 1})

    def test_raw_native_write_before_reuse_is_rejected(self):
        self.read()
        with (
            self.assertRaisesRegex(TransactionScopeError, "outside its owned fragment"),
            self.fixed() as (session, _, _),
        ):
            session._connection.execute("UPDATE connections SET display_name='0'")
            self.read(session)
        self.assertEqual(self.read(), {"catalog": 1, "authorization": 1})
        self.assertEqual(self.sql_reads, {"catalog": 2, "authorization": 2})

    def test_substitution_and_unknown_nested_command_do_not_lend_old_facts(self):
        from branespace.data_layer.common.transactions.observations import prompt_domain_command

        self.read()
        with self.fixed() as (session, _, loan):
            self.program_current = False
            self.assertIsNone(loan.proof("authorization"))
            self.fresh_read(session)
            self.program_current = True
            with prompt_domain_command(session.transactions, preserved=()):
                session._connection.execute("UPDATE connections SET display_name='0'")
            self.assertIsNone(loan.proof("authorization"))
            self.assertEqual(self.fresh_read(session), {"catalog": 0, "authorization": 0})
        self.assertEqual(self.sql_reads, {"catalog": 3, "authorization": 3})

    def test_program_drift_retires_other_prompt_keys_at_commit(self):
        self.read()  # Two independently retained catalog/authorization keys.
        with self.fixed() as (session, _, loan):
            with loan.owned_fragment():
                session._connection.execute("UPDATE connections SET display_name='0'")
                self.program_current = False
            self.assertFalse(loan.interval.safe)
            self.assertFalse(loan.proofs)
        # No later unknown command may mask the invalidation being tested.
        self.assertEqual(self.read(), {"catalog": 0, "authorization": 0})
        self.assertEqual(self.sql_reads, {"catalog": 2, "authorization": 2})

    def test_missing_initial_proof_keeps_ordinary_fresh_acquisition(self):
        from branespace.data_layer.common.transactions.canonical_commands import (
            read_phase_authority,
        )

        self.read()
        with self.fixed(absent_proof=True) as (session, _, loan):
            self.assertFalse(loan.proofs)
            self.assertFalse(loan.active)
            self.assertIsNone(getattr(loan.phase, "_prompt_observation_loan", None))
            with patch.object(
                loan.interval, "_witness", side_effect=AssertionError("no loan guard")
            ):
                self.assertIsNone(loan.proof("authorization"))
                result = read_phase_authority(
                    session.transactions,
                    session._connection,
                    "absent-proof",
                    lambda: tuple(
                        session._connection.execute(
                            "SELECT display_name FROM connections"
                        ).fetchone()
                    ),
                )
            self.assertEqual(result, ("1",))

    def test_lost_oracle_structural_eligibility_retires_loan(self):
        self.read()
        with self.fixed() as (_, _, loan):
            # Exercise the Oracle-specific eligibility branch with a real loan;
            # native namespace/role mechanics remain the native suite's job.
            loan.interval.dialect = "oracle"
            try:
                with patch.object(
                    loan.transactions, "_writer_change_tracking", return_value=False, create=True
                ) as eligibility:
                    self.assertIsNone(loan.proof("authorization"))
                    eligibility.assert_called_once_with()
                    self.assertFalse(loan.interval.safe)
            finally:
                loan.interval.dialect = "sqlite"
            self.assertIsNone(loan.proof("authorization"))

    def test_fixed_authorization_miss_uses_adapter_without_host_callback(self):
        from branespace.data_layer.common.transactions.canonical_commands import (
            read_prompt_authorization,
        )

        self.read()
        with self.fixed() as (session, scope, loan):
            self.assertIsNotNone(loan.proof("authorization"))
            calls = []

            def read_current():
                calls.append(scope)
                return session._connection.execute(
                    "SELECT display_name FROM connections"
                ).fetchone()[0]

            self.assertEqual(
                read_prompt_authorization(session, self.observed, "authorization", read_current), 1
            )
            self.assertEqual(calls, [])
            self.observed.discard_prompt_facts()
            self.assertEqual(
                read_prompt_authorization(
                    session, self.observed, "authorization", read_current, retain=self.fail
                ),
                "1",
            )
            self.assertEqual(calls, [scope])
            self.assertNotIn("authorization", self.observed._prompt_answers)
            with self.assertRaises(TransactionScopeError):
                self.observed.read_in_session(
                    session, "ordinary", self.fail, dependency="authorization"
                )

    def test_command_close_and_suspension_end_the_loan(self):
        from types import SimpleNamespace

        self.read()
        with self.fixed() as (session, _, loan):
            self.assertIsNotNone(loan.proof("authorization"))
            loan.phase._exit_owner = SimpleNamespace(_suspended=True)
            try:
                self.assertIsNone(loan.proof("authorization"))
            finally:
                loan.phase._exit_owner = None
            self.assertEqual(self.fresh_read(session), {"catalog": 1, "authorization": 1})
        self.assertIsNone(loan.proof("authorization"))

    def test_closed_command_does_not_run_a_host_callback_when_loan_is_unavailable(self):
        from unittest.mock import Mock

        self.read()
        with self.fixed() as (session, _, __):
            self.program_current = False
            callback = Mock(return_value="not called")
            with self.assertRaises(TransactionScopeError):
                self.observed.read_in_session(session, "callback", callback, dependency="catalog")
            callback.assert_not_called()

    def test_independent_writer_is_excluded_then_next_phase_reads_its_change(self):
        self.read()
        script = (
            "import sqlite3,sys; c=sqlite3.connect(sys.argv[1],timeout=0); "
            "c.execute(\"UPDATE connections SET display_name='0'\"); c.commit()"
        )
        with self.fixed() as (session, _, _):
            result = subprocess.run(
                [sys.executable, "-c", script, str(self.provider.path)],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("database is locked", result.stderr)
            self.assertEqual(self.read(session), {"catalog": 1, "authorization": 1})
        generation = self.provider.local_changes.prompt_generation
        result = subprocess.run(
            [sys.executable, "-c", script, str(self.provider.path)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.provider.local_changes.prompt_generation, generation)
        self.assertEqual(self.read(), {"catalog": 0, "authorization": 0})
