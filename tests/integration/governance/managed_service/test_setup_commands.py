"""Real captain CLI owners and native namespace fences; no provider effect runs."""

import io
import json
import os
import tempfile
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from branespace.app.cli.main import main
from branespace.app.runtime.managed_service.administration import ManagedOperatorStorage
from branespace.app.runtime.managed_service.composition import ManagedOperatorComposition
from branespace.app.services.agents.runs.managed.runtime_contracts import (
    load_managed_runtime_contracts,
)
from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.governance.managed_service.test_membership_commands import (
    MembershipCommandContract,
)
from tests.integration.substrate.runtime import test_managed_namespace as native
from tests.support.plugins.catalog import CORE_PLUGIN_SOURCE_ROOT

ENGINE = "ai.branespace.core.agentic_engine"
MODEL = "ai.branespace.provider.openai"


class SetupCommandContract:
    def setUp(self):
        MembershipCommandContract.setUp(self)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        from branespace.bootstrap.home.paths import ensure_home

        self.home = ensure_home(Path(temporary.name) / "captain")
        self.roots = (CORE_PLUGIN_SOURCE_ROOT, Path(os.environ["BRANESPACE_TEST_ENGINE_ROOT"]))
        self.wrong_provider = False

    @contextmanager
    def selected_operator(self, **_options):
        operator = self.fixture.namespace.operator_admission()
        try:
            yield ManagedOperatorComposition(
                self.fixture.foreign_provider
                if self.wrong_provider
                else self.fixture.operator_provider,
                operator,
                "https://core.example.test",
                self.policy,
            )
        finally:
            operator.close()

    def setup_command(self, group, action, *options, expected=0, structured_failure=False):
        output, error = io.StringIO(), io.StringIO()
        arguments = [
            "managed-service",
            group,
            action,
            "--home",
            str(self.home),
            "--configuration",
            "/private/tmp/non-secret-setup-fixture.json",
            *options,
        ]
        if group in {"plugin", "model-authority"}:
            for root in self.roots:
                arguments.extend(("--plugin-source-root", str(root)))
        with (
            patch(
                "branespace.app.runtime.managed_service.composition.open_managed_operator",
                self.selected_operator,
            ),
            redirect_stdout(output),
            redirect_stderr(error),
        ):
            result = main(arguments)
        self.assertEqual(result, expected, error.getvalue())
        if expected and not structured_failure:
            self.assertEqual(output.getvalue(), "")
            return error.getvalue()
        self.assertEqual(error.getvalue(), "")
        return json.loads(output.getvalue())

    def activate(self, plugin):
        for action in ("install", "enable", "activate"):
            value = self.setup_command("plugin", action, plugin)
        self.assertTrue(value["activated"])

    def preset_options(self, label="Captain model-only"):
        return (
            "--display-name",
            label,
            "--agent-provider-id",
            ENGINE + ".agent_run",
            "--agent-provider-plugin-id",
            ENGINE,
            "--model-provider-id",
            MODEL + ".default",
            "--model-provider-plugin-id",
            MODEL,
            "--model-id",
            "gpt-5.6",
        )

    def authority(self, action):
        return self.setup_command(
            "model-authority",
            action,
            "--caller-plugin-id",
            ENGINE,
            "--provider-id",
            MODEL + ".default",
            "--model-id",
            "gpt-5.6",
        )

    def test_actual_cli_plugin_preset_grant_configuration_loads_registered_contracts(self):
        self.activate(ENGINE)
        self.activate(MODEL)
        plugin_list = self.setup_command("plugin", "list")
        self.assertEqual(plugin_list["lifecycle_record_count"], 2)
        preset = self.setup_command("preset", "create", *self.preset_options())["preset"]
        self.assertEqual(self.setup_command("preset", "list")["presets"][0], preset)
        changed = self.setup_command(
            "preset",
            "replace",
            preset["preset_id"],
            "--expected-revision",
            preset["revision"],
            *self.preset_options("Replacement"),
        )["preset"]
        self.assertNotEqual(changed["revision"], preset["revision"])
        granted = self.authority("grant")
        self.assertEqual(granted["status"], "active")
        self.assertEqual(
            self.authority("inspect")["authority_scope_digest"], granted["authority_scope_digest"]
        )
        self.assertEqual(self.authority("revoke")["status"], "revoked")
        self.assertEqual(self.authority("grant")["status"], "active")
        with self.selected_operator() as selected:
            storage = ManagedOperatorStorage(selected.storage, selected.namespace)
            contracts = load_managed_runtime_contracts(
                home=self.home,
                storage_provider=storage,
                plugin_source_roots=self.roots,
                agent_provider_id=ENGINE + ".agent_run",
                model_provider_id=MODEL + ".default",
                model_id="gpt-5.6",
            )
            self.assertEqual(contracts.facts.agent_provider_plugin_id, ENGINE)
            self.assertFalse(hasattr(contracts.facts, "agent_handler"))
        self.setup_command(
            "preset", "delete", changed["preset_id"], "--expected-revision", changed["revision"]
        )
        self.assertEqual(self.setup_command("preset", "list")["presets"], [])
        self.setup_command("plugin", "disable", MODEL)
        self.assertFalse((self.home / "data/branespace.db").exists())

    def test_both_transaction_entrypoints_recheck_drain_after_session_admission(self):
        with self.selected_operator() as selected:
            provider = ManagedOperatorStorage(selected.storage, selected.namespace)
            with provider.session() as session:
                self.fixture.namespace.drain()
                for transaction in (session.transaction, session.transactions.transaction):
                    with self.assertRaises(NamespaceAdmissionError), transaction():
                        self.fail("Mutation entered after the namespace drained.")
                with self.assertRaises(NamespaceAdmissionError), session.read_snapshot():
                    self.fail("Snapshot disclosed after the namespace drained.")
        self.setup_command("plugin", "install", MODEL, expected=1)
        self.assertFalse((self.home / "data/branespace.db").exists())

    def test_drain_between_admission_and_native_writer_never_enters_body(self):
        with self.selected_operator() as selected:
            original = selected.namespace.admission

            @contextmanager
            def admitted_then_drained(session):
                with original(session):
                    self.fixture.namespace.drain()
                    yield

            selected.namespace.admission = admitted_then_drained
            provider = ManagedOperatorStorage(selected.storage, selected.namespace)
            with provider.session() as session:
                self.assertIs(session.transactions, session)
                with self.assertRaises(NamespaceAdmissionError), session.transactions.transaction():
                    self.fail("Writer entered using a permit issued before drain.")

    def test_known_activation_failure_returns_nonzero_with_exact_result(self):
        from branespace.app.services.extensions.management.lifecycle.commands import (
            PluginRuntimeArtifactError,
        )

        self.setup_command("plugin", "install", MODEL)
        self.setup_command("plugin", "enable", MODEL)
        with patch(
            "branespace.app.services.extensions.management.lifecycle.commands.stage_plugin_runtime_artifacts",
            side_effect=PluginRuntimeArtifactError("Synthetic artifact staging failure"),
        ):
            result = self.setup_command(
                "plugin", "activate", MODEL, expected=1, structured_failure=True
            )
        self.assertFalse(result["activated"])
        self.assertIsNotNone(result["failure_code"])

    def test_foreign_namespace_provider_cannot_configure_or_read(self):
        self.wrong_provider = True
        self.setup_command("plugin", "install", MODEL, expected=1)
        self.setup_command("plugin", "list", expected=1)
        self.assertFalse((self.home / "data/branespace.db").exists())

    def test_real_commit_lost_ack_is_not_reported_as_failure_or_replayed(self):
        with self.fixture.operator_provider.session() as session:
            manager = type(session.transactions)
        original = manager.transaction

        @contextmanager
        def lose_ack(instance):
            with original(instance) as scope:
                yield scope
            raise TransactionCommitOutcomeUnknownError("Synthetic lost commit acknowledgement")

        with patch.object(manager, "transaction", lose_ack):
            result = self.setup_command("plugin", "install", MODEL, expected=1)
        self.assertIn("outcome is unconfirmed", result)
        self.assertNotIn("failed", result)
        self.assertEqual(self.setup_command("plugin", "list")["lifecycle_record_count"], 1)
        with (
            self.fixture.operator_provider.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            installed = session.events.list_events_by_type(event_types=("kernel.plugin.installed",))
            self.assertEqual(len(installed), 1)


@unittest.skipUnless(os.environ.get("BRANESPACE_TEST_ENGINE_ROOT"), "real Engine source required")
class SQLiteSetupCommandTests(SetupCommandContract, unittest.TestCase):
    fixture_type = native.SQLiteManagedNamespaceTests


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_ENGINE_ROOT")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"),
    "real Engine and disposable PostgreSQL required",
)
class PostgreSQLSetupCommandTests(SetupCommandContract, unittest.TestCase):
    fixture_type = native.PostgreSQLManagedNamespaceTests


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_ROOT")
    and os.environ.get("BRANESPACE_TEST_ENGINE_ROOT"),
    "disposable TLS PostgreSQL and real Engine source are required",
)
class SelectedPostgreSQLCaptainSetupTests(unittest.TestCase):
    """The full selected bootstrap/CLI/factory path; no patched selection."""

    from tests.integration.substrate.runtime.test_managed_storage_bootstrap import (
        ManagedStorageBootstrapTests as _Fixture,
    )

    setUp = _Fixture.setUp
    _cleanup = _Fixture._cleanup
    cli = _Fixture.cli
    python = _Fixture.python

    def command(self, group, action, *options):
        import subprocess
        import sys

        arguments = [
            sys.executable,
            "-B",
            "-m",
            "branespace",
            "managed-service",
            group,
            action,
            "--home",
            str(self.home),
            "--configuration",
            str(self.service_file),
            *options,
        ]
        if group in {"plugin", "model-authority"}:
            for root in self.roots:
                arguments.extend(("--plugin-source-root", str(root)))
        result = subprocess.run(
            arguments, cwd=self.source, env=self.env, capture_output=True, text=True, timeout=30
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for secret in (self.env["BRANESPACE_BOOT_OPERATOR"], self.env["BRANESPACE_BOOT_RUNTIME"]):
            self.assertNotIn(secret, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_blank_selected_tls_core_is_configured_only_through_captain_cli(self):
        from tests.integration.governance.managed_access.test_native_tls import _certificate

        self.cli("init")
        certificate, key = _certificate(self.root)
        self.service_file = self.root / "service.json"
        self.roots = (CORE_PLUGIN_SOURCE_ROOT, Path(os.environ["BRANESPACE_TEST_ENGINE_ROOT"]))
        configuration = {
            "schema_id": "branespace.managed_service.v1",
            "profile": "managed-core.model-only.v1",
            "public_origin": "https://127.0.0.1:9443",
            "bind_host": "127.0.0.1",
            "bind_port": 9443,
            "certificate_file": str(certificate),
            "private_key_file": str(key),
            "issuer": {
                "context_id": "company",
                "issuer": "https://id.example.test",
                "discovery_url": "https://id.example.test/.well-known/openid-configuration",
                "client_id": "branespace-native",
                "redirect_uri": "http://127.0.0.1:49152/callback",
                "signing_algorithm": "ES256",
                "resource": "https://127.0.0.1:9443/api",
            },
            "execution": {
                "agent_provider_id": ENGINE + ".agent_run",
                "model_provider_id": MODEL + ".default",
                "model_id": "gpt-5.6",
            },
        }
        self.service_file.write_text(json.dumps(configuration))
        self.service_file.chmod(0o600)
        key.chmod(0o600)
        for plugin in (ENGINE, MODEL):
            for action in ("install", "enable", "activate"):
                result = self.command("plugin", action, plugin)
            self.assertTrue(result["activated"], result)
        preset = self.command("preset", "create", *SetupCommandContract.preset_options(self))[
            "preset"
        ]
        self.assertEqual(self.command("preset", "list")["presets"][0], preset)
        grant = self.command(
            "model-authority",
            "grant",
            "--caller-plugin-id",
            ENGINE,
            "--provider-id",
            MODEL + ".default",
            "--model-id",
            "gpt-5.6",
        )
        self.assertEqual(grant["status"], "active")
        self.env["BRANESPACE_CAPTAIN_SOURCE_ROOTS"] = os.pathsep.join(
            str(root) for root in self.roots
        )
        proof = self.python("""
import os,sys
from pathlib import Path
from branespace.app.runtime.managed_service.composition import compose_managed_service
home=Path(sys.argv[1])
roots=tuple(Path(root) for root in os.environ["BRANESPACE_CAPTAIN_SOURCE_ROOTS"].split(os.pathsep))
with compose_managed_service(home=home, configuration_file=home.parent/"service.json",
    plugin_source_roots=roots) as (app, config):
    contracts=app.state.managed_endpoint._contracts
    assert contracts.facts.agent_provider_plugin_id == "ai.branespace.core.agentic_engine"
    assert contracts.facts.model_provider_plugin_id == "ai.branespace.provider.openai"
    assert not hasattr(contracts.facts, "model_handler")
    assert app.state.managed_execution_endpoint is not None
    print("registered model-only service composed")
""")
        self.assertIn("registered model-only service composed", proof.stdout)
        self.assertFalse((self.home / "data/branespace.db").exists())
