"""Run currentness and invocation row ownership across selected storage adapters."""

from contextlib import nullcontext
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class InvocationRowsContract:
    def test_read_phase_shares_detached_invocation_facts_but_next_phase_reads_again(self):
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )
        from branespace.data_layer.common.agent_custody.currentness import invocation_graph

        self.arrange()
        request = self.invocation_request()
        observed = self.enterContext(
            PreparationObservations(
                provider=self.storage.provider, history=self.history, require_local=lambda: None
            )
        )
        with self.storage.read("fixture_prompt_history") as phase:
            observed.read_in_session(
                phase.session, "fixture.history", lambda: (), dependency="history"
            )
        with patch.object(invocation_graph, "_read", wraps=invocation_graph._read) as acquire:
            acquisitions = 0
            for open_phase in (self.storage.read, self.storage.write) * 2:
                with open_phase("fixture_same_phase_graph") as phase:
                    read = phase.session.read_function_tool_invocation_currentness
                    first = read(request, scope=phase.scope)
                    payload = dict(first.job.payload)
                    object.__setattr__(first.job, "payload", {"consumer": "changed"})
                    second = read(request, scope=phase.scope)
                    self.assertEqual(second.job.payload, payload)
                    # Independent writer getters retain their original fresh
                    # graph acquisition on every engine. Only a read snapshot
                    # shares its facts; the explicit invocation-parent owner is
                    # tested separately below, with its original 2/3 guards.
                    acquisitions += 1 if phase.scope is None else 2
                    self.assertEqual(acquire.call_count, acquisitions)
                    self.assertIsNot(first.turn, second.turn)

    def test_invocation_facts_match_original_writer_and_readback_without_reopening(self):
        from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
            invocation_parent_rows,
        )
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        self.arrange()
        request = self.invocation_request()
        for name, open_phase in (
            ("writer", lambda: self.storage.write("fixture_invocation")),
            ("readback", self.storage._tool_revalidation_readback),
            ("read", lambda: self.storage.read("fixture_invocation")),
        ):
            rows = None
            with self.subTest(owner=name), open_phase() as phase:
                session = phase.session
                expected = (
                    session.runtime.get_job(request.job_id),
                    session.runtime.get_run(request.run_id),
                    session.sequential_delegations.get(request.delegation_id),
                    self.outer._selected.turn(
                        job_id=request.job_id, run_id=request.run_id, phase=phase
                    ),
                )
                with (
                    patch.object(
                        type(self.provider),
                        "session",
                        side_effect=AssertionError("reopened provider"),
                    ),
                    patch.object(
                        session,
                        "observe_core_writer_reads",
                        side_effect=AssertionError("unnecessary reuse clock"),
                    ),
                ):
                    native_phase = session.transactions._storage_phase
                    # SQLite stamps are local; network witness assertions remain unchanged.
                    native_method = "checkpoint" if self.dialect == "sqlite" else "_observe"
                    if native_phase is not None and self.dialect == "sqlite":
                        self.assertIsNotNone(session.transactions._phase_guard)
                        self.assertTrue(session.transactions._phase_guard_active)
                    with (
                        nullcontext()
                        if native_phase is None
                        else patch.object(
                            native_phase,
                            native_method,
                            wraps=getattr(native_phase, native_method),
                        )
                    ) as native:
                        facts = session.read_function_tool_invocation_currentness(
                            request, scope=phase.scope
                        )
                        if native is not None:
                            native.assert_not_called()
                    self.assertEqual((facts.job, facts.run, facts.delegation, facts.turn), expected)
                    self.assertEqual(facts.private_turn, facts.turn.turn)
                    self.assertIsNot(facts.private_turn, facts.turn.turn)
                    self.assertEqual(facts.revision, session._expected_revision)
                    self.assertIsNot(facts.revision, session._expected_revision)
                    with invocation_parent_rows(self.outer, phase) as rows:
                        self.assertIsNotNone(rows)
                        observed = []
                        acquire = session.read_function_tool_invocation_currentness

                        def capture(*args, _acquire=acquire, _observed=observed, **kwargs):
                            value = _acquire(*args, **kwargs)
                            _observed.append(value)
                            return value

                        with (
                            patch.object(
                                session, "read_function_tool_invocation_currentness", capture
                            ),
                            (
                                nullcontext()
                                if native_phase is None
                                else patch.object(
                                    native_phase,
                                    native_method,
                                    wraps=getattr(native_phase, native_method),
                                )
                            ) as boundary_native,
                        ):
                            first = self.outer._rows(phase=phase, row_read=rows)
                            payload = dict(observed[0].job.payload)
                            object.__setattr__(observed[0].job, "payload", {"fixture": "discard"})
                            second = self.outer._rows(phase=phase, row_read=rows)
                            if boundary_native is not None:
                                # The first acquisition checks the supplied callback boundary;
                                # reuse checks the original checkpoint once.
                                self.assertEqual(boundary_native.call_count, 2)
                            isolated = rows.read()
                            self.assertEqual(isolated.job.payload, payload)
                            object.__setattr__(
                                isolated.job, "payload", {"fixture": "consumer edit"}
                            )
                            self.assertEqual(rows.read().job.payload, payload)
                        self.assertEqual(len(observed), 1)
                        self.assertEqual(first, second)
                        self.assertIsNot(first, second)
                    self.assertIsNone(rows.facts)
                with self.assertRaises(TransactionScopeError):
                    session.read_function_tool_invocation_currentness(request, scope=object())
            if rows is not None:
                with self.assertRaises(TransactionScopeError):
                    rows.read()

    def test_read_invocation_rejects_foreign_and_expired_native_checkpoints(self):
        from copy import copy

        self.arrange()
        request = self.invocation_request()
        with self.storage.read("fixture_read_checkpoint") as phase:
            session, transactions = phase.session, phase.session.transactions
            checkpoint = transactions.phase_checkpoint(None)
            foreign = copy(transactions)
            with self.assertRaises(TransactionScopeError):
                foreign.phase_checkpoint(None)
            with self.assertRaises(TransactionScopeError):
                foreign.require_phase_unchanged(None, checkpoint)
            with self.assertRaises(TransactionScopeError):
                session.read_function_tool_invocation_currentness(
                    request,
                    scope=None,
                    checkpoint=(object(), checkpoint[1]),
                )
            with self.assertRaises(TransactionScopeError):
                transactions.accept_phase_owned_writes(None)
        with self.assertRaises(TransactionScopeError):
            transactions.require_phase_unchanged(None, checkpoint)
        with (
            self.storage.read("fixture_fresh_read_checkpoint") as phase,
            self.assertRaises(TransactionScopeError),
        ):
            phase.session.read_function_tool_invocation_currentness(
                request,
                scope=None,
                checkpoint=checkpoint,
            )

    def test_invocation_rows_reject_same_history_revision_rebase(self):
        from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
            invocation_parent_rows,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        self.arrange()
        with self.storage.write("fixture_revision") as phase:
            session = phase.session
            with invocation_parent_rows(self.outer, phase) as rows:
                first = rows.read()
                revision = replace(first.revision, revision=first.revision.revision + 1)
                # A matching history never authorizes a new provider revision.
                with (
                    patch.object(session, "_expected_revision", revision),
                    self.assertRaises((CoreStorageUnavailable, TransactionScopeError)),
                ):
                    rows.read()
                acquire = session.read_function_tool_invocation_currentness

                def rebase(*args, **kwargs):
                    return replace(acquire(*args, **kwargs), revision=revision)

                with (
                    patch.object(session, "read_function_tool_invocation_currentness", rebase),
                    self.assertRaisesRegex(TransactionScopeError, "reader changed"),
                ):
                    rows.read()
                for invalid in (
                    None,
                    replace(
                        revision,
                        identity=replace(
                            revision.identity,
                            store_id=str(uuid4()),
                        ),
                    ),
                ):
                    with self.assertRaises(ValueError):
                        replace(first, revision=invalid)

    def test_invocation_callback_write_cannot_rebase_the_supplied_checkpoint(self):
        from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
            invocation_parent_rows,
        )

        self.arrange()
        with self.storage.read("fixture_before_callback") as phase:
            before = phase.session.events.head_sequence()
        with (
            self.assertRaises(TransactionScopeError),
            self.storage.write("fixture_changed_callback") as phase,
            invocation_parent_rows(self.outer, phase) as rows,
        ):
            first = rows.read()
            phase.session.events.append_in_current_transaction(
                scope=phase.scope,
                event_type="fixture.callback_change",
                source="fixture",
                actor_id=None,
                payload={},
            )
            # The same original checkpoint reaches the acquisition. A new
            # checkpoint here would incorrectly admit the callback's mutation.
            with patch.object(rows, "require_facts", wraps=rows.require_facts) as validate:
                try:
                    rows.read()
                finally:
                    validate.assert_not_called()
            self.assertIsNotNone(first)
        with self.storage.read("fixture_after_callback") as phase:
            self.assertEqual(phase.session.events.head_sequence(), before)

    def test_invocation_acquisition_rejects_revision_change_during_read(self):
        from importlib import import_module

        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        self.arrange()
        with self.storage.write("fixture_revision_change") as phase:
            session = phase.session
            adapter = import_module(type(session).__module__)._INVOCATION_GRAPH
            acquire, revision = adapter.acquire, session._expected_revision

            def replace_revision(*args, **kwargs):
                facts = acquire(*args, **kwargs)
                session._expected_revision = replace(revision, revision=revision.revision + 1)
                return facts

            try:
                with (
                    patch.object(adapter, "acquire", replace_revision),
                    self.assertRaises((CoreStorageUnavailable, TransactionScopeError)),
                ):
                    session.read_function_tool_invocation_currentness(
                        self.invocation_request(),
                        scope=phase.scope,
                    )
            finally:
                session._expected_revision = revision

    def test_invocation_acquisition_rejects_guard_revision_replacement(self):
        self.arrange()
        with self.storage.write("fixture_exit_guard") as phase:
            session = phase.session
            require, revision = session.require_participants, session._expected_revision
            calls = 0

            def replace_after_validation(scope):
                nonlocal calls
                require(scope)
                calls += 1
                if calls == 2:
                    session._expected_revision = replace(revision, revision=revision.revision + 1)

            try:
                with (
                    patch.object(session, "require_participants", replace_after_validation),
                    self.assertRaisesRegex(TransactionScopeError, "original owner"),
                ):
                    session.read_function_tool_invocation_currentness(
                        self.invocation_request(),
                        scope=phase.scope,
                    )
            finally:
                session._expected_revision = revision
