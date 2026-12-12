"""End-to-end first-run onboarding through first settled conversational turns."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import time
import unittest
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.computer import platforms, windows_host
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.application.main import create_server_app
from branespace.app.services.agents.chat_onboarding.profile import WINDOWS_COMPUTER
from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
)
from branespace.app.services.onboarding.queries import inspect_onboarding
from branespace.bootstrap.adapters.secrets import registry as secret_registry
from branespace.bootstrap.adapters.secrets import windows_vault as windows_secret_vault
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
)
from tests.integration.onboarding.test_first_run_runtime_expansion import (
    AUTHORIZATION,
    EXTERNAL_PLUGIN_SOURCE_ROOT,
    MODEL_DIGEST,
    MODEL_ID,
    OPENAI_INFERENCE_PROVIDER_ID,
    provider,
    stage_first_run_bundle_catalogs,
    stage_manifest_plugin,
)
from tests.support.plugins.staged_provider_transports import (
    ANTHROPIC_MODEL_ID,
    ANTHROPIC_SECRET,
    OPENAI_EMBEDDING_MODEL_ID,
    OPENAI_MODEL_ID,
    OPENAI_SECRET,
    forbid_and_record_ollama_attempts,
    forbid_and_record_openai_transport_attempts,
    install_staged_cloud_transports,
    install_staged_ollama_tripwire,
    ollama_turn_fixture,
    stage_authentic_windows_computer_provider,
    stub_openai_account_catalog,
)
from tests.support.secrets.recording_vault import RecordingReadWriteVault
from tests.support.substrate.sqlserver import restore_fixture_runtime_artifact_acls

ANTHROPIC_PROVIDER_ID = "ai.branespace.provider.anthropic.default"
TERMINAL_TURN_STATES = frozenset({"completed", "failed", "cancelled", "outcome_unknown"})


@contextmanager
def _shared_recording_os_vault(vault: RecordingReadWriteVault):
    with (
        patch.object(secret_registry, "MacOSKeychainSecretVault", return_value=vault),
        patch.object(secret_registry, "LinuxSecretServiceVault", return_value=vault),
        patch.object(windows_secret_vault, "WindowsSecretVault", return_value=vault),
    ):
        yield vault


def _grant_basic_preset_authority(client: TestClient, preset: dict[str, object]) -> None:
    params = {
        "agent_provider_id": str(preset["agent_provider_id"]),
        "expected_agent_provider_plugin_id": str(preset["agent_provider_plugin_id"]),
        "model_provider_id": str(preset["model_provider_id"]),
        "expected_model_provider_plugin_id": str(preset["model_provider_plugin_id"]),
        "model_id": str(preset["model_id"]),
        "preset_id": str(preset["preset_id"]),
        "expected_preset_revision": str(preset["revision"]),
        "execution_profile": AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
    }
    inspected = client.get(
        "/api/v1/agent-runs/model-authority",
        headers=AUTHORIZATION,
        params=params,
    )
    if inspected.status_code != 200:
        raise AssertionError(inspected.text)
    body: dict[str, object] = dict(params)
    grants = {item["kind"]: item for item in inspected.json()["required_grants"]}
    if "context_compaction" in grants:
        body["expected_compaction_scope_digest"] = grants["context_compaction"][
            "authority_scope_digest"
        ]
    granted = client.put(
        "/api/v1/agent-runs/model-authority",
        headers=AUTHORIZATION,
        json=body,
    )
    if granted.status_code != 200 or not granted.json().get("conjunction_active"):
        raise AssertionError(granted.text)


def _preset_by_id(client: TestClient, preset_id: str) -> dict[str, object]:
    listing = client.get("/api/v1/agent-run-composition-presets?limit=100", headers=AUTHORIZATION)
    if listing.status_code != 200:
        raise AssertionError(listing.text)
    matches = [item for item in listing.json()["presets"] if item["preset_id"] == preset_id]
    if len(matches) != 1:
        raise AssertionError(f"expected one preset {preset_id}, got {listing.text}")
    return matches[0]


def _wait_for_turn(
    client: TestClient,
    *,
    session_id: str,
    turn_id: str,
    timeout_seconds: float = 15.0,
) -> dict[str, object]:
    deadline = time.monotonic() + timeout_seconds
    last: dict[str, object] = {}
    while time.monotonic() < deadline:
        response = client.get(
            f"/api/v1/agent-sessions/{session_id}/turns/{turn_id}",
            headers=AUTHORIZATION,
        )
        if response.status_code != 200:
            raise AssertionError(response.text)
        last = response.json()
        if last.get("state") in TERMINAL_TURN_STATES:
            return last
        time.sleep(0.05)
    raise AssertionError(f"turn {turn_id} did not settle within {timeout_seconds}s: {last}")


def _turn_events(
    home: Path,
) -> tuple[dict[str, dict[str, object]], dict[str, dict[str, object]]]:
    uri = database_path(home).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        rows = connection.execute(
            "SELECT id, event_type, payload_json FROM events WHERE event_type IN (?, ?) ORDER BY sequence",
            (
                MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
            ),
        ).fetchall()
    model_events: dict[str, dict[str, object]] = {}
    turn_events: dict[str, dict[str, object]] = {}
    for event_id, event_type, payload_json in rows:
        payload = json.loads(payload_json)
        if event_type == MODEL_INVOCATION_COMPLETED_EVENT_TYPE:
            model_events[event_id] = payload
        else:
            turn_events[str(payload["turn_id"])] = payload
    return turn_events, model_events


def _model_input_relations_by_terminal(home: Path) -> dict[str, list[str]]:
    uri = database_path(home).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        rows = connection.execute(
            """
            SELECT p_evt.target_id, p_msg.target_id
            FROM relations AS r
            JOIN relation_participants AS p_msg
              ON p_msg.relation_id = r.id
             AND p_msg.position = 1
             AND p_msg.role = 'message'
             AND p_msg.target_type = 'brane'
            JOIN relation_participants AS p_evt
              ON p_evt.relation_id = r.id
             AND p_evt.position = 2
             AND p_evt.role = 'model_invocation_event'
             AND p_evt.target_type = 'event'
            WHERE r.relation_type = ?
            ORDER BY r.rowid
            """,
            (CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,),
        ).fetchall()
    grouped: dict[str, list[str]] = {}
    for terminal_id, message_id in rows:
        grouped.setdefault(str(terminal_id), []).append(str(message_id))
    return grouped


class EndToEndFirstTurnOnboardingJourneysTests(unittest.TestCase):
    def test_cloud_only_anthropic_openai_reselection_completes_first_conversation_turn(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory, ExitStack() as cleanup:
            root = Path(directory)
            home = ensure_home(root / ".branespace")
            cleanup.callback(restore_fixture_runtime_artifact_acls, home)
            initialize_selected_core(home)
            starter_roots = stage_first_run_bundle_catalogs(root / "starter")
            cloud_root = root / "cloud"
            for plugin_dir in ("provider.anthropic", "provider.openai"):
                stage_manifest_plugin(
                    EXTERNAL_PLUGIN_SOURCE_ROOT / plugin_dir,
                    cloud_root / plugin_dir,
                )
            anthropic_wire_path = root / "anthropic-wire.jsonl"
            ollama_wire_path = root / "ollama-wire.jsonl"
            install_staged_ollama_tripwire(starter_roots, ollama_wire_path=ollama_wire_path)
            install_staged_cloud_transports(
                cloud_root,
                anthropic_wire_path=anthropic_wire_path,
            )
            source_roots = (*starter_roots, cloud_root)
            vault = RecordingReadWriteVault()

            with (
                _shared_recording_os_vault(vault),
                forbid_and_record_ollama_attempts() as ollama_attempts,
                forbid_and_record_openai_transport_attempts() as openai_attempts,
                stub_openai_account_catalog(
                    expected_provider_id=OPENAI_INFERENCE_PROVIDER_ID,
                ) as openai_catalog_queries,
                patch.dict(
                    inspect_onboarding.__kwdefaults__,
                    {"executable_lookup": lambda _name: None},
                ),
                patch(
                    "branespace.app.server.application.main._generate_http_command_authority_secret",
                    return_value="local-secret",
                ),
            ):
                app = create_server_app(app_home=home, plugin_source_roots=source_roots)
                with TestClient(app) as client:
                    initial = client.get("/api/v1/onboarding", headers=AUTHORIZATION).json()
                    self.assertFalse(initial["ollama_cli_available"])

                    # Wizard transition A -> B -> A: prepare Anthropic, prepare OpenAI,
                    # then apply Anthropic inference + OpenAI embeddings.
                    prep_a = client.post(
                        "/api/v1/onboarding/prepare-provider",
                        headers=AUTHORIZATION,
                        json={
                            "provider_key": "anthropic",
                            "settings": {},
                            "secret_values": {"api_key": ANTHROPIC_SECRET},
                        },
                    )
                    self.assertEqual(prep_a.status_code, 200, prep_a.text)
                    self.assertFalse(prep_a.json()["restart_required"])
                    cat_a = client.post(
                        f"/api/v1/model-provider-account-catalog/{ANTHROPIC_PROVIDER_ID}/query",
                        headers=AUTHORIZATION,
                        json={"max_models": 10},
                    )
                    self.assertEqual(cat_a.status_code, 200, cat_a.text)
                    self.assertEqual(cat_a.json()["models"][0]["model_id"], ANTHROPIC_MODEL_ID)

                    prep_b = client.post(
                        "/api/v1/onboarding/prepare-provider",
                        headers=AUTHORIZATION,
                        json={
                            "provider_key": "openai",
                            "settings": {},
                            "secret_values": {"api_key": OPENAI_SECRET},
                        },
                    )
                    self.assertEqual(prep_b.status_code, 200, prep_b.text)
                    self.assertFalse(prep_b.json()["restart_required"])
                    cat_b = client.post(
                        f"/api/v1/model-provider-account-catalog/{OPENAI_INFERENCE_PROVIDER_ID}/query",
                        headers=AUTHORIZATION,
                        json={"max_models": 10},
                    )
                    self.assertEqual(cat_b.status_code, 200, cat_b.text)
                    self.assertEqual(cat_b.json()["models"][0]["model_id"], OPENAI_MODEL_ID)

                    applied = client.post(
                        "/api/v1/onboarding/apply",
                        headers=AUTHORIZATION,
                        json={
                            "inference": {
                                "provider_key": "anthropic",
                                "model_id": ANTHROPIC_MODEL_ID,
                                "settings": {},
                                "secret_values": {},
                            },
                            "embedding": {
                                "provider_key": "openai",
                                "model_id": OPENAI_EMBEDDING_MODEL_ID,
                                "settings": {},
                                "secret_values": {},
                            },
                        },
                    )
                    self.assertEqual(applied.status_code, 200, applied.text)
                    self.assertFalse(applied.json()["restart_required"])
                    ready = client.get("/api/v1/onboarding", headers=AUTHORIZATION).json()
                    self.assertEqual(ready["readiness_state"], "ready", ready["readiness_blockers"])
                    self.assertEqual(ready["default_inference"]["provider_key"], "anthropic")
                    self.assertEqual(ready["default_inference"]["model_id"], ANTHROPIC_MODEL_ID)
                    self.assertEqual(ready["default_embedding"]["provider_key"], "openai")
                    self.assertEqual(
                        ready["default_embedding"]["model_id"], OPENAI_EMBEDDING_MODEL_ID
                    )
                    self.assertFalse(provider(ready, "ollama")["runtime_loaded"])
                    self.assertNotIn(ANTHROPIC_SECRET, json.dumps(ready))
                    self.assertNotIn(OPENAI_SECRET, json.dumps(ready))

                    preset = _preset_by_id(client, applied.json()["inference_preset_id"])
                    _grant_basic_preset_authority(client, preset)

                    created = client.post(
                        "/api/v1/agent-sessions",
                        headers={**AUTHORIZATION, "Idempotency-Key": str(uuid4())},
                        json={},
                    )
                    self.assertEqual(created.status_code, 201, created.text)
                    session_id = created.json()["session"]["session_id"]

                    submitted = client.post(
                        f"/api/v1/agent-sessions/{session_id}/turns",
                        headers={**AUTHORIZATION, "Idempotency-Key": str(uuid4())},
                        json={
                            "preset_id": preset["preset_id"],
                            "preset_revision": preset["revision"],
                            "goal": [
                                {"type": "text", "text": "Hello from Tom's first cloud turn."}
                            ],
                        },
                    )
                    self.assertEqual(submitted.status_code, 202, submitted.text)
                    turn_id = submitted.json()["turn"]["turn_id"]

                    settled = _wait_for_turn(client, session_id=session_id, turn_id=turn_id)
                    self.assertEqual(settled["state"], "completed", settled)
                    self.assertEqual(
                        settled["output_text_blocks"],
                        ["Anthropic cloud first-turn reply."],
                    )

                    anthropic_calls = [
                        json.loads(line)
                        for line in anthropic_wire_path.read_text(encoding="utf-8").splitlines()
                    ]
                    inference_posts = [
                        item["url"]
                        for item in anthropic_calls
                        if item["method"] == "POST" and item["url"].endswith("/v1/messages")
                    ]
                    self.assertEqual(len(inference_posts), 1, anthropic_calls)
                    self.assertEqual(
                        openai_catalog_queries,
                        [(OPENAI_INFERENCE_PROVIDER_ID, 10)],
                    )

                reopened_app = create_server_app(app_home=home, plugin_source_roots=source_roots)
                with TestClient(reopened_app) as reopened:
                    durably_read = reopened.get(
                        f"/api/v1/agent-sessions/{session_id}/turns/{turn_id}",
                        headers=AUTHORIZATION,
                    )
                    self.assertEqual(durably_read.status_code, 200, durably_read.text)
                    reopened_turn = durably_read.json()
                    self.assertEqual(
                        reopened_turn["output_text_blocks"],
                        ["Anthropic cloud first-turn reply."],
                    )
                    self.assertIsNotNone(reopened_turn["output_message_id"])

            self.assertEqual(ollama_attempts, [])
            self.assertEqual(openai_attempts, [])
            self.assertFalse(ollama_wire_path.exists())

            turn_events, model_events = _turn_events(home)
            self.assertEqual(len(model_events), 1, model_events)
            input_relations = _model_input_relations_by_terminal(home)
            self.assertIn(turn_id, turn_events)
            turn_completed = turn_events[turn_id]
            self.assertEqual(turn_completed["conversation_id"], session_id)
            self.assertEqual(
                turn_completed["output_message_id"], reopened_turn["output_message_id"]
            )
            terminal_event_id = str(turn_completed["model_invocation_terminal_event_id"])
            self.assertIn(terminal_event_id, model_events)
            self.assertEqual(
                turn_completed["model_input_message_ids"],
                [reopened_turn["submitted_message_id"]],
            )
            self.assertEqual(
                input_relations.get(terminal_event_id),
                [reopened_turn["submitted_message_id"]],
            )
            model_completed = model_events[terminal_event_id]
            self.assertEqual(model_completed["selected_provider_id"], ANTHROPIC_PROVIDER_ID)
            self.assertEqual(model_completed["selected_model_id"], ANTHROPIC_MODEL_ID)
            self.assertEqual(model_completed["terminal_state"], "completed")

    def test_single_server_chat_only_turn_upgrades_in_place_to_full_setup_and_second_turn(
        self,
    ) -> None:
        """Portable orchestration check across one live server, one home, and one conversation."""
        with (
            tempfile.TemporaryDirectory() as directory,
            ExitStack() as cleanup,
            ollama_turn_fixture(model_id=MODEL_ID, model_digest=MODEL_DIGEST) as ollama_url,
        ):
            root = Path(directory)
            home = ensure_home(root / "personal")
            cleanup.callback(restore_fixture_runtime_artifact_acls, home)
            initialize_selected_core(home)
            source_roots = stage_first_run_bundle_catalogs(root / "package")
            expected_platform_family = platforms.resolve_local_computer_platform().platform_family
            if expected_platform_family != "windows":
                windows_group = root / "windows"
                stage_manifest_plugin(
                    EXTERNAL_PLUGIN_SOURCE_ROOT
                    / "agentic_computer_resource_local/plugins/provider.computer.local_windows",
                    windows_group / "provider.computer.local_windows",
                )
                source_roots = (*source_roots, windows_group)
            windows_manifest_path = next(
                path
                for source_root in source_roots
                for path in source_root.glob("*/plugin.json")
                if json.loads(path.read_text(encoding="utf-8"))["id"] == WINDOWS_COMPUTER
            )
            windows_package_dir = windows_manifest_path.parent
            if json.loads(windows_manifest_path.read_text(encoding="utf-8"))["version"] != "0.1.2":
                stage_authentic_windows_computer_provider(windows_package_dir, version="0.1.2")

            with (
                patch.object(
                    windows_host,
                    "is_local_windows_filtered_administrator",
                    return_value=True,
                ),
                patch(
                    "branespace.app.server.application.main._generate_http_command_authority_secret",
                    return_value="local-secret",
                ),
            ):
                app = create_server_app(
                    app_home=home,
                    plugin_source_roots=source_roots,
                    reconcile_standard_agentic_foundation_on_start=True,
                )
                with TestClient(app) as client:
                    prepared = client.post(
                        "/api/v1/onboarding/prepare-provider",
                        headers=AUTHORIZATION,
                        json={
                            "provider_key": "ollama",
                            "settings": {"base_url": ollama_url},
                            "secret_values": {},
                        },
                    )
                    self.assertEqual(prepared.status_code, 200, prepared.text)

                    chat_saved = client.post(
                        "/api/v1/onboarding/apply-chat-only",
                        headers=AUTHORIZATION,
                        json={"provider_key": "ollama", "model_id": MODEL_ID},
                    )
                    self.assertEqual(chat_saved.status_code, 200, chat_saved.text)
                    self.assertEqual(chat_saved.json()["state"], "profile_configured")
                    basic_preset_id = chat_saved.json()["inference_preset_id"]

                    before_resources = client.get(
                        "/api/v1/computer-resources",
                        headers=AUTHORIZATION,
                    )
                    self.assertEqual(before_resources.status_code, 200, before_resources.text)
                    self.assertEqual(before_resources.json(), [])

                    basic_preset = _preset_by_id(client, basic_preset_id)
                    _grant_basic_preset_authority(client, basic_preset)

                    created = client.post(
                        "/api/v1/agent-sessions",
                        headers={**AUTHORIZATION, "Idempotency-Key": str(uuid4())},
                        json={},
                    )
                    self.assertEqual(created.status_code, 201, created.text)
                    session_id = created.json()["session"]["session_id"]

                    turn_1 = client.post(
                        f"/api/v1/agent-sessions/{session_id}/turns",
                        headers={**AUTHORIZATION, "Idempotency-Key": str(uuid4())},
                        json={
                            "preset_id": basic_preset["preset_id"],
                            "preset_revision": basic_preset["revision"],
                            "goal": [{"type": "text", "text": "First turn in chat-only mode."}],
                        },
                    )
                    self.assertEqual(turn_1.status_code, 202, turn_1.text)
                    turn_1_id = turn_1.json()["turn"]["turn_id"]
                    settled_1 = _wait_for_turn(client, session_id=session_id, turn_id=turn_1_id)
                    self.assertEqual(settled_1["state"], "completed", settled_1)
                    self.assertEqual(
                        settled_1["output_text_blocks"],
                        ["Chat-only first turn reply."],
                    )

                    # On pinned 0.1.2 Windows provider, Full setup upgrade choice is withheld.
                    withheld = client.get("/api/v1/onboarding", headers=AUTHORIZATION).json()
                    self.assertEqual(withheld["chat_only_state"], "profile_configured")
                    self.assertFalse(withheld["windows_setup_choice"])

                    # Once a complete supported 0.1.4 Windows provider is staged, the wizard offers upgrade.
                    stage_authentic_windows_computer_provider(windows_package_dir, version="0.1.4")
                    offered = client.get("/api/v1/onboarding", headers=AUTHORIZATION).json()
                    self.assertEqual(offered["chat_only_state"], "profile_configured")
                    self.assertTrue(offered["windows_setup_choice"])

                    # Upgrade in place on the SAME running server and verify live /computer-resources (no 503).
                    role = {
                        "provider_key": "ollama",
                        "model_id": MODEL_ID,
                        "settings": {},
                        "secret_values": {},
                    }
                    upgraded = client.post(
                        "/api/v1/onboarding/apply",
                        headers=AUTHORIZATION,
                        json={"inference": role, "embedding": role},
                    )
                    self.assertEqual(upgraded.status_code, 200, upgraded.text)
                    self.assertFalse(upgraded.json()["restart_required"])
                    full_preset_id = upgraded.json()["inference_preset_id"]
                    self.assertNotEqual(full_preset_id, basic_preset_id)

                    status = client.get("/api/v1/onboarding", headers=AUTHORIZATION).json()
                    self.assertEqual(
                        status["readiness_state"], "ready", status["readiness_blockers"]
                    )

                    live_resources = client.get(
                        "/api/v1/computer-resources",
                        headers=AUTHORIZATION,
                    )
                    self.assertEqual(live_resources.status_code, 200, live_resources.text)
                    self.assertEqual(len(live_resources.json()), 1)
                    self.assertTrue(live_resources.json()[0]["execution_ready"])
                    self.assertEqual(
                        live_resources.json()[0]["descriptor"]["platform_family"],
                        expected_platform_family,
                    )

                    preserved_basic = _preset_by_id(client, basic_preset_id)
                    self.assertEqual(preserved_basic["revision"], basic_preset["revision"])
                    full_preset = _preset_by_id(client, full_preset_id)
                    _grant_basic_preset_authority(client, full_preset)

                    turn_2 = client.post(
                        f"/api/v1/agent-sessions/{session_id}/turns",
                        headers={**AUTHORIZATION, "Idempotency-Key": str(uuid4())},
                        json={
                            "preset_id": full_preset["preset_id"],
                            "preset_revision": full_preset["revision"],
                            "goal": [
                                {
                                    "type": "text",
                                    "text": "Send second turn after full upgrade.",
                                }
                            ],
                        },
                    )
                    self.assertEqual(turn_2.status_code, 202, turn_2.text)
                    turn_2_id = turn_2.json()["turn"]["turn_id"]
                    settled_2 = _wait_for_turn(client, session_id=session_id, turn_id=turn_2_id)
                    self.assertEqual(settled_2["state"], "completed", settled_2)
                    self.assertEqual(
                        settled_2["output_text_blocks"],
                        ["Full-setup second turn reply."],
                    )

                reopened_app = create_server_app(
                    app_home=home,
                    plugin_source_roots=source_roots,
                    reconcile_standard_agentic_foundation_on_start=True,
                )
                with TestClient(reopened_app) as reopened:
                    reopened_resources = reopened.get(
                        "/api/v1/computer-resources",
                        headers=AUTHORIZATION,
                    )
                    self.assertEqual(reopened_resources.status_code, 200, reopened_resources.text)
                    self.assertEqual(len(reopened_resources.json()), 1)
                    self.assertTrue(reopened_resources.json()[0]["execution_ready"])
                    self.assertEqual(
                        reopened_resources.json()[0]["descriptor"]["platform_family"],
                        expected_platform_family,
                    )

                    reopened_turns: dict[str, dict[str, object]] = {}
                    for expected_id, expected_reply in (
                        (turn_1_id, "Chat-only first turn reply."),
                        (turn_2_id, "Full-setup second turn reply."),
                    ):
                        reopened_turn = reopened.get(
                            f"/api/v1/agent-sessions/{session_id}/turns/{expected_id}",
                            headers=AUTHORIZATION,
                        )
                        self.assertEqual(reopened_turn.status_code, 200, reopened_turn.text)
                        reopened_payload = reopened_turn.json()
                        self.assertEqual(
                            reopened_payload["output_text_blocks"],
                            [expected_reply],
                        )
                        self.assertIsNotNone(reopened_payload["output_message_id"])
                        reopened_turns[expected_id] = reopened_payload

            turn_events, model_events = _turn_events(home)
            input_relations = _model_input_relations_by_terminal(home)
            reopened_1 = reopened_turns[turn_1_id]
            reopened_2 = reopened_turns[turn_2_id]
            self.assertNotEqual(
                reopened_1["submitted_message_id"], reopened_2["submitted_message_id"]
            )
            self.assertNotEqual(reopened_1["output_message_id"], reopened_2["output_message_id"])
            terminal_1_id = str(turn_events[turn_1_id]["model_invocation_terminal_event_id"])
            terminal_2_id = str(turn_events[turn_2_id]["model_invocation_terminal_event_id"])
            self.assertNotEqual(terminal_1_id, terminal_2_id)
            expected_inputs = {
                turn_1_id: [reopened_1["submitted_message_id"]],
                turn_2_id: [reopened_2["submitted_message_id"]],
            }
            for expected_id, expected_message_ids in expected_inputs.items():
                self.assertIn(expected_id, turn_events)
                completed = turn_events[expected_id]
                self.assertEqual(completed["conversation_id"], session_id)
                self.assertEqual(
                    completed["output_message_id"],
                    reopened_turns[expected_id]["output_message_id"],
                )
                self.assertEqual(completed["model_input_message_ids"], expected_message_ids)
                terminal_id = str(completed["model_invocation_terminal_event_id"])
                self.assertIn(terminal_id, model_events)
                self.assertEqual(model_events[terminal_id]["terminal_state"], "completed")
                self.assertEqual(input_relations.get(terminal_id), expected_message_ids)


if __name__ == "__main__":
    unittest.main()
