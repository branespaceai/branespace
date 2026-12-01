"""Local complete-inventory disconnect through the actual host entry and journal."""

import subprocess
import sys
import unittest
from unittest.mock import patch

from branespace.app.services.governance.authorizations.ceremony import discovery
from branespace.app.services.governance.authorizations.custody import (
    credentials as credential_custody,
)
from branespace.app.services.governance.authorizations.custody.pending import OAuthPrivateVault
from branespace.app.services.governance.authorizations.lifecycle.disconnect import (
    OAuthDisconnectUnavailable,
    disconnect_oauth_authorization,
)
from tests.integration.extensions.authorization.discovery.test_discovery_attempt import (
    OAuthDiscoveryScenario,
    PendingVault,
)
from tests.support.substrate.home import sqlite_storage_provider


class OAuthDisconnectImportTests(unittest.TestCase):
    def test_disconnect_and_connection_commands_load_in_either_order(self):
        disconnect = (
            "from branespace.app.services.governance.authorizations.lifecycle.disconnect "
            "import disconnect_oauth_authorization"
        )
        commands = "from branespace.app.services.governance.connections import delete_connection"
        for first, second in ((disconnect, commands), (commands, disconnect)):
            with self.subTest(first=first):
                result = subprocess.run(
                    [sys.executable, "-B", "-c", first + "\n" + second],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)


class OAuthDisconnectTests(OAuthDiscoveryScenario, unittest.TestCase):
    def test_connection_deletion_waits_for_proven_oauth_cleanup(self):
        from contextlib import closing

        from branespace.app.services.governance.connections.lifecycle.commands import (
            ConnectionCommandError,
            delete_connection,
        )
        from branespace.data_layer.sqlite.database.manager import (
            connect_existing_database,
            database_path,
        )
        from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore

        _, vault = self._exchange_case(
            {
                "access_token": "connection.deletion.fixture",
                "token_type": "Bearer",
                "expires_in": 3600,
            }
        )
        original, calls = vault.delete_secret, []

        def uncertain(ref):
            calls.append(ref)
            original(ref)
            raise RuntimeError("synthetic lost cleanup reply")

        with (
            patch.object(credential_custody, "default_secret_vault_registry", return_value=vault),
            patch.object(vault, "delete_secret", side_effect=uncertain),
        ):
            with self.assertRaises(ConnectionCommandError):
                delete_connection(
                    storage_provider=sqlite_storage_provider(self.home),
                    home=self.home,
                    connection_id=self.connection.connection_id,
                    command_origin="local.cli",
                )
            with closing(connect_existing_database(database_path(self.home))) as db:
                self.assertEqual(
                    SQLiteConnectionStore(db).get(self.connection.connection_id).status.value,
                    "active",
                )
            self.assertTrue(self.inspect().disconnect_requested)
            result = delete_connection(
                storage_provider=sqlite_storage_provider(self.home),
                home=self.home,
                connection_id=self.connection.connection_id,
                command_origin="local.cli",
            )
        self.assertEqual(result.status, "deleted")
        self.assertEqual(self.inspect().lifecycle.state, "disconnected")
        self.assertEqual(len(calls), 1)
        self.assertEqual(vault.values, {})

    def disconnect(self, vault):
        with patch.object(credential_custody, "default_secret_vault_registry", return_value=vault):
            return disconnect_oauth_authorization(
                storage_provider=sqlite_storage_provider(self.home),
                home=self.home,
                connection_id=self.connection.connection_id,
            )

    def test_uncertain_deletion_keeps_the_same_operation_and_proves_absence_on_resume(self):
        before, vault = self._exchange_case(
            {
                "access_token": "access.cleanup.uncertain.fixture",
                "token_type": "Bearer",
                "expires_in": 3600,
            }
        )
        original, calls = vault.delete_secret, []

        def uncertain(ref):
            calls.append(ref)
            original(ref)
            raise RuntimeError("synthetic lost local deletion reply")

        with patch.object(vault, "delete_secret", side_effect=uncertain):
            partial = self.disconnect(vault)
            result = self.disconnect(vault)
        self.assertTrue(partial.disconnect_requested)
        self.assertIsNone(partial.pointer)
        self.assertEqual(partial.operations[-1].state.stage, "disconnecting")
        self.assertIsNone(partial.disconnects[-1].proof)
        self.assertEqual(result.lifecycle.state, "disconnected")
        self.assertEqual(partial.operations[-1].record, result.operations[-1].record)
        self.assertEqual(result.lease.generation, before.lease.generation + 1)
        self.assertEqual(len(calls), 1)

    def test_pending_callback_is_closed_locally_before_the_new_disconnect_lease(self):
        source, *_ = self.selected()
        vault = PendingVault()
        with (
            self.presenter(),
            self.network(),
            patch.object(discovery, "review_oauth_ceremony", return_value=True),
            patch.object(
                discovery, "OAuthPrivateVault", side_effect=lambda: OAuthPrivateVault(vault)
            ),
            patch.object(discovery.webbrowser, "open", return_value=True),
            self.open_attempt(source) as attempt,
        ):
            attempt.read("protected_resource")
            attempt.read("authorization_server")
            attempt.approve_ceremony(allow_refresh=False)
            attempt.start_browser()
        self.assertEqual(self.inspect().operations[-1].state.stage, "pending_callback")
        with patch(
            "socket.getaddrinfo", side_effect=AssertionError("pending disconnect used network")
        ):
            result = self.disconnect(vault)
        self.assertEqual(result.lifecycle.state, "disconnected")
        self.assertEqual(result.operations[-2].state.outcome, "no_effect")
        self.assertEqual(vault.values, {})
        self.assertTrue(all(c.state.status == "proven_deleted" for c in result.custody))

    def test_disconnect_during_a_live_exchange_fences_publication_and_retains_its_returned_bundle(
        self,
    ):
        vault, requests = PendingVault(), []
        original = vault.store_secret

        def store(ref, value):
            if ".credential." in ref.name:
                pending = self.disconnect(vault)
                requests.append(pending)
                self.assertTrue(pending.disconnect_requested)
                self.assertEqual(pending.operations[-1].state.stage, "exchanging")
                self.assertIsNone(pending.disconnects[-1].retirement)
            original(ref, value)

        with patch.object(vault, "store_secret", side_effect=store):
            unknown, _ = self._exchange_case(
                {
                    "access_token": "access.disconnect.race.fixture",
                    "refresh_token": "refresh.disconnect.race.fixture",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                },
                vault=vault,
            )
        self.assertTrue(requests)
        self.assertEqual(unknown.lifecycle.state, "outcome_unknown")
        self.assertTrue(unknown.lease.unresolved)
        self.assertIsNone(unknown.pointer)
        self.assertEqual(len(vault.values), 2)
        result = self.disconnect(vault)
        self.assertEqual(result.lifecycle.state, "disconnected")
        self.assertEqual(result.operations[-2].state.outcome, "outcome_unknown")
        self.assertEqual(result.disconnects[-1].request, requests[0].disconnects[-1].request)
        self.assertEqual(vault.values, {})

    def test_disconnect_fences_use_before_deletion_and_proves_the_complete_inventory(self):
        _, vault = self._exchange_case(
            {
                "access_token": "access.disconnect.fixture",
                "refresh_token": "refresh.disconnect.fixture",
                "token_type": "Bearer",
                "expires_in": 3600,
            },
            allow_refresh=True,
        )
        before = self.inspect()
        connection_id = before.operations[0].record.payload["connection_id"]
        expected = (before.authorization_id, before.lifecycle.revision, before.lease.generation)
        for stale in (
            (expected[0], expected[1] - 1, expected[2]),
            (expected[0], expected[1], expected[2] - 1),
        ):
            with self.assertRaises(OAuthDisconnectUnavailable):
                disconnect_oauth_authorization(
                    storage_provider=sqlite_storage_provider(self.home),
                    home=self.home,
                    connection_id=connection_id,
                    expected_authorization=stale,
                )
            self.assertEqual(self.inspect(), before)
        deleted, original = [], vault.delete_secret

        def delete(ref):
            current = self.inspect()
            self.assertTrue(current.disconnect_requested)
            self.assertIsNone(current.pointer)
            self.assertIsNone(current.binding)
            self.assertEqual(current.operations[-1].state.stage, "disconnecting")
            self.assertEqual(current.lifecycle.state, "ready")
            self.assertTrue(
                all(
                    c.state.status in ("deletion_pending", "proven_deleted")
                    for c in current.custody
                )
            )
            deleted.append(ref)
            original(ref)

        with (
            patch.object(credential_custody, "default_secret_vault_registry", return_value=vault),
            patch.object(vault, "delete_secret", side_effect=delete),
            patch.object(
                vault, "read_secret", side_effect=AssertionError("disconnect read credential")
            ),
            patch("socket.getaddrinfo", side_effect=AssertionError("disconnect used network")),
        ):
            result = disconnect_oauth_authorization(
                storage_provider=sqlite_storage_provider(self.home),
                home=self.home,
                connection_id=connection_id,
                expected_authorization=expected,
            )
            again = disconnect_oauth_authorization(
                storage_provider=sqlite_storage_provider(self.home),
                home=self.home,
                connection_id=connection_id,
            )
            with self.assertRaises(OAuthDisconnectUnavailable):
                disconnect_oauth_authorization(
                    storage_provider=sqlite_storage_provider(self.home),
                    home=self.home,
                    connection_id=connection_id,
                    expected_authorization=expected,
                )
        self.assertEqual(result, again)
        self.assertEqual(result.lifecycle.state, "disconnected")
        self.assertFalse(result.disconnect_requested)
        self.assertIsNone(result.lease.operation_id)
        self.assertEqual(result.operations[-1].state.outcome, "succeeded")
        self.assertIsNotNone(result.disconnects[-1].proof)
        self.assertTrue(all(c.state.status == "proven_deleted" for c in result.custody))
        self.assertEqual(vault.values, {})
        self.assertEqual(len(deleted), 1)
        self.assertEqual(result.binding_revision, before.binding_revision + 1)
        self.assertEqual(result.pointer_revision, before.pointer_revision + 1)

    def test_disconnect_removes_superseded_generations_and_a_new_ceremony_uses_fresh_coordinates(
        self,
    ):
        initial, vault = self._exchange_case(
            {
                "access_token": "first.generation.fixture",
                "refresh_token": "first.refresh.fixture",
                "token_type": "Bearer",
                "expires_in": 3600,
            }
        )
        replaced, _ = self._exchange_case(
            {
                "access_token": "second.generation.fixture",
                "token_type": "Bearer",
                "expires_in": 3600,
            },
            vault=vault,
            source=self.exchange_source,
            replace_existing=True,
        )
        self.assertEqual(len(vault.values), 2)
        self.assertEqual(replaced.binding["generation"], initial.binding["generation"] + 1)
        self.assertIn("superseded_unretired", {c.state.status for c in replaced.custody})
        disconnected = self.disconnect(vault)
        self.assertEqual(disconnected.lifecycle.state, "disconnected")
        self.assertEqual(vault.values, {})
        self.assertEqual(len(disconnected.custody), len(replaced.custody))
        restored, _ = self._exchange_case(
            {
                "access_token": "third.generation.fixture",
                "token_type": "Bearer",
                "expires_in": 3600,
            },
            vault=vault,
            source=self.exchange_source,
            replace_existing=True,
        )
        self.assertEqual(restored.lifecycle.state, "ready")
        self.assertEqual(restored.binding["generation"], replaced.binding["generation"] + 1)
        self.assertGreater(restored.pointer_revision, disconnected.pointer_revision)
        self.assertEqual(len(vault.values), 1)


class LegacyToolCustodyRecoveryTests(unittest.TestCase):
    def test_cli_witnesses_actual_owner_exit_and_closes_only_local_use(self):
        import importlib
        import json
        import selectors
        import subprocess
        import sys
        from contextlib import closing
        from datetime import UTC, datetime
        from types import SimpleNamespace

        from branespace.app.runtime.oauth import writer_owner as oauth_writer_owner
        from branespace.app.services.agents.tools.execution.local import (
            ToolInvocationOutcomeUnknown,
        )
        from branespace.app.services.governance.authorizations.lifecycle import reconciliation
        from branespace.data_layer.sqlite.agents.delegations import function_tool_turns
        from branespace.data_layer.sqlite.agents.delegations.tool_invocations import (
            SQLiteToolInvocationStore,
        )
        from branespace.data_layer.sqlite.database.manager import (
            connect_existing_database,
            database_path,
        )
        from branespace.data_layer.sqlite.governance.authorizations.resource_use import (
            TOOL_CUSTODY_CLOSED_EVENT,
            inspect_tool_custody_closure,
        )
        from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
        from tests.integration.agents.function_tools.execution.test_oauth_remote_execution import (
            OAuthRemoteToolExecutionTests,
        )
        from tests.integration.agents.function_tools.execution.test_remote import (
            RemoteFunctionToolExecutionTests,
        )
        from tests.integration.agents.function_tools.execution.test_session_authority import (
            initialize_session,
        )
        from tests.support.extensions.mcp_gateway import fault_server

        if sys.platform != "darwin":
            self.skipTest("stopped-owner process witness is explicitly macOS-only")
        OAuthRemoteToolExecutionTests.prepare(self, prepare_execution=False)
        self.f = RemoteFunctionToolExecutionTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp(
            base=self.base,
            remote_only=True,
            session_initializer=lambda **values: initialize_session(
                **values, now=datetime.now(UTC)
            ),
        )
        generation = self.h.binding.payload["host_generation_id"]
        code = """
import http.server,json,sys,threading
from pathlib import Path
from branespace.bootstrap.storage.runtime import personal_storage_runtime
class Handler(http.server.BaseHTTPRequestHandler):
 def do_GET(self):
  body=json.dumps({'runtime_generation_id':sys.argv[2]}).encode()
  self.send_response(200);self.end_headers();self.wfile.write(body)
 def log_message(self,*args):pass
with personal_storage_runtime(Path(sys.argv[1])):
 server=http.server.HTTPServer(('127.0.0.1',0),Handler)
 threading.Thread(target=server.serve_forever,daemon=True).start()
 print(server.server_port,flush=True)
 sys.stdin.readline()
 server.shutdown();server.server_close()
"""
        process = subprocess.Popen(
            [sys.executable, "-B", "-c", code, str(self.h.home), generation],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(
            lambda: process.communicate("stop\n", timeout=5) if process.poll() is None else None
        )
        port_line = process.stdout.readline()
        self.assertTrue(port_line, "temporary owner did not start")
        port = int(port_line)
        # The canonical dispatch contract has whole-second precision. Ensure
        # this synthetic owner predates even the start of that recorded second.
        from time import sleep

        owner_birth = oauth_writer_owner._macos_process_birth(process.pid)
        guard = self.h.home / "config" / "core-runtime.lock"
        guard_birth = int(guard.stat().st_birthtime)
        while datetime.now(UTC).timestamp() < max(owner_birth[2], guard_birth) + 1:
            sleep(0.02)
        self.h.now = datetime.now(UTC).replace(microsecond=0)
        command = self.f.proposal(index=0)
        with (
            fault_server(
                self.base.http, lambda body, _: (200, "application/json", b'{"jsonrpc":', [])
            ) as seen,
            patch.object(
                self.f.executor,
                "_finish_credential_custody",
                side_effect=lambda context: context._close(),
            ),
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.f.executor.invoke(**command)
        self.assertEqual(len(seen), 1)
        original = self.f.invocation()
        invocation_id = original.reservation.payload["invocation_id"]
        from dataclasses import replace

        from branespace.app.services.governance.connections.lifecycle.storage import (
            connection_storage,
        )
        from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore

        provider = connection_storage(sqlite_storage_provider(self.h.home))

        def recovery_inputs():
            with provider.session(readonly=True) as storage, storage.read_snapshot():
                return reconciliation._tool_recovery_inputs(storage, invocation_id)

        runtime = SQLiteRuntimeStore(self.h.connection)
        job = runtime.get_job(self.h.job.id)
        changed_job = replace(job, payload={**job.payload, "binding_digest": "sha256:" + "0" * 64})
        with (
            patch.object(SQLiteRuntimeStore, "get_job", return_value=changed_job),
            self.assertRaises(ValueError),
        ):
            recovery_inputs()
        run = runtime.get_run(self.h.run.id)
        from uuid import uuid4

        from branespace.kernel.domain.extensions.runtime import JOB_CREATED_EVENT_TYPE

        with (
            patch.object(
                SQLiteRuntimeStore, "get_run", return_value=replace(run, job_id=str(uuid4()))
            ),
            self.assertRaises(reconciliation.OAuthDiscoveryUnavailable),
        ):
            recovery_inputs()
        original_history = self.h.events.list_events_for_job_or_run(job_id=job.id, run_id=run.id)
        changed_history = tuple(
            replace(event, actor_id="foreign.actor")
            if event.event_type == JOB_CREATED_EVENT_TYPE
            else event
            for event in original_history
        )
        with (
            patch.object(
                SQLiteEventStore, "list_events_for_job_or_run", return_value=changed_history
            ),
            self.assertRaises(reconciliation.OAuthDiscoveryUnavailable),
        ):
            recovery_inputs()
        arguments = dict(
            storage_provider=sqlite_storage_provider(self.h.home),
            home=self.h.home,
            invocation_id=invocation_id,
            owner_pid=process.pid,
            core_port=port,
            node_will_remain_stopped=True,
            wait_seconds=1,
        )
        with (
            patch.object(
                oauth_writer_owner,
                "_StoppedToolOwnerWitness",
                return_value=SimpleNamespace(birth=(1, 1, 9_999_999_999, 0)),
            ),
            self.assertRaises(reconciliation.OAuthDiscoveryUnavailable),
        ):
            reconciliation.reconcile_stopped_tool_credential_use(**arguments)
        # Durable reflection evidence must not be discarded even if its original
        # recipient-invalidation write failed. The canonical join is the seam.
        reflected = SimpleNamespace(
            turn=SimpleNamespace(reason_code="credential_reflection_blocked"), lifecycle=()
        )
        with (
            patch.object(function_tool_turns, "function_tool_turn_for_run", return_value=reflected),
            self.assertRaises(reconciliation.OAuthDiscoveryUnavailable),
        ):
            reconciliation.reconcile_stopped_tool_credential_use(**arguments)
        with self.assertRaises(oauth_writer_owner.StoppedToolOwnerUnavailable):
            reconciliation.reconcile_stopped_tool_credential_use(**arguments)
        self.assertIsNone(
            inspect_tool_custody_closure(
                self.h.connection, self.h.transactions, invocation_id, required=False
            )
        )
        self.assertEqual(self.f.invocation(), original)
        before_events = self.h.events.list_events()
        # End the fixture's mounted runtime before the external CLI takes
        # exclusive home custody. Database handles do not prove process lifetime.
        import asyncio

        self.f.doCleanups()
        self.base.doCleanups()
        asyncio.run(self.h.mounted.stop())
        self.h.connection.close()
        self.assertLess(
            guard.stat().st_birthtime,
            int(datetime.fromisoformat(original.dispatch["dispatched_at"]).timestamp()),
        )
        oauth_writer_owner._StoppedToolOwnerWitness(
            home=self.h.home,
            owner_pid=process.pid,
            core_port=port,
            runtime_generation=generation,
            dispatched_at=original.dispatch["dispatched_at"],
        )
        module_names = (
            "branespace.app.runtime.oauth.writer_owner",
            "branespace.app.services.governance.authorizations.lifecycle.reconciliation",
            "branespace.app.cli.commands.common.oauth_authorizations",
        )
        paths = {name: importlib.import_module(name).__file__ for name in module_names}
        launch = """
import importlib.abc,importlib.util,json,sys
paths=json.loads(sys.argv[1])
class Overlay(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path,target=None):
  if fullname in paths:return importlib.util.spec_from_file_location(fullname,paths[fullname])
sys.meta_path.insert(0,Overlay())
from branespace.app.cli.main import main
raise SystemExit(main(sys.argv[2:]))
"""
        cli = subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-c",
                launch,
                json.dumps(paths),
                "connections",
                "oauth",
                "recover-tool-use",
                invocation_id,
                "--home",
                str(self.h.home),
                "--owner-pid",
                str(process.pid),
                "--core-port",
                str(port),
                "--wait-seconds",
                "15",
                "--stopped-node-maintenance",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(lambda: cli.kill() if cli.poll() is None else None)
        with selectors.DefaultSelector() as selector:
            selector.register(cli.stderr, selectors.EVENT_READ)
            self.assertTrue(selector.select(10), "recovery did not capture its owner")
        prompt = cli.stderr.readline()
        self.assertIn("verified. Stop every Core process", prompt)
        process.communicate("stop\n", timeout=5)
        output, error = cli.communicate(timeout=20)
        self.assertEqual(cli.returncode, 0, error)
        self.assertEqual(
            json.loads(output),
            {
                "invocation_id": invocation_id,
                "credential_use_closed": True,
                "already_closed": False,
                "remote_outcome": "outcome_unknown",
            },
        )
        with closing(connect_existing_database(database_path(self.h.home))) as db:
            transactions = SQLiteUnitOfWork(db)
            current = SQLiteToolInvocationStore(db, transactions=transactions).get(invocation_id)
            receipt = inspect_tool_custody_closure(db, transactions, invocation_id)
            self.assertEqual(current, original)
            self.assertIsNone(current.settlement)
            self.assertEqual(receipt["receipt_record"]["closure_method"], "owner_reconciled")
            after = SQLiteEventStore(db).list_events()
            self.assertEqual(len(after), len(before_events) + 1)
            self.assertEqual(after[-1].event_type, TOOL_CUSTODY_CLOSED_EVENT)
            self.assertEqual(after[:-1], before_events)
        # A read-only repeated inspection neither needs a new live owner nor
        # manufactures another closure, settlement, refresh or provider attempt.
        result = reconciliation.reconcile_stopped_tool_credential_use(**arguments)
        self.assertTrue(result["already_closed"])
        self.assertEqual(len(seen), 1)
