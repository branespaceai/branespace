"""Model-start authority and settlement during selected function-tool launch."""

from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.coordinator import (
    execute_function_tool_cli_launch,
)
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError


class ModelStartChecks:
    def _require_custom_writer_authority_preserved(self, owner_type, method_name):
        custody = self.consume()
        original = getattr(owner_type, method_name)
        writer_checks = []

        def writer_only_denial(owner, *args, **values):
            phase = args[0] if args else values.get("storage_phase", values.get("phase"))
            if phase.scope is not None:
                writer_checks.append(True)
                raise ValueError("fixture_writer_authority_denied")
            return original(owner, *args, **values)

        with patch.object(owner_type, method_name, writer_only_denial):
            result = execute_function_tool_cli_launch(custody)
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(writer_checks, [True])
        self.assertEqual(self.source.requests(), [])
        self.assertTrue(custody._closed)

    def test_closed_model_start_lost_commit_reply_is_unknown_without_dispatch_or_retry(self):
        custody = self.consume()
        start, owner_writer = RunStorage.start_model_move, RunStorage.model_start_writer
        commands = []

        def observed(owner, command, *, phase):
            commands.append(command)
            return start(owner, command, phase=phase)

        @contextmanager
        def lost(owner):
            with owner_writer(owner) as phase:
                yield phase
            raise TransactionCommitOutcomeUnknownError("synthetic model start reply loss")

        with (
            patch.object(RunStorage, "start_model_move", observed),
            patch.object(RunStorage, "model_start_writer", lost),
        ):
            result = execute_function_tool_cli_launch(custody)
        self.assertEqual(result.state, "outcome_unknown", result.reason_code)
        self.assertEqual(len(commands), 1)
        self.assertEqual(self.source.requests(), [])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(len(reader.runtime.list_moves_for_run(commands[0].run_id)), 1)

    def test_closed_model_start_caught_fragment_failure_still_rolls_back(self):
        from branespace.data_layer.common.agent_custody.model_start import command as native_command
        from branespace.kernel.domain.models.model_invocations import (
            MODEL_INVOCATION_STARTED_EVENT_TYPE,
        )

        custody = self.consume()
        with self.reopen().session(readonly=True) as reader:
            events_type = type(reader.events)
        append, write = events_type.append, native_command._write
        inserted, caught = [], []

        def failed_fragment(store, **values):
            event = append(store, **values)
            if values["event_type"] == MODEL_INVOCATION_STARTED_EVENT_TYPE:
                inserted.append(event)
                raise OSError("synthetic failure after child started insertion")
            return event

        def caught_fragment(phase, command):
            try:
                return write(phase, command)
            except OSError:
                caught.append(command)
                return None

        with (
            patch.object(events_type, "append", failed_fragment),
            patch.object(native_command, "_write", caught_fragment),
        ):
            result = execute_function_tool_cli_launch(custody)
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(len(inserted), 1)
        self.assertEqual(len(caught), 1)
        self.assertEqual(self.source.requests(), [])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_moves_for_run(caught[0].run_id), ())
            self.assertIsNone(reader.events.get_event(inserted[0].id))

    def test_closed_model_start_false_cleanup_receipt_is_unknown_after_commit(self):
        from types import SimpleNamespace

        custody = self.consume()
        owner_writer = RunStorage.model_start_writer
        sessions = []

        @contextmanager
        def failed_cleanup(owner):
            provider_type = type(owner.provider)
            phase_session = provider_type.phase_session

            @contextmanager
            def changed(provider, **options):
                with phase_session(provider, **options) as native:
                    yield native
                if sessions and native._session is sessions[-1]:
                    native._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

            with (
                patch.object(provider_type, "phase_session", changed),
                owner_writer(owner) as phase,
            ):
                sessions.append(phase.session)
                yield phase

        with (
            patch.object(RunStorage, "model_start_writer", failed_cleanup),
        ):
            result = execute_function_tool_cli_launch(custody)
        self.assertEqual(result.state, "outcome_unknown", result.reason_code)
        self.assertEqual(len(sessions), 1)
        self.assertEqual(self.source.requests(), [])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(len(reader.runtime.list_moves_for_run(result.run_id)), 1)
