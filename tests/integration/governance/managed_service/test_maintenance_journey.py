"""Actual ID, HTTPS clients and captain CLI across native maintenance and recovery."""

from __future__ import annotations

import asyncio
import io
import json
import os
import shutil
import signal
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx2

from branespace.app.cli.commands.common.managed_contexts import read_managed_configuration
from branespace.app.runtime.managed.client import ManagedClientError, ManagedMetadataClient
from branespace.app.services.governance.identity.contexts import service_configuration
from branespace.bootstrap.storage.files import read_bindings
from branespace.data_layer.postgresql.database.connection import open_connection
from tests.integration.governance.managed_service.native_rehearsal import _browser
from tests.integration.governance.managed_service.selected_fixture import (
    SelectedManagedFixture,
    _ports,
)

_REQUIRED = (
    "BRANESPACE_TEST_POSTGRES_TLS_ROOT",
    "BRANESPACE_TEST_POSTGRES_TLS_PORT",
    "BRANESPACE_ID_SOURCE_ROOT",
    "BRANESPACE_TEST_ENGINE_ROOT",
)


@unittest.skipUnless(
    all(os.environ.get(name) for name in _REQUIRED),
    "requires explicit disposable TLS PostgreSQL, ID and Engine sources",
)
class ManagedMaintenanceJourneyTests(unittest.TestCase):
    def setUp(self):
        self.fixture = SelectedManagedFixture().start()
        self.addCleanup(self.fixture.close)
        self.addCleanup(self._retain_diagnostics)
        self.completed_stages = []

    def _retain_diagnostics(self):
        target = os.environ.get("BRANESPACE_MANAGED_JOURNEY_EVIDENCE")
        if not target:
            return
        directory = Path(target)
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        for source in self.fixture.root.glob("*.log"):
            destination = directory / source.name
            shutil.copyfile(source, destination)
            destination.chmod(0o600)
        (directory / "stages.json").write_text(json.dumps(self.completed_stages) + "\n")

    def stage(self, value):
        self.completed_stages.append(value)
        print("Managed maintenance: " + value, flush=True)

    def captain(self, arguments, *, expected=0, source=None, configuration=None):
        fixture = self.fixture
        command = fixture._arguments(arguments)
        if configuration is not None:
            command[command.index("--configuration") + 1] = str(configuration)
        result = subprocess.run(
            command,
            cwd=source or fixture.source,
            env=fixture.env,
            capture_output=True,
            text=True,
            timeout=45,
        )
        diagnostic = fixture.root / f"journey-command-{uuid4().hex}.log"
        diagnostic.write_text(result.stdout + result.stderr)
        diagnostic.chmod(0o600)
        self.assertEqual(
            result.returncode, expected, "Captain command failed; private log retained."
        )
        return json.loads(result.stdout) if expected == 0 else None

    def stop_service(self):
        process = self.fixture.service_process
        process.terminate()
        process.wait(timeout=15)
        self.assertIn(process.returncode, (0, -signal.SIGTERM))

    def restore_command(self, arguments):
        # Substitute only the utility process transport. The captain command,
        # selected adapter, native archive and history admission remain real.
        from branespace.app.cli.main import main
        from branespace.data_layer.postgresql.runtime.restoration import (
            PostgreSQLManagedStorageRestoration,
        )
        from tests.integration.substrate.restore.native.native_tools_fixture import (
            DockerPostgreSQLTools,
        )

        fixture = self.fixture
        tools = DockerPostgreSQLTools(
            fixture.operator, container=os.environ["BRANESPACE_TEST_POSTGRES_TLS_CONTAINER"]
        )
        output, errors = io.StringIO(), io.StringIO()
        with (
            patch.dict(os.environ, fixture.env),
            patch.object(PostgreSQLManagedStorageRestoration, "_tools", return_value=tools),
            redirect_stdout(output),
            redirect_stderr(errors),
        ):
            code = main(
                [
                    "managed-service",
                    *map(str, arguments),
                    "--home",
                    str(fixture.home),
                    "--configuration",
                    str(fixture.service_file),
                ]
            )
        self.assertEqual(code, 0, errors.getvalue())
        return json.loads(output.getvalue())

    @unittest.skipUnless(
        os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_CONTAINER"),
        "requires explicit disposable native-utility container",
    )
    def test_registered_service_restarts_after_anchor_enrollment_and_history_restore(self):
        asyncio.run(self._registered_service_restarts_after_restore())

    async def _registered_service_restarts_after_restore(self):
        fixture = self.fixture
        client = await self.authenticate(0)
        created = await client.create_conversation(idempotency_key=str(uuid4()))
        original_history = fixture.deployment["history_id"]
        self.captain(["drain"])
        self.stop_service()
        self.restore_command(
            [
                "backup",
                "create",
                "--directory",
                fixture.root.resolve() / "backup",
                "--admission-directory",
                fixture.root.resolve() / "anchor",
                "--native-tool-directory",
                "/disposable-container-transport",
            ]
        )
        self.captain(["resume"])
        fixture._start_service()
        self.assertEqual(fixture.deployment["history_id"], original_history)
        self.assertEqual(
            await client.get_conversation(created.conversation.conversation_id),
            created.conversation,
        )
        self.stage("registered service restarted after anchor enrollment")
        self.captain(["drain"])
        self.stop_service()
        intent = self.restore_command(
            [
                "restore",
                "prepare",
                "--backup-directory",
                fixture.root.resolve() / "backup",
                "--safety-directory",
                fixture.root.resolve() / "safety",
                "--native-tool-directory",
                "/disposable-container-transport",
            ]
        )
        restored = self.restore_command(
            [
                "restore",
                "apply",
                "--intent",
                intent["restore_id"],
                "--review-digest",
                intent["review_digest"],
                "--native-tool-directory",
                "/disposable-container-transport",
            ]
        )
        self.assertEqual(restored["phase"], "settled")
        fixture._start_service()
        self.assertNotEqual(fixture.deployment["history_id"], original_history)
        self.assertEqual(fixture.deployment["history_id"], restored["new_history_id"])
        with self.assertRaises(ManagedClientError):
            await client.profile()
        for path in fixture.context_files:
            value = json.loads(path.read_text())
            value["history_id"] = restored["new_history_id"]
            path.write_text(json.dumps(value))
        current = await self.authenticate(0)
        await self.denied(current.profile(), "membership_required")
        self.stage("registered service restarted with restored authority still denied")
        authority = [
            "--caller-plugin-id",
            fixture.engine_plugin,
            "--provider-id",
            fixture.model_provider,
            "--model-id",
            fixture.model_id,
        ]
        self.captain(["model-authority", "revoke", *authority])
        renewed = self.captain(["model-authority", "grant", *authority])
        self.assertEqual(renewed["status"], "active")
        self.stage("captain explicitly reconfirmed restored model authority")

    def duplicate_service(self):
        fixture = self.fixture
        configuration = json.loads(fixture.service_file.read_text())
        port = _ports(1)[0]
        configuration["bind_port"] = port
        configuration["public_origin"] = f"https://127.0.0.1:{port}"
        configuration["issuer"]["resource"] = configuration["public_origin"] + "/api"
        path = fixture.root / "duplicate-service.json"
        path.write_text(json.dumps(configuration))
        path.chmod(0o600)
        # A distinct available listener ensures port occupation cannot satisfy
        # the namespace-exclusion assertion accidentally.
        self.captain(["serve"], expected=1, configuration=path)

    def raw(self, client, method, path, *, contract, execution=False):
        configuration = client.configuration
        headers = {
            "Authorization": "Bearer " + "x" * 84 if execution else client._authorization(),
            "Branespace-Store": configuration.store_id,
            "Branespace-History": configuration.history_id,
            "Branespace-Contract": contract,
        }
        kwargs = {}
        if method == "POST":
            headers["Idempotency-Key"] = "compatibility-" + str(uuid4())
            kwargs["json"] = {}
        with httpx2.Client(verify=self.fixture.trust, trust_env=False, timeout=10) as transport:
            return transport.request(
                method,
                configuration.service_origin + "/api/managed/v1" + path,
                headers=headers,
                **kwargs,
            )

    async def authenticate(self, index):
        client = ManagedMetadataClient(
            service_configuration(read_managed_configuration(self.fixture.context_files[index]))
        )
        await asyncio.to_thread(
            client.authenticate,
            opener=_browser(client.configuration, self.fixture.identity["accounts"][index]),
        )
        return client

    async def denied(self, operation, code):
        with self.assertRaises(ManagedClientError) as error:
            await operation
        self.assertEqual(error.exception.code, code)

    async def incompatible(self, client, conversation_id):
        for contract in ("managed-conversations.v0", "managed-conversations.v999"):
            for method, path in (
                ("GET", f"/conversations/{conversation_id}"),
                ("POST", "/conversations"),
            ):
                response = await asyncio.to_thread(
                    self.raw, client, method, path, contract=contract
                )
                self.assertEqual(response.status_code, 426)
                self.assertEqual(response.json(), {"detail": "upgrade_required"})
                self.assertEqual(response.headers["cache-control"], "no-store")
        response = await asyncio.to_thread(
            self.raw,
            client,
            "POST",
            "/execution/turns",
            contract="managed-origin-execution.v999",
            execution=True,
        )
        self.assertEqual(response.status_code, 426)
        self.assertEqual(response.json(), {"detail": "upgrade_required"})

    def interrupt_upgrade(self):
        fixture = self.fixture
        # The real captain entrypoint executes the real native migrations. Kill
        # only this disposable process after their receipts commit, before the
        # provider admission and local binding can be published.
        script = """
import os, sys
from unittest.mock import patch
from branespace.app.cli.main import main
from branespace.data_layer.postgresql.database.migrations import run_forward_migrations
def interrupted(connection):
    run_forward_migrations(connection)
    os._exit(88)
with patch('branespace.data_layer.postgresql.runtime.provider_selection.run_forward_migrations', interrupted):
    raise SystemExit(main(['managed-service', 'maintain', '--home', sys.argv[1]]))
"""
        result = subprocess.run(
            [str(fixture.interpreter), "-B", "-c", script, str(fixture.home)],
            cwd=fixture.source,
            env=fixture.env,
            capture_output=True,
            timeout=45,
        )
        path = fixture.root / "interrupted-upgrade.log"
        path.write_bytes(result.stdout + result.stderr)
        path.chmod(0o600)
        self.assertEqual(result.returncode, 88, "Native interruption did not reach its boundary.")

    def native_state(self):
        with open_connection(self.fixture.operator) as connection:
            state = connection.execute(
                "SELECT phase, generation FROM managed_namespace_history ORDER BY revision DESC LIMIT 1"
            ).fetchone()
            receipts = connection.execute(
                "SELECT count(*) AS n FROM core_schema_migrations WHERE version='9999'"
            ).fetchone()["n"]
            markers = connection.execute(
                "SELECT count(*) AS n FROM managed_upgrade_probe"
            ).fetchone()["n"]
            admissions = connection.execute(
                "SELECT count(*) AS n FROM events WHERE event_type='kernel.storage.provider_admitted.v1'"
            ).fetchone()["n"]
        return state, receipts, markers, admissions

    def test_three_clients_survive_exact_repair_and_reject_incompatible_contracts(self):
        asyncio.run(self._three_clients_survive_exact_repair())

    async def _three_clients_survive_exact_repair(self):
        fixture = self.fixture
        before = read_bindings(fixture.home)[1]
        previous_source = fixture.root / "previous-source"
        shutil.copytree(
            fixture.source, previous_source, ignore=shutil.ignore_patterns("__pycache__")
        )
        clients = [await self.authenticate(index) for index in range(3)]
        conversations = [
            (await client.create_conversation(idempotency_key="before-maintenance")).conversation
            for client in clients
        ]
        self.assertEqual(len({item.conversation_id for item in conversations}), 3)
        await self.incompatible(clients[0], conversations[0].conversation_id)
        self.duplicate_service()
        self.assertIsNone(fixture.service_process.poll())
        self.assertEqual(await clients[0].list_conversations(), (conversations[0],))
        self.stage("three private clients; incompatible contracts and duplicate service denied")

        drained = self.captain(["drain"])
        self.assertEqual(drained["phase"], "draining")
        for client in clients:
            await self.denied(client.profile(), "unavailable")
            await self.denied(
                client.create_conversation(idempotency_key="drained-denial"), "unavailable"
            )
        renewed = await self.authenticate(0)
        await self.denied(renewed.profile(), "unavailable")
        self.stage("live service drained; ID remains usable; Core disclosure and mutation closed")
        self.stop_service()

        module = fixture.source / "branespace/__init__.py"
        module.write_text(module.read_text() + "\n# Disposable next service artifact.\n")
        migration = (
            fixture.source
            / "branespace/data_layer/postgresql/migrations/substrate/9999_managed_probe.sql"
        )
        migration.write_text(
            "CREATE TABLE managed_upgrade_probe (value TEXT NOT NULL);\n"
            "INSERT INTO managed_upgrade_probe VALUES ('one-native-upgrade');\n"
        )
        self.captain(["resume"], expected=1)
        self.interrupt_upgrade()
        self.assertEqual(read_bindings(fixture.home)[1], before)
        state, receipts, markers, admissions = self.native_state()
        self.assertEqual((state["phase"], receipts, markers, admissions), ("migrating", 1, 1, 0))
        self.captain(["serve"], expected=1)
        self.captain(["serve"], expected=1, source=previous_source)
        exact_target = module.read_bytes()
        try:
            module.write_bytes(exact_target + b"# Different unapproved recovery target.\n")
            self.captain(["maintain"], expected=1)
        finally:
            module.write_bytes(exact_target)
        self.stage(
            "committed DDL interruption retained; old service and wrong repair target denied"
        )

        maintained = self.captain(["maintain"])
        after = read_bindings(fixture.home)[1]
        self.assertEqual(after.identity, before.identity)
        self.assertEqual(after.selection_revision, before.selection_revision + 1)
        self.assertEqual(maintained["revision"], after.selection_revision)
        self.assertEqual(self.captain(["maintain"]), maintained)
        state, receipts, markers, admissions = self.native_state()
        self.assertEqual((state["phase"], receipts, markers, admissions), ("ready", 1, 1, 1))
        self.assertGreater(state["generation"], drained["generation"])
        self.captain(["serve"], expected=1, source=previous_source)
        fixture._start_service()
        self.stage("exact target recovered once; original identity retained; old binary denied")

        for index, client in enumerate(clients):
            self.assertEqual(await client.list_conversations(), (conversations[index],))
            for other in range(3):
                if index != other:
                    await self.denied(
                        client.get_conversation(conversations[other].conversation_id), "not_found"
                    )
            current = await self.authenticate(index)
            self.assertEqual(await current.profile(), await client.profile())
            self.assertEqual(
                await current.get_conversation(conversations[index].conversation_id),
                conversations[index],
            )
        await self.incompatible(clients[0], conversations[0].conversation_id)
        created = await clients[0].create_conversation(idempotency_key="after-maintenance")
        self.assertFalse(created.duplicate)
        await self.denied(
            clients[1].get_conversation(created.conversation.conversation_id), "not_found"
        )
        self.stage(
            "retained and newly signed-in v1 clients work; privacy and version denials preserved"
        )
