"""Real local OAuth source publication; it must not establish token/tool authority."""

from __future__ import annotations

import asyncio
import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.cli.main import main
from branespace.app.runtime.plugins.artifacts import stage_plugin_runtime_artifacts
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    disable_plugin,
    enable_plugin,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_handoff
from branespace.app.services.governance.authorizations.registration.clients import (
    ClientRegistrationOutcomeUnknown,
    ClientRegistrationUnavailable,
    OAuthClientRegistrationCommands,
    inspect_oauth_client_registration,
)
from branespace.app.services.governance.authorizations.registration.selections import (
    ClientSelectionUnavailable,
    OAuthClientRegistrationSelectionCommands,
    inspect_oauth_registration_selection,
)
from branespace.app.services.governance.connections import create_connection
from branespace.app.services.governance.connections.catalog.sources import (
    CustomRemoteSourceCommandError,
    CustomRemoteSourceCommands,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.services.connections.oauth._protocol.values import (
    value_digest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_STEWARD_PLUGIN_ID,
)
from tests.support.connections.fixtures import last_event_sequence
from tests.support.extensions.contract_sidecars import install_and_activate
from tests.support.extensions.runtime_loading import borrowed_mount
from tests.support.plugins.catalog import conformance_plugin_directory


def _select_first_revision(commands, source):
    return commands.select_from_controlling_terminal(
        source_id=source.source_brane_id, expected_source_revision=1
    )


def _selection_commands(case, *, core_port):
    return OAuthClientRegistrationSelectionCommands(
        storage_provider=case.storage_provider,
        home=case.home,
        plugin_source_roots=case.roots,
        mounted_runtime=case.commands._mounted,
        core_port=core_port,
    )


class OAuthSourceSetupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory(prefix="branespace-oauth-source-")
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name).resolve()
        cls.home = ensure_home(cls.root / "home")
        cls.roots = (cls.root / "plugins",)
        initialize_selected_core(cls.home)
        for name in ("core.connections", "integration.mcp"):
            source = cls.roots[0] / name
            shutil.copytree(conformance_plugin_directory(name), source)
            path = source / "plugin.json"
            manifest = PluginManifest.from_mapping(json.loads(path.read_text()))
            staged = stage_plugin_runtime_artifacts(
                app_home=cls.home,
                plugin_id=manifest.id,
                source_root=source,
                artifact_paths=manifest.runtime_artifacts,
            )
            install_and_activate(
                app_home=cls.home,
                source_root=cls.roots[0],
                manifest_path=path,
                manifest=manifest,
                runtime_artifact_revision=staged.runtime_artifact_revision,
            )
        cls.runtime = load_plugin_runtime_providers(home=cls.home, plugin_source_roots=cls.roots)
        cls.addClassCleanup(cls.runtime.close)
        if not cls.runtime.authorization_profiles:
            raise AssertionError("fixture profile did not activate")
        cls.template = cls.root / "pristine.sqlite3"
        shutil.copyfile(database_path(cls.home), cls.template)

    def setUp(self):
        self.runtime.close()
        shutil.copyfile(self.template, database_path(self.home))
        self.runtime = load_plugin_runtime_providers(home=self.home, plugin_source_roots=self.roots)
        with runtime_result_handoff(self.runtime, owned=True):
            self.storage_provider = self.runtime._publication_metadata.storage_provider
            self.connection = self.new_connection()
        self.commands = self.commands_for(self.runtime)
        self.body = {
            "connection_id": self.connection.connection_id,
            "public_name": "Disposable OAuth source",
            "endpoint_setting_field": "endpoint",
            "authentication_class": "oauth_bearer",
            "idempotency_key": str(uuid4()),
            "command_origin": "local.cli",
        }

    def commands_for(self, runtime, *, owner=None):
        if owner is None:
            with runtime_result_handoff(runtime, owned=True):
                mounted = mount_plugin_runtime(
                    home=self.home, loading_result=runtime, source_roots=self.roots
                )
            self.addCleanup(lambda: asyncio.run(mounted.stop()))
        else:
            mounted = self.enterContext(
                borrowed_mount(
                    owner, home=self.home, loading_result=runtime, source_roots=self.roots
                )
            )
        asyncio.run(mounted.start())
        return CustomRemoteSourceCommands(
            storage_provider=runtime._publication_metadata.storage_provider,
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=mounted,
        )

    def new_connection(self, endpoint="https://mcp.example/mcp"):
        return create_connection(
            storage_provider=self.storage_provider,
            home=self.home,
            plugin_source_roots=self.roots,
            connection_type_id="ai.branespace.integration.mcp.oauth",
            display_name="Disposable OAuth connection",
            settings={"endpoint": endpoint},
            secret_refs={},
            command_origin="local.cli",
        )

    def _source_http(self, storage_provider, commands):
        from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tools import (
            AppFunctionToolPresetEndpoint,
        )
        from tests.integration.extensions.mcp_gateway.commands.test_http_client_selection import (
            RemoteClientHttpTests,
        )

        profiles = AppFunctionToolPresetEndpoint(
            storage_provider=storage_provider,
            app_home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=commands._mounted,
        )
        self.addCleanup(profiles.close)
        return RemoteClientHttpTests.http(self, profiles)

    def test_activation_without_runtime_reload_refuses_then_same_request_recovers(self):
        lifecycle = dict(
            home=self.home, plugin_id=OAUTH_STEWARD_PLUGIN_ID, command_origin="local.cli"
        )
        disable_plugin(**lifecycle)
        stale = self.enterContext(
            load_plugin_runtime_providers(home=self.home, plugin_source_roots=self.roots)
        )
        enable_plugin(**lifecycle)
        activate_plugin(**lifecycle, plugin_source_roots=self.roots)

        def http(runtime):
            commands = self.commands_for(runtime, owner=runtime)
            return self._source_http(runtime._publication_metadata.storage_provider, commands)

        body = {key: value for key, value in self.body.items() if key != "command_origin"}
        before = last_event_sequence(self.home)
        with patch("socket.getaddrinfo", side_effect=AssertionError("local setup did DNS")):
            refused = http(stale).post("/api/v1/agent-tool-remote-sources", json=body)
            self.assertEqual(refused.status_code, 409, refused.text)
            self.assertEqual(refused.json(), {"detail": "remote_source_oauth_runtime_unavailable"})
            self.assertEqual(refused.headers["cache-control"], "no-store")
            self.assertEqual(last_event_sequence(self.home), before)

            current = self.enterContext(
                load_plugin_runtime_providers(home=self.home, plugin_source_roots=self.roots)
            )
            client = http(current)
            saved = client.post("/api/v1/agent-tool-remote-sources", json=body)
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertEqual(saved.json()["source"]["connection_id"], self.connection.connection_id)
            self.assertEqual(last_event_sequence(self.home), before + 1)
            repeated = client.post("/api/v1/agent-tool-remote-sources", json=body)
            self.assertEqual(repeated.status_code, 200, repeated.text)
            self.assertTrue(repeated.json()["duplicate"])
            self.assertEqual(repeated.json()["source"], saved.json()["source"])
            self.assertEqual(last_event_sequence(self.home), before + 1)

    def registration_command(self):
        source = self.commands.create(**self.body).source
        commands = OAuthClientRegistrationCommands(
            storage_provider=self.storage_provider,
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.commands._mounted,
            core_port=8765,
        )
        arguments = {
            "source_id": source.source_brane_id,
            "expected_source_revision": source.revision,
            "fields": {
                "issuer": "https://issuer.example",
                "protected_resource": "https://mcp.example/mcp",
                "client_id": "disposable-public-client",
                "client_class": "public",
                "token_endpoint_auth_method": "none",
                "default_scopes": ["read"],
                "allowed_scopes": ["read"],
                "client_secret_requirement": None,
            },
        }
        return commands, source, arguments

    @staticmethod
    def review_patch(**kwargs):
        return patch(
            "branespace.app.services.governance.authorizations.registration.clients.review_oauth_client_registration",
            **kwargs,
        )

    def _registration(self, registration_id):
        return inspect_oauth_client_registration(
            storage_provider=self.storage_provider, home=self.home, registration_id=registration_id
        )

    def test_registration_catalog_race_keeps_only_the_reviewed_winning_publication(self):
        commands, _, arguments = self.registration_command()
        before = last_event_sequence(self.home)
        winner = []

        def race(**_kwargs):
            with self.review_patch(return_value=True):
                winner.append(commands.register_from_controlling_terminal(**arguments))
            return True

        with self.review_patch(side_effect=race), self.assertRaises(ClientRegistrationUnavailable):
            commands.register_from_controlling_terminal(**arguments)
        self.assertEqual(last_event_sequence(self.home), before + 1)
        self.assertEqual(self._registration(winner[0].payload["registration_id"]), winner[0])

    def test_unconfirmed_registration_readback_is_unknown_without_automatic_republication(self):
        commands, _, arguments = self.registration_command()
        before = last_event_sequence(self.home)
        with (
            self.review_patch(return_value=True),
            patch(
                "branespace.app.services.governance.authorizations.registration.clients.inspect_oauth_client_registration",
                side_effect=RuntimeError("private_read_failure"),
            ),
            self.assertRaises(ClientRegistrationOutcomeUnknown) as raised,
        ):
            commands.register_from_controlling_terminal(**arguments)
        self.assertEqual(last_event_sequence(self.home), before + 1)
        self.assertIsNotNone(self._registration(raised.exception.registration_id))

    def test_registration_requires_the_real_controlling_terminal_and_has_no_boolean_cli_flag(self):
        commands, _, arguments = self.registration_command()
        before = last_event_sequence(self.home)
        with (
            patch(
                "branespace.app.runtime.oauth.registration_terminal.open_local_computer_execution_controlling_terminal",
                side_effect=RuntimeError("terminal unavailable"),
            ),
            self.assertRaises(ClientRegistrationUnavailable),
        ):
            commands.register_from_controlling_terminal(**arguments)
        from branespace.app.cli.main import build_parser

        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            build_parser().parse_args(
                [
                    "connections",
                    "oauth-client-registrations",
                    "register",
                    "--source",
                    arguments["source_id"],
                    "--expected-source-revision",
                    "1",
                    "--issuer-constraint",
                    "https://issuer.example",
                    "--resource-constraint",
                    "https://mcp.example/mcp",
                    "--client-id",
                    "disposable",
                    "--client-class",
                    "public",
                    "--client-auth",
                    "none",
                    "--yes",
                ]
            )
        self.assertEqual(last_event_sequence(self.home), before)

    def test_missing_or_stale_runtime_profile_cannot_reserve_or_publish_a_source(self):
        before = last_event_sequence(self.home)
        facet = self.runtime.authorization_profiles[0]
        candidates = (
            replace(self.runtime, authorization_profiles=()),
            replace(self.runtime, source_error_count=1),
            replace(
                self.runtime,
                authorization_profiles=(
                    replace(facet, runtime_artifact_revision="sha256:" + "2" * 64),
                ),
            ),
        )
        for runtime in candidates:
            with (
                self.subTest(runtime=runtime.source_error_count),
                self.assertRaises(CustomRemoteSourceCommandError),
            ):
                self.commands_for(runtime, owner=self.runtime).create(**self.body)
        self.assertEqual(last_event_sequence(self.home), before)
        self.assertFalse(self.commands.create(**self.body).duplicate)

    def disable_steward(self):
        disable_plugin(
            home=self.home,
            plugin_id=OAUTH_STEWARD_PLUGIN_ID,
            command_origin="local.cli",
            plugin_source_roots=self.roots,
        )

    def test_noncanonical_endpoint_wrong_field_and_wrong_origin_publish_nothing(self):
        connection = self.new_connection("https://MCP.example/mcp")
        before = last_event_sequence(self.home)
        for changes in (
            {"connection_id": connection.connection_id},
            {"endpoint_setting_field": "client_secret"},
            {"command_origin": "model"},
        ):
            with (
                self.subTest(fields=tuple(changes)),
                self.assertRaises(CustomRemoteSourceCommandError),
            ):
                self.commands.create(**(self.body | changes))
        self.assertEqual(last_event_sequence(self.home), before)

    def test_cli_creates_lists_updates_and_disables_the_same_canonical_source(self):
        def cli(action, *options):
            output, errors = io.StringIO(), io.StringIO()
            with (
                redirect_stdout(output),
                redirect_stderr(errors),
                patch("socket.getaddrinfo", side_effect=AssertionError("CLI source setup did DNS")),
            ):
                code = main(
                    [
                        "agent-tools",
                        "remote-sources",
                        action,
                        "--home",
                        str(self.home),
                        "--plugin-source-root",
                        str(self.roots[0]),
                        *options,
                    ]
                )
            self.assertEqual(code, 0, errors.getvalue())
            return json.loads(output.getvalue())

        fields = (
            "--connection",
            self.connection.connection_id,
            "--display-name",
            "CLI OAuth source",
            "--authentication",
            "oauth_bearer",
        )
        key = str(uuid4())
        created = cli("create", *fields, "--idempotency-key", key)
        identity = created["source"]["source_id"]
        self.assertFalse(created["duplicate"])
        self.assertTrue(cli("create", *fields, "--idempotency-key", key)["duplicate"])
        self.assertIn(identity, {item["source_id"] for item in cli("list")["sources"]})
        updated = cli("update", identity, "--expected-source-revision", "1", *fields)
        self.assertEqual(updated["source"]["revision"], 2)
        disabled = cli("disable", identity, "--expected-source-revision", "2")
        self.assertEqual(disabled["source"]["state"], "disabled")
        deleted = cli("delete", identity, "--expected-source-revision", "3")
        self.assertEqual(deleted["source"]["state"], "deleted")

    def selection_setup(self):
        registration_commands, source, arguments = self.registration_command()
        with self.review_patch(return_value=True):
            registration = registration_commands.register_from_controlling_terminal(**arguments)
        commands = _selection_commands(self, core_port=8765)
        return commands, source, registration, registration_commands, arguments

    @staticmethod
    def selection_patch(**kwargs):
        return patch(
            "branespace.app.services.governance.authorizations.registration.selections.select_oauth_client_registration",
            **kwargs,
        )

    def test_cli_selects_exact_fresh_option_and_inspects_durable_choice(self):
        _, source, registration, _, _ = self.selection_setup()
        before = last_event_sequence(self.home)
        output, errors = io.StringIO(), io.StringIO()
        with (
            self.selection_patch(
                side_effect=lambda *, snapshot: snapshot["options"][0]["option_id"]
            ) as chooser,
            redirect_stdout(output),
            redirect_stderr(errors),
            patch("socket.getaddrinfo", side_effect=AssertionError("selection did DNS")),
        ):
            code = main(
                [
                    "connections",
                    "oauth-client-selections",
                    "select",
                    "--home",
                    str(self.home),
                    "--plugin-source-root",
                    str(self.roots[0]),
                    "--source",
                    source.source_brane_id,
                    "--expected-source-revision",
                    "1",
                ]
            )
        self.assertEqual(code, 0, errors.getvalue())
        rendered = json.loads(output.getvalue())
        selected = inspect_oauth_registration_selection(
            storage_provider=self.storage_provider,
            home=self.home,
            selection_id=rendered["selection"]["selection_id"],
        )
        snapshot = chooser.call_args.kwargs["snapshot"]
        self.assertEqual(
            selected.payload["registration_id"], registration.payload["registration_id"]
        )
        self.assertEqual(selected.payload["registration_record_digest"], registration.digest)
        self.assertEqual(
            selected.payload["consumer_binding"]["remote_source_binding"], source.binding.payload
        )
        self.assertEqual(
            selected.payload["options_snapshot_digest"],
            value_digest("connection.authorization.oauth.client_registration_options.v1", snapshot),
        )
        self.assertEqual(selected.payload["option_id"], snapshot["options"][0]["option_id"])
        self.assertEqual(len(snapshot["options"]), 1)
        self.assertEqual(last_event_sequence(self.home), before + 1)
        output = io.StringIO()
        with redirect_stdout(output):
            code = main(
                [
                    "connections",
                    "oauth-client-selections",
                    "show",
                    selected.payload["selection_id"],
                    "--home",
                    str(self.home),
                ]
            )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue()), rendered)

    def test_selection_requires_native_presenter_and_current_canonical_profile(self):
        commands, source, _, _, _ = self.selection_setup()
        before = last_event_sequence(self.home)
        with (
            patch(
                "branespace.app.runtime.oauth.registration_terminal.open_local_computer_execution_controlling_terminal",
                side_effect=RuntimeError("no native terminal"),
            ),
            self.assertRaises(ClientSelectionUnavailable),
        ):
            _select_first_revision(commands, source)
        self.assertEqual(last_event_sequence(self.home), before)
        self.disable_steward()
        before = last_event_sequence(self.home)
        with self.selection_patch() as chooser, self.assertRaises(ClientSelectionUnavailable):
            _select_first_revision(commands, source)
        chooser.assert_not_called()
        self.assertEqual(last_event_sequence(self.home), before)
