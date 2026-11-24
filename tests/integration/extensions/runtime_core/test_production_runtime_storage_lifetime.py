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
from branespace.app.services.agents.runs.managed.runtime_contracts import (
    ManagedRuntimeContractsUnavailable,
    load_managed_runtime_contracts,
)
from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime import fence
from branespace.app.services.extensions.runtime import (
    load_and_mount_plugin_runtime,
    load_plugin_runtime_providers,
)
from branespace.app.services.extensions.runtime.loading import runtime_loading
from branespace.app.services.governance.capabilities.invocation_envelopes import (
    queries as envelopes,
)
from branespace.app.services.governance.capabilities.invocation_preflights import (
    queries as preflights,
)
from branespace.app.services.governance.capabilities.invocation_traces import commands as traces
from branespace.app.services.models.inference import (
    binding_inspection,
    inspect_model_inference_downstream_binding,
    invoke_model_inference,
    invoke_model_inference_with_trace,
    local_model_inference_request_payload,
)
from tests.support.models.scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_PROVIDER_ID,
    grant_scoped_model_infer,
    scoped_fixture,
)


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
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        selection.initialize_selected_core(self.home, engine="sqlite")

    def inspect(self, provider=None):
        return inspect_model_inference_downstream_binding(
            home=self.home,
            storage_provider=provider,
            primary_provider_id=None,
            downstream_provider_id=None,
        )

    def mount(self):
        return load_and_mount_plugin_runtime(home=self.home, plugin_source_roots=())

    def test_binding_inspection_closes_its_selection_on_return_and_error(self):
        with self.observe() as handles:
            self.assertTrue(self.inspect().binding_available)
        self.assert_all_closed(handles)
        with (
            self.observe() as handles,
            patch.object(
                binding_inspection, "plan_model_inference_provider_bindings", side_effect=ValueError
            ),
            self.assertRaises(ValueError),
        ):
            self.inspect()
        self.assert_all_closed(handles)

    def test_binding_inspection_borrows_the_supplied_store(self):
        with self.observe() as handles, selection.select_core_storage(self.home) as selected:
            provider = selected.conversation_storage()
            with patch.object(runtime_loading, "select_core_storage", side_effect=AssertionError):
                self.assertTrue(self.inspect(provider).binding_available)
            with provider.session(readonly=True) as session, session.read_snapshot():
                self.assertEqual(session.history.current().identity, selected.binding.identity)
        self.assert_all_closed(handles)

    def test_managed_contracts_reject_a_missing_provider_before_selection(self):
        with (
            self.observe() as handles,
            patch.object(runtime_loading, "select_core_storage", side_effect=AssertionError),
            self.assertRaises(ManagedRuntimeContractsUnavailable),
        ):
            load_managed_runtime_contracts(
                home=self.home,
                plugin_source_roots=(),
                storage_provider=None,
                agent_provider_id="fixture.agent",
                model_provider_id="fixture.model",
                model_id="echo",
            )
        self.assertEqual(handles, [])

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

    def test_unsettled_evidenced_stop_retains_storage_until_retry(self):
        with self.observe() as handles:
            mounted = self.mount()
            binding = mounted._open_stop_binding()
            with patch.object(
                type(mounted.computer_resources), "_stop_with_evidence", return_value=None
            ):
                self.assertIsNone(asyncio.run(mounted._stop_with_evidence(binding=binding)))
                self.assertIsNotNone(mounted._owned_storage)
            self.assertIsNotNone(asyncio.run(mounted._stop_with_evidence(binding=binding)))
        self.assert_all_closed(handles)

    def test_plain_stop_cannot_close_storage_under_an_active_callback(self):
        from branespace.app.services.extensions.runtime.mounted.scopes import (
            PluginRuntimeOperationScopeUnavailable,
        )

        with self.observe() as handles:
            mounted = self.mount()
            scope = mounted.open_operation_scope()
            with self.assertRaises(PluginRuntimeOperationScopeUnavailable):
                scope._run_while_active(lambda: asyncio.run(mounted.stop()))
            self.assertIsNotNone(mounted._owned_storage)
            asyncio.run(mounted.stop())
        self.assert_all_closed(handles)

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

    def test_failed_preflight_and_envelope_handoffs_release_the_runtime(self):
        arguments = dict(
            home=self.home,
            caller_plugin_id="fixture.caller",
            capability_name="fixture.read",
            command_origin="local.cli",
        )
        for module, function, arguments_for_call, projection in (
            (
                preflights,
                preflights.inspect_capability_invocation_preflight,
                arguments,
                "result_from_admission",
            ),
            (
                envelopes,
                envelopes.prepare_capability_invocation_envelope,
                {**arguments, "payload": {}},
                "result_without_envelope",
            ),
        ):
            with (
                self.subTest(projection=projection),
                self.observe() as handles,
                patch.object(module, projection, side_effect=RuntimeError("projection failed")),
                self.assertRaisesRegex(RuntimeError, "projection failed"),
            ):
                function(**arguments_for_call)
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

    def test_combined_trace_uses_one_selection_and_closes_after_recording(self):
        with (
            self.observe() as handles,
            patch.object(
                runtime_loading, "select_core_storage", wraps=selection.select_core_storage
            ) as selected,
            patch.object(
                selection,
                "select_core_storage",
                side_effect=AssertionError("unexpected reselection"),
            ),
        ):
            traced = invoke_model_inference_with_trace(**self.arguments)
        self.assertEqual(
            (traced.invocation_result.invocation_state, traced.trace_state),
            ("succeeded", "recorded"),
        )
        selected.assert_called_once()
        self.assert_all_closed(handles)
        self.assertIsNone(traced.invocation_result._storage_provider)
        self.assertIsNone(traced.invocation_result.preparation.preflight.runtime_loading_result)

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
        other = self.root / "other-home"
        selection.initialize_selected_core(other, engine="sqlite")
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

    def test_failure_after_preparation_and_borrowed_runtime_lifetime(self):
        def invalid_requirements():
            raise ValueError("invalid requirements")
            yield

        with self.observe() as handles, self.assertRaisesRegex(ValueError, "invalid requirements"):
            invoke_model_inference(
                **self.arguments, downstream_requirement_declarations=invalid_requirements()
            )
        self.assert_all_closed(handles)

        with (
            self.observe() as handles,
            load_plugin_runtime_providers(
                home=self.home, plugin_source_roots=(self.sources,)
            ) as runtime,
        ):
            result = invoke_model_inference_with_trace(
                **self.arguments, runtime_loading_result=runtime
            )
            self.assertEqual(result.trace_state, "recorded")
            self.assertIs(
                result.invocation_result.preparation.preflight.runtime_loading_result, runtime
            )
            self.assertIs(
                result.invocation_result._storage_provider,
                runtime._publication_metadata.storage_provider,
            )
            with self.assertRaisesRegex(ValueError, "invalid requirements"):
                invoke_model_inference(
                    **self.arguments,
                    runtime_loading_result=runtime,
                    downstream_requirement_declarations=invalid_requirements(),
                )
            self.assertEqual(
                invoke_model_inference(
                    **self.arguments, runtime_loading_result=runtime
                ).invocation_state,
                "succeeded",
            )
        self.assert_all_closed(handles)

    def test_cleanup_error_after_a_recorded_answer_does_not_repeat_the_call(self):
        close = selection.SelectedCoreStorage.close

        def close_then_fail(owner):
            close(owner)
            raise RuntimeError("cleanup acknowledgement lost")

        with (
            self.observe() as handles,
            patch.object(selection.SelectedCoreStorage, "close", close_then_fail),
            self.assertLogs("branespace.app.runtime.storage.selection", level="WARNING"),
        ):
            traced = invoke_model_inference_with_trace(**self.arguments)
        self.assertEqual(traced.invocation_result.invocation_state, "succeeded")
        self.assertEqual(traced.trace_state, "recorded")
        self.assertEqual(len(self.calls.read_text(encoding="utf-8").splitlines()), 1)
        self.assert_all_closed(handles)
