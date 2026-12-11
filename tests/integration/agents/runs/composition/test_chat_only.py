"""One real Basic-only composition. Native Windows token observations are tested separately."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, contextmanager
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.runtime.computer import platforms, windows_host
from branespace.app.runtime.plugins.artifacts import PluginRuntimeArtifactError
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.application.main import create_server_app
from branespace.app.services.agents.chat_onboarding import commands as chat_commands
from branespace.app.services.agents.chat_onboarding import profile as chat_profile
from branespace.app.services.agents.chat_onboarding.profile import (
    CHAT_RUNTIME,
    WINDOWS_COMPUTER,
    chat_document,
)
from branespace.app.services.agents.composition_presets import (
    create_agent_run_composition_preset,
    delete_agent_run_composition_preset,
    replace_agent_run_composition_preset,
    set_default_agent_run_composition_preset,
)
from branespace.app.services.extensions.management.lifecycle import activate_plugin
from branespace.app.services.onboarding.provider_catalog import onboarding_provider_definition
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.onboarding.test_first_run_runtime_expansion import (
    AUTHORIZATION,
    EXTERNAL_PLUGIN_SOURCE_ROOT,
    MODEL_ID,
    OLLAMA_PLUGIN_ID,
    loaded_plugin_ids,
    ollama_fixture,
    runtime_document,
    stage_first_run_bundle_catalogs,
    stage_manifest_plugin,
)
from tests.support.extensions import runtime_artifacts
from tests.support.plugins.staged_provider_transports import (
    stage_authentic_windows_computer_provider,
)
from tests.support.substrate.sqlserver import restore_fixture_runtime_artifact_acls

STATUS = "/api/v1/onboarding"
APPLY = STATUS + "/apply-chat-only"
TARGET = {"provider_key": "ollama", "model_id": MODEL_ID}


class WindowsSetupOfferTests(unittest.TestCase):
    def test_incomplete_or_drifted_computer_projection_cannot_offer_full_setup(self):
        computer = dict(
            plugin_id=WINDOWS_COMPUTER,
            source_discovered=True,
            source_version="0.1.4",
            installed=True,
            lifecycle_version="0.1.4",
            installed_release_activated=True,
            activated=True,
            runtime_loaded=True,
            activation_failure_code=None,
        )
        for changes, offered in (
            ({}, True),
            ({"installed": None}, False),
            ({"lifecycle_version": "0.1.3"}, False),
            ({"source_discovered": False}, False),
            ({"runtime_loaded": False}, False),
            ({"activated": False}, False),
            ({"activation_failure_code": "failed"}, False),
            ({"source_version": "0.1." + "9" * 5000}, False),
        ):
            with self.subTest(changed_fields=tuple(changes)):
                entry = SimpleNamespace(**(computer | changes))
                result = SimpleNamespace(
                    entries=(entry,), lifecycle_error=None, activation_error=None
                )
                self.assertIs(chat_profile.offers_standard_windows_setup(result), offered)
        for field in ("lifecycle_error", "activation_error"):
            result = SimpleNamespace(
                entries=(SimpleNamespace(**computer),), lifecycle_error=None, activation_error=None
            )
            setattr(result, field, "unavailable")
            self.assertFalse(chat_profile.offers_standard_windows_setup(result))


class ChatOnlyOnboardingTests(unittest.TestCase):
    def setUp(self):
        self.native_role = windows_host.is_local_windows_filtered_administrator
        windows_host_role = platforms.resolve_local_computer_platform().platform_family == "windows"
        self.native_filtered_windows = (
            windows_host_role and windows_host.is_local_windows_filtered_administrator()
        )
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ollama_url = self.enterContext(ollama_fixture())
        self.home = root / "personal"
        self.addCleanup(restore_fixture_runtime_artifact_acls, self.home)
        initialize_selected_core(self.home)
        self.roots = stage_first_run_bundle_catalogs(root / "package")
        if platforms.resolve_local_computer_platform().platform_family != "windows":
            group = root / "windows"
            stage_manifest_plugin(
                EXTERNAL_PLUGIN_SOURCE_ROOT
                / "agentic_computer_resource_local/plugins/provider.computer.local_windows",
                group / "provider.computer.local_windows",
            )
            self.roots += (group,)
        self.role = self.enterContext(
            patch.object(windows_host, "is_local_windows_filtered_administrator", return_value=True)
        )
        self.enterContext(
            patch(
                "branespace.app.server.application.main._generate_http_command_authority_secret",
                return_value="local-secret",
            )
        )

    @contextmanager
    def server(self):
        app = create_server_app(
            app_home=self.home,
            plugin_source_roots=self.roots,
            reconcile_standard_agentic_foundation_on_start=True,
        )
        with TestClient(app) as client:
            yield client

    def prepare(self, client):
        response = client.post(
            STATUS + "/prepare-provider",
            headers=AUTHORIZATION,
            json={
                "provider_key": "ollama",
                "settings": {"base_url": self.ollama_url},
                "secret_values": {},
            },
        )
        self.assertEqual(response.status_code, 200, response.text)

    def durable_counts(self):
        with closing(
            sqlite3.connect(database_path(self.home).as_uri() + "?mode=ro", uri=True)
        ) as db:
            return tuple(
                db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]
                for table in ("events", "permission_grants", "scoped_permission_grants", "jobs")
            )

    def test_standard_choice_follows_the_discovered_windows_provider_without_activating_it(self):
        manifest_path = next(
            path
            for root in self.roots
            for path in root.glob("*/plugin.json")
            if json.loads(path.read_text())["id"] == WINDOWS_COMPUTER
        )
        manifest = json.loads(manifest_path.read_text())
        before = self.durable_counts()
        for version, supported in (("0.1.3", False), ("0.1.4", True), ("0.1.10", True)):
            manifest_path.write_text(json.dumps({**manifest, "version": version}))
            with self.subTest(version=version), self.server() as client:
                status = client.get(STATUS, headers=AUTHORIZATION).json()
                self.assertEqual(status["chat_only_state"], "available")
                self.assertIs(status["windows_setup_choice"], supported)
        self.assertEqual(self.durable_counts(), before)

    def test_explicit_basic_only_save_and_cold_read_leave_standard_and_authority_separate(self):
        with self.server() as client:
            initial = client.get(STATUS, headers=AUTHORIZATION).json()
            self.assertEqual(initial["chat_only_state"], "available")
            self.assertEqual(client.post(APPLY, json=TARGET).status_code, 401)
            self.assertEqual(
                client.post(
                    APPLY, headers=AUTHORIZATION, json=dict(TARGET, embedding={})
                ).status_code,
                422,
            )
            self.assertEqual(
                client.post(APPLY, headers=AUTHORIZATION, json=TARGET).json()["failure_code"],
                "provider_preparation_required",
            )
            for model in ("*", "fixture-*", " model ", "a\x7fb"):
                with self.subTest(model=model):
                    bad = client.post(
                        APPLY, headers=AUTHORIZATION, json=dict(TARGET, model_id=model)
                    )
                    self.assertEqual(
                        (bad.status_code, bad.json()["failure_code"]),
                        (422, "invalid_inference_selection"),
                    )
            self.role.return_value = False
            self.assertEqual(
                client.get(STATUS, headers=AUTHORIZATION).json()["chat_only_state"], "unavailable"
            )
            self.assertEqual(
                client.post(APPLY, headers=AUTHORIZATION, json=TARGET).json()["failure_code"],
                "chat_only_unavailable",
            )
            self.assertFalse(loaded_plugin_ids(runtime_document(client)))
            self.role.return_value = True
            self.prepare(client)
            saved = client.post(APPLY, headers=AUTHORIZATION, json=TARGET)
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertEqual(saved.headers["cache-control"], "no-store")
            self.assertEqual(saved.json()["state"], "profile_configured")
            ident = saved.json()["inference_preset_id"]
            self.assertEqual(
                loaded_plugin_ids(runtime_document(client)), {*CHAT_RUNTIME, OLLAMA_PLUGIN_ID}
            )
        with self.server() as client:
            cold = client.get(STATUS, headers=AUTHORIZATION).json()
            self.assertEqual(cold["chat_only_state"], "profile_configured")
            self.assertEqual(cold["default_inference"]["preset_id"], ident)
            self.assertEqual(cold["state"], "needs_setup")
            self.assertNotEqual(cold["readiness_state"], "ready")
            self.assertIsNone(cold["default_embedding"])
            self.assertIsNone(
                client.get(
                    "/api/v1/agent-run-sequential-composition-presets", headers=AUTHORIZATION
                ).json()["default"]
            )
            listing = client.get(
                "/api/v1/agent-run-composition-presets", headers=AUTHORIZATION
            ).json()
            self.assertEqual(len(listing["presets"]), 1)
            self.assertEqual(listing["default"]["preset_id"], ident)
            counts = self.durable_counts()
            self.assertEqual(counts[1:], (0, 0, 0))
            before_revision = listing["default"]["preset_revision"]
            self.assertEqual(
                client.post(APPLY, headers=AUTHORIZATION, json=TARGET).json(), saved.json()
            )
            self.assertEqual(
                client.get("/api/v1/agent-run-composition-presets", headers=AUTHORIZATION).json()[
                    "default"
                ]["preset_revision"],
                before_revision,
            )
            self.assertEqual(self.durable_counts(), counts)

            self.role.return_value = False
            self.assertEqual(
                client.get(STATUS, headers=AUTHORIZATION).json()["chat_only_state"], "unavailable"
            )
            self.assertEqual(
                client.get("/api/v1/agent-run-composition-presets", headers=AUTHORIZATION).json()[
                    "default"
                ],
                listing["default"],
            )
            self.assertEqual(self.durable_counts(), counts)

    def test_partial_standard_apply_cannot_disguise_or_repair_the_excluded_windows_computer(self):
        if platforms.resolve_local_computer_platform().platform_family == "windows":
            self.skipTest(
                "This fixture deliberately mounts the Windows provider on a different OS."
            )
        selected = platforms.LocalComputerPlatform(
            "windows",
            WINDOWS_COMPUTER,
            WINDOWS_COMPUTER + ".current_user",
            "Local Windows computer resource",
        )
        self.enterContext(
            patch(
                "branespace.app.services.onboarding.provider_catalog.resolve_local_computer_platform",
                return_value=selected,
            )
        )
        self.enterContext(
            patch(
                "branespace.app.services.extensions.runtime.mounted.onboarding_expansion.resolve_local_computer_platform",
                return_value=selected,
            )
        )
        with self.server() as client:
            self.prepare(client)
            roles = dict(TARGET, settings={}, secret_values={})
            rejected = client.post(
                STATUS + "/apply",
                headers=AUTHORIZATION,
                json={"inference": roles, "embedding": roles},
            )
            self.assertEqual(rejected.status_code, 422, rejected.text)
            self.assertIn(
                "plugin:" + WINDOWS_COMPUTER + ":activated", rejected.json()["completed_steps"]
            )
        with self.server() as client:
            runtime = runtime_document(client)
            failures = {
                i["plugin_id"]: i["state"]
                for i in runtime["plugin_results"]
                if i["state"].startswith("failed")
            }
            self.assertEqual(failures, {WINDOWS_COMPUTER: "failed_entrypoint"})
            self.role.return_value = False
            self.assertEqual(
                client.post(APPLY, headers=AUTHORIZATION, json=TARGET).json()["failure_code"],
                "chat_only_unavailable",
            )
            self.role.return_value = True
            saved = client.post(APPLY, headers=AUTHORIZATION, json=TARGET)
            self.assertEqual(saved.status_code, 200, saved.text)
            after = runtime_document(client)
            self.assertEqual(
                [i for i in after["plugin_results"] if i["plugin_id"] == WINDOWS_COMPUTER],
                [i for i in runtime["plugin_results"] if i["plugin_id"] == WINDOWS_COMPUTER],
            )
            projection = client.get(STATUS, headers=AUTHORIZATION).json()
            self.assertEqual(projection["chat_only_state"], "profile_configured")
            self.assertNotEqual(projection["readiness_state"], "ready")
            self.assertIsNone(projection["default_embedding"])
            with patch.object(
                chat_profile,
                "verify_plugin_runtime_artifact_stage",
                side_effect=PluginRuntimeArtifactError("unavailable stage"),
            ):
                counts = self.durable_counts()
                self.assertEqual(
                    client.get(STATUS, headers=AUTHORIZATION).json()["chat_only_state"],
                    "unavailable",
                )
                self.assertEqual(
                    client.post(APPLY, headers=AUTHORIZATION, json=TARGET).status_code, 422
                )
                self.assertEqual(self.durable_counts(), counts)

    def assert_saved_chat_upgrades_in_place(self):
        computer = platforms.resolve_local_computer_platform().plugin_id
        with self.server() as client:
            self.prepare(client)
            basic = client.post(APPLY, headers=AUTHORIZATION, json=TARGET)
            self.assertEqual(basic.status_code, 200, basic.text)
            basic_id = basic.json()["inference_preset_id"]
            original = client.get(
                "/api/v1/agent-run-composition-presets", headers=AUTHORIZATION
            ).json()["presets"][0]
            grants = self.durable_counts()[1:3]
        with self.server() as client:
            status = client.get(STATUS, headers=AUTHORIZATION).json()
            self.assertEqual(status["chat_only_state"], "profile_configured")
            self.assertTrue(status["windows_setup_choice"])
            role = dict(TARGET, settings={}, secret_values={})
            full = client.post(
                STATUS + "/apply",
                headers=AUTHORIZATION,
                json={"inference": role, "embedding": role},
            )
            self.assertEqual(full.status_code, 200, full.text)
            full_id = full.json()["inference_preset_id"]
            self.assertNotEqual(basic_id, full_id)
            self.assertIn(computer, loaded_plugin_ids(runtime_document(client)))
        with self.server() as client:
            status = client.get(STATUS, headers=AUTHORIZATION).json()
            self.assertEqual(status["readiness_state"], "ready")
            self.assertNotEqual(status["chat_only_state"], "profile_configured")
            self.assertEqual(status["default_inference"]["preset_id"], full_id)
            presets = client.get(
                "/api/v1/agent-run-composition-presets", headers=AUTHORIZATION
            ).json()["presets"]
            self.assertIn(original, presets)
            self.assertEqual(len(presets), 2)
            repeated = client.post(
                STATUS + "/apply",
                headers=AUTHORIZATION,
                json={"inference": role, "embedding": role},
            )
            self.assertEqual(repeated.status_code, 200, repeated.text)
            self.assertEqual(repeated.json()["inference_preset_id"], full_id)
            self.assertEqual(self.durable_counts()[1:3], grants)

    def test_saved_chat_upgrades_in_place_with_the_hosts_own_computer_plugin(self):
        windows_package_dir = next(
            path.parent
            for source_root in self.roots
            for path in source_root.glob("*/plugin.json")
            if json.loads(path.read_text(encoding="utf-8"))["id"] == WINDOWS_COMPUTER
        )
        stage_authentic_windows_computer_provider(windows_package_dir, version="0.1.4")
        self.assert_saved_chat_upgrades_in_place()

    def test_native_filtered_windows_can_move_from_saved_chat_to_standard_in_the_same_database(
        self,
    ):
        if not self.native_filtered_windows:
            self.skipTest(
                "Requires an ordinary interactive Windows 11 login with a filtered token."
            )
        # All product observations in this test must use the actual native token.
        with patch.object(
            windows_host, "is_local_windows_filtered_administrator", wraps=self.native_role
        ):
            self.assert_saved_chat_upgrades_in_place()

    def test_optional_plugin_failure_cannot_grant_block_or_clear_chat_setup(self):
        extra = self.home.parent / "optional"
        runtime_artifacts.write_plugin_release(
            extra,
            version="1.0.0",
            declared_paths=("runtime.py",),
            artifact_contents={
                "runtime.py": b"def register(context):\n    raise RuntimeError('unavailable')\n"
            },
        )
        self.roots += (extra,)
        with self.server() as client:
            self.prepare(client)
        runtime_artifacts.install_enable(self.home, extra)
        activate_plugin(
            home=self.home,
            plugin_id=runtime_artifacts.PLUGIN_ID,
            plugin_source_roots=self.roots,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        with self.server() as client:

            def reported_failure():
                status = client.get("/api/v1/operational-status", headers=AUTHORIZATION)
                self.assertEqual(status.status_code, 200, status.text)
                return next(
                    item
                    for item in status.json()["failures"]
                    if item["plugin_id"] == runtime_artifacts.PLUGIN_ID
                    and item["operation"] == "plugin.runtime.load"
                )

            failure = reported_failure()
            self.assertEqual(failure["status"], "unresolved")
            history_url = f"/api/v1/operational-failures/{failure['id']}/history"
            history = client.get(history_url, headers=AUTHORIZATION)
            self.assertEqual(history.status_code, 200, history.text)
            runtime = runtime_document(client)["plugin_results"]
            self.assertEqual(
                [
                    item["state"]
                    for item in runtime
                    if item["plugin_id"] == runtime_artifacts.PLUGIN_ID
                ],
                ["failed_entrypoint"],
            )
            self.role.return_value = False
            self.assertEqual(
                client.get(STATUS, headers=AUTHORIZATION).json()["chat_only_state"], "unavailable"
            )
            self.role.return_value = True
            self.assertEqual(
                client.get(STATUS, headers=AUTHORIZATION).json()["chat_only_state"], "available"
            )
            response = client.post(APPLY, headers=AUTHORIZATION, json=TARGET)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(
                client.get(STATUS, headers=AUTHORIZATION).json()["chat_only_state"],
                "profile_configured",
            )
            after = reported_failure()
            for key in ("id", "revision", "status", "operation", "first_observed_at"):
                self.assertEqual(after[key], failure[key])
            self.assertEqual(client.get(history_url, headers=AUTHORIZATION).json(), history.json())
            self.assertNotIn(
                runtime_artifacts.PLUGIN_ID, loaded_plugin_ids(runtime_document(client))
            )
            self.assertEqual(self.durable_counts()[1:], (0, 0, 0))

    def test_unknown_default_write_is_reported_once_and_explicit_retry_reuses_profile(self):
        with self.server() as client:
            self.prepare(client)
            with patch.object(
                chat_commands,
                "set_default_agent_run_composition_preset",
                side_effect=TransactionCommitOutcomeUnknownError("unconfirmed"),
            ) as write:
                refused = client.post(APPLY, headers=AUTHORIZATION, json=TARGET)
            self.assertEqual(write.call_count, 1)
            self.assertEqual(refused.status_code, 503)
            self.assertIn("outcome is unknown", refused.json()["detail"])
            self.assertEqual(refused.headers["cache-control"], "no-store")
            url = "/api/v1/agent-run-composition-presets"
            before = client.get(url, headers=AUTHORIZATION).json()
            self.assertIsNone(before["default"])
            self.assertEqual(len(before["presets"]), 1)
            self.assertEqual(
                client.get(STATUS, headers=AUTHORIZATION).json()["chat_only_state"], "available"
            )
            accepted = client.post(APPLY, headers=AUTHORIZATION, json=TARGET)
            self.assertEqual(accepted.status_code, 200, accepted.text)
            after = client.get(url, headers=AUTHORIZATION).json()
            self.assertEqual(before["presets"], after["presets"])
            self.assertEqual(after["default"]["preset_id"], accepted.json()["inference_preset_id"])
            self.assertEqual(self.durable_counts()[1:], (0, 0, 0))
            counts = self.durable_counts()
            real_read = chat_commands.inspect_onboarding
            reads = []

            def unavailable_confirmation(**kwargs):
                reads.append(None)
                if len(reads) == 2:
                    raise chat_commands.OnboardingQueryError("indeterminate confirmation")
                return real_read(**kwargs)

            with patch.object(
                chat_commands, "inspect_onboarding", side_effect=unavailable_confirmation
            ):
                unknown = client.post(APPLY, headers=AUTHORIZATION, json=TARGET)
            self.assertEqual(unknown.status_code, 503)
            self.assertEqual(len(reads), 2)
            self.assertEqual(self.durable_counts(), counts)
            self.assertEqual(
                client.get(url, headers=AUTHORIZATION).json()["default"], after["default"]
            )

    def test_an_unrelated_edited_or_deleted_basic_profile_cannot_establish_chat_choice(self):
        source = onboarding_provider_definition("ollama")
        document = asdict(chat_document(source, MODEL_ID))
        writer = dict(home=self.home, command_origin=LOCAL_CLI_COMMAND_ORIGIN)
        with self.server() as client:
            self.prepare(client)
            arbitrary = create_agent_run_composition_preset(**writer, **document).preset
            set_default_agent_run_composition_preset(
                **writer, preset_id=arbitrary.preset_id, expected_revision=arbitrary.revision
            )
            self.assertEqual(
                client.get(STATUS, headers=AUTHORIZATION).json()["chat_only_state"], "available"
            )
            saved = client.post(APPLY, headers=AUTHORIZATION, json=TARGET)
            self.assertEqual(saved.status_code, 200, saved.text)
            ident = saved.json()["inference_preset_id"]
            self.assertNotEqual(ident, arbitrary.preset_id)
            before = client.get(
                "/api/v1/agent-run-composition-presets", headers=AUTHORIZATION
            ).json()["default"]
            altered = replace_agent_run_composition_preset(
                **writer,
                **dict(document, display_name="My edited profile"),
                preset_id=ident,
                expected_revision=before["preset_revision"],
            ).preset
            for state in ("edited", "deleted"):
                with self.subTest(state=state):
                    if state == "deleted":
                        delete_agent_run_composition_preset(
                            **writer, preset_id=ident, expected_revision=altered.revision
                        )
                    counts = self.durable_counts()
                    self.assertNotEqual(
                        client.get(STATUS, headers=AUTHORIZATION).json()["chat_only_state"],
                        "profile_configured",
                    )
                    refused = client.post(APPLY, headers=AUTHORIZATION, json=TARGET)
                    self.assertEqual(
                        (refused.status_code, refused.json()["failure_code"]),
                        (422, "chat_profile_changed"),
                    )
                    self.assertEqual(self.durable_counts(), counts)
