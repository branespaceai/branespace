"""Fixed prompt reads across native commits, callbacks and confirmation failures."""

from unittest.mock import patch


class FixedPromptLoanChecks:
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
