"""Run currentness and invocation row ownership across selected storage adapters."""

from contextlib import nullcontext
from dataclasses import replace
from unittest.mock import patch

from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class InvocationRowsContract:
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
