"""Real saved Profile, presenter, and capture custody at the debugger app boundary."""

import json
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.features.agents.agent_runs import debugger
from branespace.app.server.features.agents.agent_sessions.function_tools import (
    AppFunctionToolWebEndpoint,
)
from branespace.app.services.agents.debugging.capture import AgentModelInputCaptureStore
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.surfaces.http.features.agents.agent_debugger.contracts import (
    AgentDebuggerNotFound,
    AgentDebuggerRejected,
    AgentDebuggerStale,
    AgentDebuggerUnavailable,
)
from branespace.surfaces.http.features.agents.agent_debugger.schemas import (
    AgentDebuggerCaptureResult,
    AgentDebuggerOverview,
    AgentDebuggerRequest,
)
from tests.integration.agents.function_tool_preparation.submissions import (
    test_web_controls as hosted,
)
from tests.integration.agents.function_tools.profiles import test_saved_presets as fixture
from tests.support.substrate.home import sqlite_storage_provider


class AgentDebuggerEndpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template_dir = TemporaryDirectory()
        home = ensure_home(Path(cls.template_dir.name) / "initialized")
        initialize_selected_core(home)
        cls.template = database_path(home)

    tearDownClass = classmethod(fixture.FunctionToolSavedPresetTests.tearDownClass.__func__)
    create = fixture.FunctionToolSavedPresetTests.create

    def setUp(self):
        fixture.FunctionToolSavedPresetTests.setUp(self)
        self.profile = self.create()
        self.now = 0
        self.capture = AgentModelInputCaptureStore(_clock=lambda: self.now)
        self.addCleanup(self.capture.close)
        self.generation = str(uuid.uuid4())
        self.origin = "http://127.0.0.1:18873"
        self.authority_scope = f"app_home:{self.home.resolve()}"
        self.registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=self.generation,
            shell_origin=self.origin,
            actor_id="local.node.operator",
            authority_scope=self.authority_scope,
        )
        self.addCleanup(self.registry.close)
        presenter = self.registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=self.registry.handoff_code),
            shell_origin=self.origin,
            actor_id="local.node.operator",
            authority_scope=self.authority_scope,
            host_generation_id=self.generation,
        )
        self.endpoint = debugger.AppAgentDebuggerEndpoint(
            app_home=self.home,
            storage_provider=sqlite_storage_provider(self.home),
            capture_store=self.capture,
            presenter_registry=self.registry,
            shell_origin=self.origin,
            mounted_runtime=SimpleNamespace(
                computer_resources=SimpleNamespace(host_generation_id=self.generation)
            ),
        )
        self.selection = dict(
            preset_id=self.profile.preset_id, expected_revision=self.profile.revision
        )
        self.surface = dict(
            authority_scope=self.authority_scope,
            shell_origin=self.origin,
            presenter_session_id=presenter.presenter_session_id,
        )
        self.record = self._round()
        self.history = patch.object(debugger, "recent_profile_runs", return_value=(self._run(),))
        self.history.start()
        self.addCleanup(self.history.stop)
        self.round_query = patch.object(debugger, "profile_model_round", return_value=self.record)
        self.round_query.start()
        self.addCleanup(self.round_query.stop)

    def _round(self):
        document = self.profile.document
        item = {
            "move_id": str(uuid.uuid4()),
            "ordinal": 1,
            "sequence": 3,
            "created_at": fixture.LATER,
            "state": "completed",
            "metadata": {
                "execution_profile": document.execution_profile,
                "binding_digest": "sha256:" + "d" * 64,
                "model_provider_id": document.model_provider_id,
                "model_provider_plugin_id": document.model_provider_plugin_id,
                "model_id": document.model_id,
            },
            "selection": {
                "agent_provider_id": document.agent_provider_id,
                "agent_provider_plugin_id": document.agent_provider_plugin_id,
            },
        }
        return {
            "run_id": str(uuid.uuid4()),
            "job_id": str(uuid.uuid4()),
            "session_id": str(uuid.uuid4()),
            "turn_id": str(uuid.uuid4()),
            "profile_revision": self.profile.revision,
            "created_at": fixture.LATER,
            "rounds_limited": False,
            "round": item,
        }

    def _run(self):
        return {
            **{key: value for key, value in self.record.items() if key != "round"},
            "rounds": [self.record["round"]],
        }

    def _record_capture(self, *, record=None, text="  Exact <script>text</script>\n"):
        record = self.record if record is None else record
        item = record["round"]
        metadata = {
            "preset_id": self.profile.preset_id,
            "preset_revision": record["profile_revision"],
            **{key: record[key] for key in ("run_id", "job_id", "session_id", "turn_id")},
            "move_id": item["move_id"],
            "callback_ordinal": item["sequence"],
            **item["metadata"],
            **item["selection"],
            "request_schema_id": "model.infer.contextual_tools.v3.request",
            "model_contract_id": "model.infer.contextual_tools.v3",
            "model_contract_digest": "sha256:" + "e" * 64,
        }
        layout = SimpleNamespace(
            text_composition="ordered_text.v1",
            instruction_references=(SimpleNamespace(kind="engine", handle_ordinal=None),),
            instruction_texts=(text,),
            references=(),
            text_inputs=(),
            memory_recall_move=None,
        )
        self.capture.record(
            metadata=metadata,
            request={
                "schema_version": 3,
                "instructions": text,
                "input": [{"type": "text", "text": "Goal"}],
                "model": {"requested_model_id": metadata["model_id"]},
                "generation": {},
            },
            layout=layout,
        )

    def _enable(self):
        result = self.endpoint.set_capture(**self.selection, **self.surface, enabled=True)
        AgentDebuggerCaptureResult.model_validate(result)
        return result

    def _request(self):
        return self.endpoint.inspect_request(
            **self.selection, **self.surface, move_id=self.record["round"]["move_id"]
        )

    def _replace_profile(self):
        old = self.profile
        self.profile = self.service.replace(
            preset_id=old.preset_id,
            expected_revision=old.revision,
            document=replace(old.document, display_name="Changed Agent"),
            timestamp=fixture.LATER,
            **fixture.ORIGIN,
        ).record
        self.selection["expected_revision"] = self.profile.revision

    def test_surface_requires_presenter_and_exact_host_origin_before_read(self):
        for changes in (
            {"presenter_session_id": None},
            {"presenter_session_id": str(uuid.uuid4())},
            {"authority_scope": "app_home:/other"},
            {"shell_origin": "https://other.example"},
        ):
            with (
                self.subTest(changes=changes),
                patch.object(self.endpoint, "_profile") as read,
                self.assertRaises(AgentDebuggerUnavailable),
            ):
                self.endpoint.inspect_profile(**self.selection, **(self.surface | changes))
            read.assert_not_called()
        self.endpoint._mounted.computer_resources.host_generation_id = str(uuid.uuid4())
        with self.assertRaises(AgentDebuggerUnavailable):
            self.endpoint.inspect_profile(**self.selection, **self.surface)

    def test_get_without_origin_reads_metadata_without_enabling_capture(self):
        result = self.endpoint.inspect_profile(
            **self.selection, **(self.surface | {"shell_origin": None})
        )
        AgentDebuggerOverview.model_validate(result)
        self.assertFalse(result["capture"]["enabled"])
        self.assertEqual(result["runs"][0]["rounds"][0]["capture_state"], "not_captured")
        self.assertTrue(result["configured_graph"]["nodes"])
        self.assertEqual(json.loads(json.dumps(result)), result)
        self.assertEqual(self.capture.snapshots(self.profile.preset_id), [])

    def test_legacy_profile_read_uses_its_existing_family_service(self):
        profile = self.service.create(
            preset_id=fixture.LEGACY,
            document=fixture._document_v5(display_name="Legacy Agent", selection_digit="b"),
            timestamp=fixture.TIME,
            **fixture.ORIGIN,
        ).record
        events = self.events.list_events()
        with patch.object(debugger, "recent_profile_runs", return_value=()):
            result = self.endpoint.inspect_profile(
                preset_id=profile.preset_id, expected_revision=profile.revision, **self.surface
            )
        AgentDebuggerOverview.model_validate(result)
        self.assertEqual(result["profile"]["preset_id"], profile.preset_id)
        self.assertEqual(self.events.list_events(), events)
        with self.assertRaises(AgentDebuggerNotFound):
            self.endpoint.inspect_profile(
                preset_id="preset_" + "f" * 32, expected_revision=profile.revision, **self.surface
            )

    def test_exact_request_text_and_historical_revision_are_preserved(self):
        self._enable()
        self._record_capture()
        old_revision = self.profile.revision
        self._replace_profile()
        result = self._request()
        AgentDebuggerRequest.model_validate(result)
        self.assertEqual(result["profile_revision"], old_revision)
        self.assertEqual(result["capture_state"], "captured")
        node = next(node for node in result["graph"]["nodes"] if node["id"] == "instructions-0")
        self.assertEqual(node["content"], "  Exact <script>text</script>\n")
        with self.assertRaises(AgentDebuggerStale):
            self.endpoint.inspect_request(
                **(self.selection | {"expected_revision": old_revision}),
                **self.surface,
                move_id=self.record["round"]["move_id"],
            )

    def test_canonical_history_is_required_before_capture_read(self):
        self._enable()
        self._record_capture()
        with (
            patch.object(debugger, "profile_model_round", return_value=None),
            patch.object(self.capture, "snapshot") as snapshot,
            self.assertRaises(AgentDebuggerNotFound),
        ):
            self._request()
        snapshot.assert_not_called()

    def test_cross_profile_and_other_snapshot_identity_mismatches_never_disclose(self):
        self._enable()
        self._record_capture()
        snapshot = self.capture.snapshot(self.record["round"]["move_id"])
        fields = (
            "preset_id",
            "preset_revision",
            "run_id",
            "job_id",
            "move_id",
            "session_id",
            "turn_id",
            "execution_profile",
            "binding_digest",
            "model_provider_id",
            "model_provider_plugin_id",
            "model_id",
            "agent_provider_id",
            "agent_provider_plugin_id",
            "callback_ordinal",
            "stage",
        )
        for field in fields:
            with (
                self.subTest(field=field),
                patch.object(
                    self.capture, "snapshot", return_value=snapshot | {field: "different"}
                ),
                patch.object(debugger, "request_graph") as graph,
                self.assertRaises(AgentDebuggerUnavailable),
            ):
                self._request()
            graph.assert_not_called()
        with (
            patch.object(self.capture, "snapshots", return_value=[snapshot | {"job_id": "other"}]),
            self.assertRaises(AgentDebuggerUnavailable),
        ):
            self.endpoint.inspect_profile(**self.selection, **self.surface)

    def test_clear_preserves_leases_and_disable_removes_only_exact_revision(self):
        self._enable()
        self._record_capture()
        old_revision = self.profile.revision
        old_move = self.record["round"]["move_id"]
        self._replace_profile()
        self._enable()
        second = self._round()
        self._record_capture(record=second)
        self.endpoint.set_capture(**self.selection, **self.surface, enabled=False)
        self.assertIsNone(self.capture.snapshot(second["round"]["move_id"]))
        self.assertIsNotNone(self.capture.snapshot(old_move))
        self.assertTrue(self.capture.describe(self.profile.preset_id, old_revision)["enabled"])
        self._enable()
        result = self.endpoint.clear_capture(**self.selection, **self.surface)
        self.assertTrue(result["capture"]["enabled"])
        self.assertEqual(self.capture.snapshots(self.profile.preset_id), [])
        self._record_capture(record=second)
        self.assertIsNotNone(self.capture.snapshot(second["round"]["move_id"]))

    def test_profile_and_presenter_currentness_are_rechecked_before_content_return(self):
        self._enable()
        self._record_capture()
        graph = debugger.request_graph

        def changed(*args):
            result = graph(*args)
            self._replace_profile()
            return result

        with (
            patch.object(debugger, "request_graph", side_effect=changed),
            self.assertRaises(AgentDebuggerStale),
        ):
            self._request()

        def revoked(*args):
            result = graph(*args)
            self.registry.close()
            return result

        with (
            patch.object(debugger, "request_graph", side_effect=revoked),
            self.assertRaises(AgentDebuggerUnavailable),
        ):
            self._request()

    def test_failed_enable_currentness_recheck_removes_the_new_lease(self):
        revision = self.profile.revision
        enable = self.capture.enable

        def changed(*args):
            result = enable(*args)
            self._replace_profile()
            return result

        with (
            patch.object(self.capture, "enable", side_effect=changed),
            self.assertRaises(AgentDebuggerStale),
        ):
            self._enable()
        self.assertFalse(self.capture.describe(self.profile.preset_id, revision)["enabled"])

    def test_capture_omission_expiry_and_response_serialization_fail_closed(self):
        self._enable()
        self._record_capture(text="x" * (2 * 1024 * 1024))
        omitted = self._request()
        self.assertEqual(omitted["capture_state"], "omitted")
        self.assertEqual(omitted["reason"], "snapshot_byte_limit")
        self.assertFalse(
            any(node["content_state"] == "captured" for node in omitted["graph"]["nodes"])
        )
        self.now = 901
        self.assertEqual(self._request()["capture_state"], "not_captured")
        for content in ("x" * (4 * 1024 * 1024), object(), float("nan")):
            with (
                self.subTest(content_type=type(content).__name__),
                patch.object(
                    debugger, "request_graph", return_value={"nodes": [content], "edges": []}
                ),
                self.assertRaises(AgentDebuggerUnavailable),
            ):
                self._request()
        with self.assertRaises(AgentDebuggerRejected):
            self.endpoint.set_capture(**self.selection, **self.surface, enabled=1)


class AgentDebuggerHostedBridgeTests(unittest.TestCase):
    def test_actual_hosted_capture_joins_canonical_history_and_http_dtos(self):
        harness = hosted.FunctionToolWebHttpWorkerTests()
        self.addCleanup(harness.doCleanups)
        capture = AgentModelInputCaptureStore()
        self.addCleanup(capture.close)
        original = AppFunctionToolWebEndpoint.__init__

        def configure(endpoint, **options):
            original(endpoint, **(options | {"model_input_capture": capture}))

        with patch.object(AppFunctionToolWebEndpoint, "__init__", configure):
            harness.setUp()
        profile = harness.f.roles.profile
        record = profile.record
        endpoint = debugger.AppAgentDebuggerEndpoint(
            app_home=harness.h.home,
            storage_provider=sqlite_storage_provider(harness.h.home),
            capture_store=capture,
            presenter_registry=harness.f.registry,
            shell_origin=harness.surface["shell_origin"],
            mounted_runtime=profile.mounted_runtime,
        )
        selection = dict(preset_id=record.preset_id, expected_revision=record.revision)
        enabled = endpoint.set_capture(**selection, **harness.surface, enabled=True)
        AgentDebuggerCaptureResult.model_validate(enabled)
        # This runs the real HTTP admission, approved tool, worker, model callbacks,
        # canonical turn/Move settlement and passive observer. Only its provider
        # and remote-tool fixtures are synthetic; no history or capture is patched.
        harness.exercise_hosted_tool_worker(retire=False)
        self.assertEqual(len(harness.h.requests()), 2)
        overview = endpoint.inspect_profile(**selection, **harness.surface)
        AgentDebuggerOverview.model_validate(overview)
        (run,) = overview["runs"]
        turn = harness.f.f.sessions.get_session(session_id=harness.f.f.session_id).turns[-1]
        self.assertEqual(run["run_id"], turn.run_id)
        self.assertEqual(run["job_id"], turn.job_id)
        self.assertEqual(run["turn_id"], turn.turn_id)
        self.assertEqual(run["session_id"], harness.f.f.session_id)
        self.assertEqual(run["profile_revision"], record.revision)
        self.assertEqual([item["capture_state"] for item in run["rounds"]], ["captured"] * 2)
        for item in run["rounds"]:
            request = endpoint.inspect_request(
                **selection, **harness.surface, move_id=item["move_id"]
            )
            AgentDebuggerRequest.model_validate(request)
            self.assertEqual(request["capture_state"], "captured")
            self.assertEqual(request["ordinal"], item["ordinal"])
            captured = capture.snapshot(item["move_id"])
            node = next(node for node in request["graph"]["nodes"] if node["id"] == "request")
            self.assertEqual(json.loads(node["content"]), captured["request"])
            self.assertEqual(request["prepared_at"], captured["captured_at"])
        cleared = endpoint.clear_capture(**selection, **harness.surface)
        self.assertTrue(cleared["capture"]["enabled"])
        request = endpoint.inspect_request(
            **selection, **harness.surface, move_id=run["rounds"][0]["move_id"]
        )
        AgentDebuggerRequest.model_validate(request)
        self.assertEqual(request["capture_state"], "not_captured")
        self.assertEqual(request["run_id"], run["run_id"])


if __name__ == "__main__":
    unittest.main()
