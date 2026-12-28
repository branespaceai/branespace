"""Initial authority captures retain custom dispatch and cleanup deadlines."""

import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.function_tools.preparation import authority, initial
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.data_layer.common.transactions.connections import ConnectionOwner
from tests.integration.agents.function_tools.remote_storage import test_launch
from tests.integration.agents.function_tools.write_ownership.read_preparation import (
    active_read,
    generation_refusal,
)


class InitialAuthorityCaptureTests(unittest.TestCase):
    def setUp(self):
        self.case = test_launch.SQLiteRemoteLaunchTests("runTest")
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.case.arrange_profile()
        self.owner = self.case.prepare_owner()

    def capture(self):
        return authority.capture_function_tool_initial_authority(self.case.prepared)

    def assert_no_execution(self):
        self.assertEqual(self.case.source.requests(), [])
        self.assertFalse(self.case.source.computer_calls.exists())
        with self.case.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_jobs(), ())

    @contextmanager
    def acquisitions(self):
        original, acquired = ConnectionOwner.lease, []

        @contextmanager
        def counted(owner, *args, **kwargs):
            acquired.append(owner)
            with original(owner, *args, **kwargs) as handle:
                yield handle

        with patch.object(ConnectionOwner, "lease", counted):
            yield acquired

    def _custom_grant_method(self, name, *, restores):
        kind = FunctionToolProfileAuthority
        original, reached = kind.__dict__[name], []
        with active_read(RunStorage, "read") as active:

            def custom(receiver, *args, **arguments):
                reached.append(bool(active))
                self.assertEqual(arguments, {})
                if restores:
                    setattr(kind, name, original)
                method = original.__func__ if isinstance(original, classmethod) else original
                return method(receiver, *args, **arguments)

            replacement = classmethod(custom) if isinstance(original, classmethod) else custom
            with patch.object(kind, name, replacement), self.acquisitions() as acquired:
                observed = self.capture()
        self.assertEqual(reached, [False])
        self.assertGreater(len(acquired), 1)
        self.assertIs(observed.function_tool_consent, self.case.prepared)
        self.assert_no_execution()

    def test_self_restoring_grant_factory_keeps_ordinary_call_shape(self):
        self._custom_grant_method("from_initial_consent", restores=True)

    def test_self_restoring_grant_deriver_keeps_ordinary_call_shape(self):
        self._custom_grant_method("_derive", restores=True)

    def test_self_restoring_grant_descriptor_runs_only_on_ordinary_path(self):
        kind, reached = FunctionToolProfileAuthority, []
        original = kind.__dict__["_derive"]
        with active_read(RunStorage, "read") as active:

            def supplied(owner):
                reached.append(bool(active))
                kind._derive = original
                return original.__get__(owner, kind)

            with patch.object(kind, "_derive", property(supplied)), self.acquisitions() as acquired:
                observed = self.capture()
        self.assertEqual(reached, [False])
        self.assertGreater(len(acquired), 1)
        self.assertIs(observed.function_tool_consent, self.case.prepared)
        self.assert_no_execution()

    def _assert_generation_callback(self, *, restores):
        with (
            generation_refusal(self.case.profile, RunStorage, "read", restores=restores) as reached,
            self.assertRaises(initial.FunctionToolInitialConsentUnavailable),
        ):
            self.capture()
        self.assertEqual(reached, [False])
        self.assert_no_execution()

    def test_self_restoring_generation_callback_keeps_ordinary_capture(self):
        self._assert_generation_callback(restores=True)

    def test_self_restoring_provider_read_refusal_stays_observable(self):
        provider = self.case.profile.agent.generation._publication_metadata.storage_provider
        kind, reached = type(provider), []
        original = kind.phase_session
        with active_read(RunStorage, "read") as active:

            def refuse(receiver, *args, **arguments):
                if receiver is provider and arguments.get("readonly") is True:
                    reached.append(bool(active))
                    kind.phase_session = original
                    raise RuntimeError("synthetic selected readonly refusal")
                return original(receiver, *args, **arguments)

            with (
                patch.object(kind, "phase_session", refuse),
                self.assertRaises(initial.FunctionToolInitialConsentUnavailable),
            ):
                self.capture()
        self.assertEqual(reached, [False])
        self.assert_no_execution()
