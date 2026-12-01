"""Native Linux composed lifecycle, using actual staged plugins and a local model.

The explicit /candidate/plugins catalog must contain declared source files for
Ollama, Agentic Engine, Memory, Local Vector, and the Linux Computer provider.
Use tools/development/linux_native_rehearsal.py with an existing image containing
their exact runtime dependencies. This is synthetic R&D, not model-quality or
release evidence; no external model, host credentials, or persistent home is used.
"""

from __future__ import annotations

import base64
import json
import sys
import tempfile
import threading
import time
import traceback
import unittest
from collections import Counter
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import (
    conversation_storage_scope,
    initialize_selected_core,
)
from branespace.app.server.application.main import create_server_app
from branespace.app.services.agents.runs.sequential.preparation.initial import cli_approval
from branespace.app.services.agents.runs.sequential.preparation.initial.cli_approval import (
    approve_sequential_run_challenge_from_local_controlling_terminal,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellPresenterBootstrap,
)
from branespace.app.services.models.inference.authority_commands import (
    grant_model_inference_authority,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
    database_path,
)

_CORE_ROOT = Path(__file__).resolve().parents[5]
_MODEL_ID = "granite3.2:latest"
_AUTH = {"Authorization": "Bearer synthetic-linux-authority"}
_ORIGIN = "http://127.0.0.1:5173"
_COMPUTER = "ai.branespace.provider.computer.local_linux"


class _LocalModel(BaseHTTPRequestHandler):
    calls: Counter[str] = Counter()
    marker = "The disposable Linux rehearsal stores marker cobalt-orbit."

    def log_message(self, *_args):
        pass

    def do_GET(self):
        if self.path == "/api/tags":
            self._reply({"models": [{"name": _MODEL_ID, "model": _MODEL_ID, "digest": "d" * 64}]})
        elif self.path == "/api/ps":
            self._reply({"models": []})
        else:
            self.send_error(404)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        self.calls[self.path] += 1
        if body.get("model") != _MODEL_ID:
            self.send_error(400)
        elif self.path == "/api/show":
            self._reply(
                {
                    "capabilities": ["completion", "embedding", "tools"],
                    "model_info": {
                        "general.architecture": "granite",
                        "granite.embedding_length": 768,
                        # The conversation profile retains its protected instructions.
                        "granite.context_length": 32_768,
                    },
                }
            )
        elif self.path == "/api/embed":
            values = body.get("input", [])
            self._reply(
                {
                    "model": _MODEL_ID,
                    "embeddings": [
                        [1.0] + [0.0] * 767
                        for _ in range(1 if isinstance(values, str) else len(values))
                    ],
                }
            )
        elif self.path in {"/api/generate", "/api/chat"}:
            response = json.dumps(
                {
                    "schema_id": "agentic_engine.action.v1",
                    "schema_version": 1,
                    "action": "final",
                    "output": [{"type": "text", "text": "Synthetic Linux Agent completed."}],
                }
            )
            if "format" in body or "system" in body:
                self.calls["retention"] += 1
                retain = self.calls["retention"] == 1
                response = json.dumps(
                    {
                        "decision": "retain" if retain else "decline",
                        "propositions": [
                            "The disposable Linux rehearsal stores marker cobalt-orbit."
                        ]
                        if retain
                        else [],
                    }
                )
            else:
                self.calls["agent_completions"] += 1
                if base64.b64encode(b"synthetic-linux-output").decode() in json.dumps(body):
                    self.calls["computer_output_received"] += 1
                if self.marker in json.dumps(body):
                    self.calls["recalled_memory"] += 1
                if self.calls["agent_completions"] == 1:
                    response = json.dumps(
                        {
                            "schema_id": "agentic_engine.action.v1",
                            "schema_version": 1,
                            "action": "computer.execute",
                            "request": {
                                "schema_version": 1,
                                "executable": "/usr/bin/printf",
                                "arguments": ["%s", "synthetic-linux-output"],
                                "cwd": "/tmp",
                            },
                        }
                    )
            self._reply(
                {
                    "model": _MODEL_ID,
                    "response": response,
                    "done": True,
                    "done_reason": "stop",
                    **(
                        {}
                        if "format" in body or "system" in body
                        else {"message": {"role": "assistant", "content": response}}
                    ),
                    "prompt_eval_count": 8,
                    "eval_count": 8,
                },
                stream=body.get("stream") is True,
            )
        else:
            self.send_error(404)

    def _reply(self, value, *, stream=False):
        data = (json.dumps(value) + ("\n" if stream else "")).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson" if stream else "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@unittest.skipUnless(sys.platform == "linux", "requires native Linux and explicit plugin catalog")
class NativeLinuxAgentLifecycleTests(unittest.TestCase):
    def test_onboard_approve_run_and_restart(self):
        catalog = Path("/candidate/plugins")
        required = (
            "provider.ollama",
            "agentic_engine",
            "memory",
            "relevance.local_vector",
            "provider.computer.local_linux",
        )
        if any(not (catalog / name / "plugin.json").is_file() for name in required):
            self.skipTest("explicit composed Linux plugin catalog is required")
        _LocalModel.calls = Counter()
        model = ThreadingHTTPServer(("127.0.0.1", 0), _LocalModel)
        thread = threading.Thread(target=model.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(model.server_close)
        self.addCleanup(model.shutdown)
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / "home"
            initialize_selected_core(home)
            roots = (_CORE_ROOT / "plugins", catalog)
            app = _app(home, roots)
            with TestClient(app) as client:
                response = client.get("/api/v1/onboarding", headers=_AUTH)
                self.assertEqual(response.status_code, 200, response.text)
                response = client.post(
                    "/api/v1/onboarding/prepare-provider",
                    headers=_AUTH,
                    json={
                        "provider_key": "ollama",
                        "settings": {"base_url": f"http://127.0.0.1:{model.server_port}"},
                        "secret_values": {},
                    },
                )
                self.assertEqual(response.status_code, 200, response.text)
                response = client.post(
                    "/api/v1/onboarding/apply",
                    headers=_AUTH,
                    json={
                        "inference": {
                            "provider_key": "ollama",
                            "model_id": _MODEL_ID,
                            "settings": {},
                            "secret_values": {},
                        },
                        "embedding": {
                            "provider_key": "ollama",
                            "model_id": _MODEL_ID,
                            "settings": {},
                            "secret_values": {},
                        },
                    },
                )
                self.assertEqual(response.status_code, 200, response.text)
                self.assertIn(f"runtime:{_COMPUTER}:loaded", response.json()["completed_steps"])
                response = client.get(
                    "/api/v1/agent-run-sequential-composition-presets?limit=100", headers=_AUTH
                )
                self.assertEqual(response.status_code, 200, response.text)
                document = response.json()
                self.assertIsNotNone(document["default"], document)
                preset = next(
                    item
                    for item in document["presets"]
                    if item["preset_id"] == document["default"]["preset_id"]
                )
                self.assertEqual(preset["availability"], "available", preset)

                with conversation_storage_scope(home) as storage_provider:
                    grant = grant_model_inference_authority(
                        storage_provider=storage_provider,
                        home=home,
                        caller_plugin_id="ai.branespace.core.agentic_engine",
                        provider_id=preset["model_provider_id"],
                        model_id=preset["model_id"],
                        command_origin="local.cli",
                        plugin_source_roots=roots,
                        actor_id="native-test-operator",
                    )
                self.assertEqual(grant.status, "active")
                agent_provider = (
                    "ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host"
                )
                options = client.get(
                    "/api/v1/agent-runs/sequential/composition-options",
                    headers=_AUTH,
                    params={"agent_provider_id": agent_provider},
                )
                self.assertEqual(options.status_code, 200, options.text)
                resources = options.json()["computer_options"]
                self.assertEqual(len(resources), 1, resources)
                reference = resources[0]["resource_reference"]
                prepared = client.post(
                    "/api/v1/agent-runs/sequential/challenges",
                    headers=_AUTH,
                    json={
                        "schema_id": "agent.run.prepare_request.sequential_trusted_host.v1",
                        "schema_version": 1,
                        "agent_provider_id": agent_provider,
                        "model_provider_id": preset["model_provider_id"],
                        "model_id": preset["model_id"],
                        "presenter_session_id": None,
                        "memory_mode": "disabled",
                        "memory_recall_provider_id": None,
                        "memory_observe_provider_id": None,
                        "memory_scope_id": None,
                        "resource_reference": reference,
                        "computer_cwd": "/tmp",
                        "computer_predicates": [
                            {
                                "schema_id": "computer.execute.predicate.run_delegated.v1",
                                "schema_version": 1,
                                "predicate_ordinal": 1,
                                "approval_requirement": "run_delegated",
                                "predicate_kind": "exact_executable",
                                "executable": "/usr/bin/printf",
                            }
                        ],
                        "computer_allowance": 1,
                        "delegation_lifetime_seconds": 120,
                        "request": {
                            "schema_version": 1,
                            "goal": [
                                {
                                    "type": "text",
                                    "text": "Run the synthetic Linux printf rehearsal.",
                                }
                            ],
                            "metadata": {},
                        },
                    },
                )
                self.assertEqual(prepared.status_code, 201, prepared.text)
                self.assertEqual(_LocalModel.calls["agent_completions"], 0)
                packet = prepared.json()["challenge_packet"]
                terminal = _ApprovalTerminal(packet)
                with patch.object(
                    cli_approval,
                    "open_local_computer_execution_controlling_terminal",
                    return_value=terminal,
                ):
                    approved = approve_sequential_run_challenge_from_local_controlling_terminal(
                        home=home
                    )
                self.assertEqual(approved.state.value, "approved")
                self.assertEqual(terminal.presented, 1)
                result = client.post(
                    "/api/v1/agent-runs/sequential",
                    headers=_AUTH | {"Idempotency-Key": str(uuid4())},
                    json=packet,
                )
                self.assertEqual(result.status_code, 200, result.text)
                self.assertEqual(result.json()["state"], "succeeded", result.text)
                self.assertEqual(_LocalModel.calls["agent_completions"], 3)
                self.assertGreater(_LocalModel.calls["computer_output_received"], 0)
                with closing(connect_readonly_database(database_path(home))) as connection:
                    operations = connection.execute(
                        "SELECT state, provider_outcome, allowance_ordinal, terminal_event_id "
                        "FROM agent_run_sequential_computer_operations"
                    ).fetchall()
                self.assertEqual(len(operations), 1)
                self.assertEqual(tuple(operations[0][:3]), ("terminal_recorded", "completed", 1))
                self.assertIsNotNone(operations[0][3])
                self.assertEqual(preset["memory_mode"], "bound", preset)
                companion = self._default_profile(client, "agent-run-composition-presets")
                selection = self._model_authority_selection(preset, companion)
                inspected = client.get(
                    "/api/v1/agent-runs/model-authority", headers=_AUTH, params=selection
                )
                self.assertEqual(inspected.status_code, 200, inspected.text)
                self.assertFalse(inspected.json()["conjunction_active"], inspected.text)
                compaction = next(
                    item
                    for item in inspected.json()["required_grants"]
                    if item["kind"] == "context_compaction"
                )
                granted = client.put(
                    "/api/v1/agent-runs/model-authority",
                    headers=_AUTH,
                    json=selection
                    | {"expected_compaction_scope_digest": compaction["authority_scope_digest"]},
                )
                self.assertEqual(granted.status_code, 200, granted.text)
                self.assertTrue(granted.json()["conjunction_active"], granted.text)
                self.assertEqual(
                    {item["kind"] for item in granted.json()["required_grants"]},
                    {
                        "leaf_model",
                        "conversation_history",
                        "memory_retention",
                        "memory_embedding",
                        "context_compaction",
                        "compaction_summary",
                    },
                )
                presenter_headers = _presenter_headers(app)
                created = client.post(
                    "/api/v1/agent-sessions",
                    headers=_AUTH | {"Idempotency-Key": str(uuid4())},
                    json={},
                )
                self.assertEqual(created.status_code, 201, created.text)
                session_id = created.json()["session"]["session_id"]
                before_memory = _LocalModel.calls.copy()
                turn = self._submit_turn(client, presenter_headers, session_id, preset, companion)
                self.assertEqual(turn["state"], "completed", turn)
                self.assertEqual(_LocalModel.calls["retention"], before_memory["retention"] + 1)
                self.assertGreater(_LocalModel.calls["/api/embed"], before_memory["/api/embed"])
                calls_before_restart = _LocalModel.calls.copy()
            restarted = _app(home, roots)
            with TestClient(restarted) as client:
                self.assertEqual(
                    _LocalModel.calls["agent_completions"],
                    calls_before_restart["agent_completions"],
                )
                self.assertEqual(
                    _LocalModel.calls["/api/embed"], calls_before_restart["/api/embed"]
                )
                restored = self._default_profile(client, "agent-run-sequential-composition-presets")
                self.assertEqual(
                    (restored["preset_id"], restored["revision"]),
                    (preset["preset_id"], preset["revision"]),
                )
                response = client.get(
                    f"/api/v1/agent-sessions/{session_id}/turns/{turn['turn_id']}", headers=_AUTH
                )
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["state"], "completed", response.text)
                inspected = client.get(
                    "/api/v1/agent-runs/model-authority", headers=_AUTH, params=selection
                )
                self.assertEqual(inspected.status_code, 200, inspected.text)
                self.assertTrue(inspected.json()["conjunction_active"], inspected.text)
                next_turn = self._submit_turn(
                    client, _presenter_headers(restarted), session_id, restored, companion
                )
                self.assertEqual(next_turn["state"], "completed", next_turn)
                self.assertGreater(
                    _LocalModel.calls["recalled_memory"], calls_before_restart["recalled_memory"]
                )
                self.assertEqual(
                    _LocalModel.calls["/api/embed"], calls_before_restart["/api/embed"] + 1
                )
                self.assertEqual(_LocalModel.calls["retention"], 2)
                print(
                    "Synthetic Linux lifecycle calls: "
                    + json.dumps(dict(_LocalModel.calls), sort_keys=True),
                    flush=True,
                )

    def _default_profile(self, client, route):
        response = client.get(f"/api/v1/{route}?limit=100", headers=_AUTH)
        self.assertEqual(response.status_code, 200, response.text)
        value = response.json()
        return next(
            item for item in value["presets"] if item["preset_id"] == value["default"]["preset_id"]
        )

    def _model_authority_selection(self, preset, companion):
        return {
            "preset_id": preset["preset_id"],
            "expected_preset_revision": preset["revision"],
            "agent_provider_id": preset["agent_provider_id"],
            "expected_agent_provider_plugin_id": preset["agent_provider_plugin_id"],
            "model_provider_id": preset["model_provider_id"],
            "expected_model_provider_plugin_id": preset["model_provider_plugin_id"],
            "model_id": preset["model_id"],
            "execution_profile": "agent.run.sequential.conversation_tools_trusted_host.v4",
            "conversation_authority_agent_provider_id": companion["agent_provider_id"],
            "expected_conversation_authority_agent_provider_plugin_id": companion[
                "agent_provider_plugin_id"
            ],
        } | {
            field: preset[field]
            for field in (
                "memory_mode",
                "memory_plugin_id",
                "memory_recall_provider_id",
                "memory_observe_provider_id",
                "memory_scope_id",
            )
        }

    def _submit_turn(self, client, presenter_headers, session_id, preset, companion):
        accepted = client.post(
            f"/api/v1/agent-sessions/{session_id}/turns",
            headers=presenter_headers | {"Idempotency-Key": str(uuid4())},
            json={
                "preset_id": companion["preset_id"],
                "preset_revision": companion["revision"],
                "sequential_preset_id": preset["preset_id"],
                "sequential_preset_revision": preset["revision"],
                "model_id": None,
                "goal": [
                    {"type": "text", "text": "Complete the disposable Linux Memory rehearsal."}
                ],
                "run_defaults": {
                    "computer_allowance": 1,
                    "delegation_lifetime_seconds": 120,
                    "response_operators": None,
                },
            },
        )
        self.assertEqual(accepted.status_code, 202, accepted.text)
        turn = accepted.json()["turn"]
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            response = client.get(
                f"/api/v1/agent-sessions/{session_id}/turns/{turn['turn_id']}", headers=_AUTH
            )
            self.assertEqual(response.status_code, 200, response.text)
            turn = response.json()
            if turn["state"] in {"completed", "failed", "cancelled", "outcome_unknown"}:
                return turn
            time.sleep(0.02)
        stacks = {
            thread.name: [
                (Path(frame.filename).name, frame.name, frame.lineno)
                for frame in traceback.extract_stack(sys._current_frames()[thread.ident])
            ]
            for thread in threading.enumerate()
            if thread.ident in sys._current_frames()
        }
        self.fail(
            f"Native Agent did not settle: {turn}; calls={dict(_LocalModel.calls)}; stacks={stacks}"
        )


def _app(home, roots):
    with patch(
        "branespace.app.server.application.main._generate_http_command_authority_secret",
        return_value="synthetic-linux-authority",
    ):
        return create_server_app(
            app_home=home,
            plugin_source_roots=roots,
            local_shell_authority_handoff_shell_url=_ORIGIN,
        )


def _presenter_headers(app):
    services = app.state.services
    registry = services.web_shell_presenter_bootstrap_command._registry
    presenter = registry.redeem(
        bootstrap=WebShellPresenterBootstrap(handoff_code=registry.handoff_code),
        shell_origin=_ORIGIN,
        actor_id="local.node.operator",
        authority_scope=services.local_http_command_authority_verifier.authority_scope,
        host_generation_id=app.state.plugin_runtime.computer_resources.host_generation_id,
    )
    return _AUTH | {
        "Origin": _ORIGIN,
        "Branespace-Presenter-Session-Id": presenter.presenter_session_id,
    }


class _ApprovalTerminal:
    def __init__(self, packet):
        self.packet = packet
        self.presented = 0

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def read_hidden_sequential_run_challenge_packet(self):
        return json.dumps(self.packet, sort_keys=True, separators=(",", ":")).encode()

    def present_and_confirm(self, *, display_bytes, expected_phrase):
        if not expected_phrase.startswith(b"run ") or b"/usr/bin/printf" not in display_bytes:
            raise AssertionError("exact executable delegation was not displayed")
        self.presented += 1
        return True
