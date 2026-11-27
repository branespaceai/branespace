"""Model-start authority and settlement during selected function-tool launch."""

from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.coordinator import (
    execute_function_tool_cli_launch,
)
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.kernel.domain.extensions.runtime import RunState
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError


class ModelStartChecks:
    def test_closed_model_start_preserves_public_launch_and_exact_committed_events(self):
        from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
            SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
        )
        from branespace.kernel.domain.agents.runs.agent_run_primitives import (
            AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
        )

        custody = self.consume()
        start, write = RunStorage.start_model_move, RunStorage.write
        read, receipt = RunStorage.read, RunStorage.inspect_model_move_receipt
        commands = []

        def observed(owner, command, *, phase):
            self.assertIs(owner._phase, phase)
            self.assertIsNotNone(phase.scope)
            commands.append(command)
            with (
                patch.object(
                    phase.session.runtime, "get_job", side_effect=AssertionError("claim job reread")
                ),
                patch.object(
                    phase.session.runtime, "get_run", side_effect=AssertionError("claim Run reread")
                ),
                patch.object(
                    phase.session.agent_run_policy,
                    "read_captured",
                    side_effect=AssertionError("claim policy reread"),
                ),
            ):
                result = start(owner, command, phase=phase)
            self.assertEqual(result.started.payload, command.started_fields)
            self.assertLess(result.selection.sequence, result.intent.sequence)
            self.assertLess(result.intent.sequence, result.started.sequence)
            return result

        @contextmanager
        def no_generic_start(owner, operation):
            self.assertNotIn(operation, {"model_move_start", "model_invocation_started"})
            with write(owner, operation) as phase:
                yield phase

        @contextmanager
        def no_start_read(owner, operation):
            self.assertNotEqual(operation, "model_move_start_preflight")
            with read(owner, operation) as phase:
                yield phase

        def settlement_only(owner, request, *, phase):
            self.assertTrue(request.settled)
            return receipt(owner, request, phase=phase)

        with (
            patch.object(RunStorage, "start_model_move", observed),
            patch.object(RunStorage, "write", no_generic_start),
            patch.object(RunStorage, "read", no_start_read),
            patch.object(RunStorage, "inspect_model_move_receipt", settlement_only),
        ):
            result = execute_function_tool_cli_launch(custody)
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(len(commands), 1)
        self.assertEqual(len(self.source.requests()), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(result.run_id).state, RunState.COMPLETED)
            moves = reader.runtime.list_moves_for_run(result.run_id)
            self.assertEqual(len(moves), 1)
            for event_type in (
                SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
                AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
            ):
                events = reader.events.list_events_by_type(event_types=(event_type,))
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0].payload["move_id"], moves[0].id)
        self.assertTrue(custody._closed)

    def test_model_start_rejects_policy_change_inside_its_writer(self):
        from branespace.kernel.domain.governance.agent_run_policy import AgentRunPolicy

        custody = self.consume()
        start = RunStorage.start_model_move
        commands = []

        def changed(owner, command, *, phase):
            commands.append(command)
            phase.session.agent_run_policy.replace_policy(
                expected_revision=command.current_policy.revision,
                policy=AgentRunPolicy(command.current_policy.policy.maximum_model_rounds + 1),
                scope=phase.scope,
            )
            return start(owner, command, phase=phase)

        with patch.object(RunStorage, "start_model_move", changed):
            result = execute_function_tool_cli_launch(custody)
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(len(commands), 1)
        self.assertEqual(self.source.requests(), [])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_moves_for_run(commands[0].run_id), ())
            self.assertEqual(reader.agent_run_policy.inspect(), commands[0].current_policy)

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

    def test_model_start_keeps_custom_delegation_writer_check(self):
        from branespace.app.services.agents.runs.function_tools.execution.currentness import (
            FunctionToolRunCurrentness,
        )

        self._require_custom_writer_authority_preserved(
            FunctionToolRunCurrentness,
            "require_callback_delegation_revision",
        )

    def test_model_start_keeps_custom_model_writer_check(self):
        from branespace.app.services.agents.tools.execution.model import _BoundFunctionToolModel

        self._require_custom_writer_authority_preserved(_BoundFunctionToolModel, "require_current")

    def test_model_start_keeps_custom_admission_writer_check(self):
        from branespace.app.services.agents.tools.authority.admission import (
            FunctionToolRunAdmission,
        )

        self._require_custom_writer_authority_preserved(
            FunctionToolRunAdmission, "require_model_release"
        )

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

    def test_closed_model_start_cannot_adopt_mutation_during_fact_acquisition(self):
        from branespace.data_layer.common.agent_custody.model_start import command as native_command

        custody = self.consume()
        acquire = native_command._require_facts
        mutations, commands = [], []

        def changed(admitted, command):
            acquire(admitted, command)
            commands.append(command)
            mutations.append(
                admitted.session.events.append(
                    event_type="fixture.model_start.unowned_mutation",
                    actor_id="local.node.operator",
                    source="fixture.model_start",
                    payload={"attempt": "must_roll_back"},
                )
            )

        with (
            patch.object(native_command, "_require_facts", changed),
        ):
            result = execute_function_tool_cli_launch(custody)
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(len(mutations), 1)
        self.assertEqual(self.source.requests(), [])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_moves_for_run(commands[0].run_id), ())
            self.assertIsNone(reader.events.get_event(mutations[0].id))

    def test_closed_model_start_outer_catch_cannot_commit_failed_apply(self):
        custody = self.consume()
        with self.reopen().session(readonly=True) as reader:
            runtime_type = type(reader.runtime)
        create, owner_writer = runtime_type.create_move, RunStorage.model_start_writer
        inserted, caught = [], []

        def failed_fragment(store, **values):
            inserted.append(create(store, **values))
            raise OSError("synthetic apply failure after insertion")

        @contextmanager
        def catch_apply(owner):
            with owner_writer(owner) as phase:
                try:
                    yield phase
                except OSError:
                    caught.append(True)

        with (
            patch.object(runtime_type, "create_move", failed_fragment),
            patch.object(RunStorage, "model_start_writer", catch_apply),
        ):
            result = execute_function_tool_cli_launch(custody)
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(caught, [True])
        self.assertEqual(len(inserted), 1)
        self.assertEqual(self.source.requests(), [])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_moves_for_run(inserted[0].run_id), ())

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

    def test_closed_model_start_rechecks_worker_after_writer_admission(self):
        from branespace.app.services.agents.tools.execution.model_moves import (
            FunctionToolModelMoves,
        )

        custody = self.consume()
        require_live = FunctionToolModelMoves._require_start_lifetime
        stopped = []

        def exited(owner, identity):
            self.assertIsNotNone(owner._storage._phase.scope)
            worker = owner._bound.session._worker
            worker._process.terminate()
            worker._process.wait(timeout=10)
            stopped.append(identity.run_id)
            return require_live(owner, identity)

        with (
            patch.object(FunctionToolModelMoves, "_require_start_lifetime", exited),
        ):
            result = execute_function_tool_cli_launch(custody)
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(len(stopped), 1)
        self.assertEqual(self.source.requests(), [])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_moves_for_run(stopped[0]), ())

    def test_model_start_rejects_record_scalar_callbacks_without_invoking_them(self):
        from dataclasses import fields

        from branespace.app.services.agents.tools.execution import model_moves

        custody = self.consume()
        command_type = model_moves.FunctionToolModelStartCommand
        observed, rejected = [], []

        class SuppliedString(str):
            def strip(value, *arguments):
                observed.append(True)
                return super().strip(*arguments)

        def checked_command(*arguments):
            command = command_type(*arguments)
            supplied = object.__new__(type(command.run))
            for field in fields(command.run):
                object.__setattr__(supplied, field.name, getattr(command.run, field.name))
            object.__setattr__(supplied, "id", SuppliedString(command.run.id))
            with self.assertRaisesRegex(ValueError, "caller-owned scalar"):
                replace(command, run=supplied)
            with self.assertRaisesRegex(ValueError, "child_mismatch"):
                replace(
                    command,
                    started_fields={**command.started_fields, "invocation_id": str(uuid4())},
                )
            rejected.append(True)
            return command

        with patch.object(model_moves, "FunctionToolModelStartCommand", checked_command):
            result = execute_function_tool_cli_launch(custody)
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(rejected, [True])
        self.assertEqual(observed, [])

    def test_closed_model_start_rejects_wrapper_backing_without_executing_callbacks(self):
        from collections.abc import Mapping
        from dataclasses import fields
        from types import MappingProxyType

        from branespace.kernel.domain.substrate.json_values import FrozenJsonArray

        custody = self.consume()
        original = RunStorage.start_model_move
        callbacks, runs, attempts = [], [], []

        class SuppliedMapping(Mapping):
            def __iter__(self):
                callbacks.append("iter")
                return iter(())

            def __len__(self):
                callbacks.append("len")
                return 0

            def __getitem__(self, key):
                callbacks.append("getitem")
                raise KeyError(key)

        def substitute(command, name, value):
            result = object.__new__(type(command))
            for field in fields(command):
                object.__setattr__(result, field.name, getattr(command, field.name))
            object.__setattr__(result, name, value)
            return result

        def guarded(owner, command, *, phase):
            runs.append(command.run_id)
            supplied = MappingProxyType(SuppliedMapping())
            array = FrozenJsonArray(iter(()))
            array._values = SuppliedMapping()
            for value in (supplied, {"nested": supplied}, {"nested": array}):
                altered = substitute(command, "selection_fields", value)
                with self.assertRaisesRegex(ValueError, "caller-owned value"):
                    altered.detached_for_apply()
                attempts.append(True)
            self.assertEqual(callbacks, [])
            # The actual session apply must reject the same exact wrapper before
            # any fixed parent acquisition or canonical mutation can proceed.
            return original(owner, substitute(command, "selection_fields", supplied), phase=phase)

        with patch.object(RunStorage, "start_model_move", guarded):
            result = execute_function_tool_cli_launch(custody)
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(attempts, [True, True, True])
        self.assertEqual(callbacks, [])
        self.assertEqual(self.source.requests(), [])
        self.assertEqual(len(runs), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_moves_for_run(runs[0]), ())
