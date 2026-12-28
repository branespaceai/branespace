"""Exercise production ownership boundaries with native SQLite handles held past return."""

import argparse
import asyncio
import io
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from functools import partial
from pathlib import Path
from unittest.mock import patch

from branespace.app.cli.sequential.sequential_agent_runs import (
    sequential_agent_run_response_construction_selection_from_args,
)
from branespace.app.cli.sequential.sequential_response_construction_runtime import (
    invoke_local_cli_sequential_response_construction,
)
from branespace.app.runtime.storage import selection
from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime import fence
from branespace.app.services.extensions.runtime import (
    load_and_mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.loading import runtime_loading
from branespace.app.services.governance.capabilities.invocation_traces import commands as traces
from branespace.app.services.models.inference import (
    inspect_model_inference_downstream_binding,
    invoke_model_inference,
    local_model_inference_request_payload,
)
from tests.support.models.scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_PROVIDER_ID,
    grant_scoped_model_infer,
    scoped_fixture,
)
from tests.support.substrate.home import initialized_home


class NativeHandleTestCase(unittest.TestCase):
    @contextmanager
    def observe(self):
        handles = []
        original = sqlite3.connect

        def connect(*args, **kwargs):
            connection = original(*args, **kwargs)
            handles.append(connection)
            self.addCleanup(connection.close)
            return connection

        with patch.object(sqlite3, "connect", connect):
            yield handles

    def assert_all_closed(self, handles):
        self.assertTrue(handles)
        for handle in handles:
            with self.assertRaisesRegex(sqlite3.ProgrammingError, "closed"):
                _ = handle.in_transaction


class RuntimeConsumerStorageTests(NativeHandleTestCase):
    def setUp(self):
        self.home = initialized_home(self.enterContext(tempfile.TemporaryDirectory()))

    def inspect(self, provider=None):
        return inspect_model_inference_downstream_binding(
            home=self.home,
            storage_provider=provider,
            primary_provider_id=None,
            downstream_provider_id=None,
        )

    def mount(self):
        return load_and_mount_plugin_runtime(home=self.home, plugin_source_roots=())

    def test_binding_inspection_borrows_the_supplied_store(self):
        with self.observe() as handles, selection.select_core_storage(self.home) as selected:
            provider = selected.conversation_storage()
            with patch.object(runtime_loading, "select_core_storage", side_effect=AssertionError):
                self.assertTrue(self.inspect(provider).binding_available)
            with provider.session(readonly=True) as session, session.read_snapshot():
                self.assertEqual(session.history.current().identity, selected.binding.identity)
        self.assert_all_closed(handles)

    def test_profile_cleanup_failure_closes_the_owned_mount_and_allows_retry(self):
        for evidenced in (False, True):
            with self.subTest(evidenced=evidenced), self.observe() as handles:
                mounted = self.mount()
                preparations = mounted.profile_preparations
                stop = (
                    partial(mounted._stop_with_evidence, binding=mounted._open_stop_binding())
                    if evidenced
                    else mounted.stop
                )

                with (
                    patch.object(
                        preparations, "close", side_effect=RuntimeError("profile cleanup")
                    ),
                    self.assertRaisesRegex(RuntimeError, "profile cleanup"),
                ):
                    asyncio.run(stop())
                self.assert_all_closed(handles)
                self.assertIsNone(mounted._stop_evidence)
                if evidenced:
                    self.assertIsNotNone(asyncio.run(stop()))
                else:
                    asyncio.run(stop())

    def test_cli_fence_setup_failure_stops_the_unstarted_mount(self):
        with (
            self.observe() as handles,
            patch.object(
                fence,
                "_open_local_cli_sequential_response_construction_runtime_fence",
                side_effect=RuntimeError("fence setup"),
            ),
            self.assertRaisesRegex(RuntimeError, "fence setup"),
        ):
            invoke_local_cli_sequential_response_construction(
                home=self.home,
                plugin_source_roots=(),
                prepare_request_for_resource=lambda _: None,
                selection=sequential_agent_run_response_construction_selection_from_args(
                    argparse.Namespace(response_construction=True),
                ),
                output_stream=io.BytesIO(),
                diagnostic_stream=io.StringIO(),
            )
        self.assert_all_closed(handles)


class StandaloneInferenceStorageTests(NativeHandleTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home, self.sources, self.calls = scoped_fixture(self.root)
        grant_scoped_model_infer(self.home, model_id="deterministic.echo")
        self.arguments = dict(
            home=self.home,
            caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
            command_origin="local.cli",
            provider_id=SCOPED_MODEL_PROVIDER_ID,
            plugin_source_roots=(self.sources,),
            payload=local_model_inference_request_payload(
                input_text="disposable", model_id="deterministic.echo"
            ),
        )

    def test_separately_requested_trace_uses_its_own_short_visit_to_the_original_binding(self):
        with self.observe() as handles:
            result = invoke_model_inference(**self.arguments)
        self.assertEqual(result.invocation_state, "succeeded")
        self.assert_all_closed(handles)
        with self.observe() as handles:
            self.assertEqual(
                traces.trace_capability_provider_invocation_result(result).trace_state, "recorded"
            )
        self.assert_all_closed(handles)
        other = initialized_home(self.root / "other-home")
        with (
            self.observe() as handles,
            patch.object(selection, "_selected_provider", side_effect=AssertionError),
        ):
            stale = traces.trace_capability_provider_invocation_result(
                replace(result, app_home=other)
            )
        self.assertEqual(stale.trace_state, "skipped")
        self.assertEqual(handles, [])
        with selection.select_core_storage(other) as other_storage:
            other_binding = other_storage.binding
        with (
            self.observe() as handles,
            patch.object(selection, "read_bindings", return_value=(None, other_binding)),
            patch.object(selection, "_selected_provider", side_effect=AssertionError),
        ):
            stale = traces.trace_capability_provider_invocation_result(result)
        self.assertEqual(stale.trace_state, "skipped")
        self.assertEqual(handles, [])
