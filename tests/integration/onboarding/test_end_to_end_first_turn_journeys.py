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
from branespace.app.runtime.plugins.artifacts import plugin_runtime_source_revision
from branespace.app.runtime.plugins.manifest_io import load_plugin_manifest
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.application.main import create_server_app
from branespace.app.services.agents.chat_onboarding.profile import WINDOWS_COMPUTER
from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
)
from branespace.app.services.onboarding.provider_catalog import (
    onboarding_provider_policy,
    onboarding_providers,
    verify_approved_onboarding_manifest,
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
from branespace.kernel.domain.extensions.plugins import ManifestValidationPhase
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
    offline_cloud_transport,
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


def _prepare_provider(
    client: TestClient,
    *,
    provider_key: str,
    settings: dict[str, object] | None = None,
    secret_values: dict[str, str] | None = None,
) -> dict[str, object]:
    response = client.post(
        "/api/v1/onboarding/prepare-provider",
        headers=AUTHORIZATION,
        json={
            "provider_key": provider_key,
            "settings": settings or {},
            "secret_values": secret_values or {},
        },
    )
    if response.status_code != 200 or response.json().get("restart_required") is not False:
        raise AssertionError(response.text)
    return response.json()


def _create_session(client: TestClient) -> str:
    created = client.post(
        "/api/v1/agent-sessions",
        headers={**AUTHORIZATION, "Idempotency-Key": str(uuid4())},
        json={},
    )
    if created.status_code != 201:
        raise AssertionError(created.text)
    return str(created.json()["session"]["session_id"])


def _submit_and_settle_turn(
    client: TestClient,
    *,
    session_id: str,
    preset: dict[str, object],
    prompt: str,
) -> tuple[str, dict[str, object]]:
    submitted = client.post(
        f"/api/v1/agent-sessions/{session_id}/turns",
        headers={**AUTHORIZATION, "Idempotency-Key": str(uuid4())},
        json={
            "preset_id": preset["preset_id"],
            "preset_revision": preset["revision"],
            "goal": [{"type": "text", "text": prompt}],
        },
    )
    if submitted.status_code != 202:
        raise AssertionError(submitted.text)
    turn_id = str(submitted.json()["turn"]["turn_id"])
    return turn_id, _wait_for_turn(client, session_id=session_id, turn_id=turn_id)


def _assert_single_ready_computer_resource(
    client: TestClient, *, expected_platform_family: str
) -> None:
    response = client.get("/api/v1/computer-resources", headers=AUTHORIZATION)
    if response.status_code != 200:
        raise AssertionError(response.text)
    items = response.json()
    if (
        len(items) != 1
        or not items[0].get("execution_ready")
        or items[0]["descriptor"]["platform_family"] != expected_platform_family
    ):
        raise AssertionError(f"unexpected computer-resources payload: {items!r}")


class EndToEndFirstTurnOnboardingJourneysTests(unittest.TestCase):
    def test_pinned_model_manifests_match_onboarding_policy(self) -> None:
        if not EXTERNAL_PLUGIN_SOURCE_ROOT.is_dir():
            self.skipTest(f"external plugin source root unavailable: {EXTERNAL_PLUGIN_SOURCE_ROOT}")
        policy = onboarding_provider_policy()
        providers = onboarding_providers()
        rows = []
        for path in sorted(EXTERNAL_PLUGIN_SOURCE_ROOT.glob("provider.*/plugin.json")):
            manifest = load_plugin_manifest(path, phase=ManifestValidationPhase.SOURCE)
            provided = {item.name for item in manifest.capabilities.provides}
            if not {"model.infer", "model.embed"} & provided:
                continue
            (conn,) = manifest.connection_types
            required = tuple(k for k, v in conn.secret_requirements.items() if v.required)
            revision = plugin_runtime_source_revision(
                plugin_id=manifest.id,
                source_root=path.parent,
                artifact_paths=manifest.runtime_artifacts,
            )
            self.assertIn(manifest.id, policy.by_plugin_id)
            verify_approved_onboarding_manifest(
                manifest,
                runtime_artifact_revision=revision,
                approved=policy.by_plugin_id[manifest.id],
            )
            rows.append(
                (
                    manifest.id,
                    conn.id,
                    required,
                    "model.infer" in provided,
                    "model.embed" in provided,
                )
            )
        self.assertEqual(len({row[0] for row in rows}), len(rows))
        self.assertEqual(
            sorted(rows),
            sorted(
                (
                    p.plugin_id,
                    p.connection_type_id,
                    p.required_secret_names,
                    p.model_provider_id is not None,
                    p.embedding_provider_id is not None,
                )
                for p in providers
            ),
        )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = ensure_home(root / ".branespace")
            initialize_selected_core(home)
            unlisted_dir = root / "unlisted" / "provider.unlisted_fixture"
            stage_manifest_plugin(EXTERNAL_PLUGIN_SOURCE_ROOT / "provider.openai", unlisted_dir)
            unlisted_manifest = json.loads((unlisted_dir / "plugin.json").read_text())
            unlisted_manifest["id"] = "ai.branespace.provider.unlisted_fixture"
            unlisted_manifest["connection_types"][0]["id"] = (
                "ai.branespace.provider.unlisted_fixture.connection.account"
            )
            (unlisted_dir / "plugin.json").write_text(json.dumps(unlisted_manifest))
            projected = inspect_onboarding(
                home=home,
                plugin_source_roots=(root / "unlisted", EXTERNAL_PLUGIN_SOURCE_ROOT),
                executable_lookup=lambda _: None,
            )
            self.assertEqual(
                tuple(item.provider_key for item in projected.providers),
                tuple(item.provider_key for item in providers),
            )
            self.assertNotIn(
                "ai.branespace.provider.unlisted_fixture",
                {item.plugin_id for item in projected.providers},
            )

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
            source_roots = (*starter_roots, cloud_root)
            vault = RecordingReadWriteVault()

            with (
                _shared_recording_os_vault(vault),
                offline_cloud_transport() as (anthropic_calls, blocked),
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
                    _prepare_provider(
                        client,
                        provider_key="anthropic",
                        secret_values={"api_key": ANTHROPIC_SECRET},
                    )
                    cat_a = client.post(
                        f"/api/v1/model-provider-account-catalog/{ANTHROPIC_PROVIDER_ID}/query",
                        headers=AUTHORIZATION,
                        json={"max_models": 10},
                    )
                    self.assertEqual(cat_a.status_code, 200, cat_a.text)
                    self.assertEqual(cat_a.json()["models"][0]["model_id"], ANTHROPIC_MODEL_ID)

                    _prepare_provider(
                        client,
                        provider_key="openai",
                        secret_values={"api_key": OPENAI_SECRET},
                    )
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
                    session_id = _create_session(client)
                    turn_id, settled = _submit_and_settle_turn(
                        client,
                        session_id=session_id,
                        preset=preset,
                        prompt="Hello from Tom's first cloud turn.",
                    )
                    self.assertEqual(settled["state"], "completed", settled)
                    self.assertEqual(
                        settled["output_text_blocks"],
                        ["Anthropic cloud first-turn reply."],
                    )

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
            self.assertEqual(blocked, [])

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
                    _prepare_provider(
                        client,
                        provider_key="ollama",
                        settings={"base_url": ollama_url},
                    )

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
                    session_id = _create_session(client)
                    turn_1_id, settled_1 = _submit_and_settle_turn(
                        client,
                        session_id=session_id,
                        preset=basic_preset,
                        prompt="First turn in chat-only mode.",
                    )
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

                    _assert_single_ready_computer_resource(
                        client, expected_platform_family=expected_platform_family
                    )

                    preserved_basic = _preset_by_id(client, basic_preset_id)
                    self.assertEqual(preserved_basic["revision"], basic_preset["revision"])
                    full_preset = _preset_by_id(client, full_preset_id)
                    _grant_basic_preset_authority(client, full_preset)

                    turn_2_id, settled_2 = _submit_and_settle_turn(
                        client,
                        session_id=session_id,
                        preset=full_preset,
                        prompt="Send second turn after full upgrade.",
                    )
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
                    _assert_single_ready_computer_resource(
                        reopened, expected_platform_family=expected_platform_family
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
