"""Actual ID, native TLS/SQL and Keychain custody across lost acknowledgement.

Opt in only with disposable PostgreSQL, ID/Engine source and a native OS vault.
The fault is outside the service response boundary. The later-evidence case
injects one uncertain observation while retaining the real model's typed result;
it never calls the model twice or invents a successful result envelope.
"""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.cli.commands.common.managed_contexts import read_managed_configuration
from branespace.app.runtime.managed.client import ManagedClientError, ManagedMetadataClient
from branespace.app.runtime.managed_service.composition import open_managed_operator
from branespace.app.services.agents.runs.managed.client import (
    ManagedExecutionClient,
    ManagedExecutionClientError,
)
from branespace.app.services.agents.runs.managed.custody import (
    LocalOriginCustodyUnavailable,
    _session,
)
from branespace.app.services.agents.runs.managed.local_send import (
    inspect_managed_operation,
    send_managed_turn,
)
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.app.services.governance.identity.contexts import (
    join_managed_context,
    service_configuration,
)
from branespace.app.services.governance.identity.local_nodes import (
    inspect_local_node_binding,
    prepare_local_node_binding,
    prove_local_node_binding,
)
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.domain.models.model_invocations import MODEL_INVOCATION_COMPLETED_EVENT_TYPE
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from tests.integration.governance.managed_service.native_rehearsal import _browser
from tests.integration.governance.managed_service.selected_fixture import SelectedManagedFixture

_REQUIRED = (
    "BRANESPACE_TEST_POSTGRES_TLS_ROOT",
    "BRANESPACE_TEST_POSTGRES_TLS_PORT",
    "BRANESPACE_ID_SOURCE_ROOT",
    "BRANESPACE_TEST_ENGINE_ROOT",
)


class _AcknowledgementFixture(SelectedManagedFixture):
    def _arguments(self, arguments):
        command = super()._arguments(arguments)
        if arguments[0] == "serve":
            self.fault_directory = self.root / "acknowledgement"
            self.fault_directory.mkdir(exist_ok=True)
            command = [
                str(self.interpreter),
                "-B",
                str(Path(__file__).with_name("acknowledgement_server.py")),
                *command[6:],
                "--fault-directory",
                str(self.fault_directory),
            ]
        return command


@unittest.skipUnless(
    all(os.environ.get(name) for name in _REQUIRED)
    and os.environ.get("BRANESPACE_TEST_NATIVE_VAULT") == "1"
    and sys.platform == "darwin",
    "requires explicit disposable TLS PostgreSQL, actual ID/Engine and macOS Keychain",
)
class ManagedAcknowledgementJourneyTests(unittest.TestCase):
    def setUp(self):
        self.fixture = _AcknowledgementFixture().start()
        self.addCleanup(self.fixture.close)
        self.addCleanup(self.preserve)
        self.vault = default_secret_vault_registry()
        self.origins, self.operations, self.references, self.stages = [], [], set(), []
        self.addCleanup(self.cleanup_credentials)
        self.clients = []
        for index in range(3):
            self.origins.append(self.prepare_origin(index))
        self.origin = self.origins[0]
        self.mounted = load_and_mount_plugin_runtime(
            home=self.origin["home"], plugin_source_roots=self.fixture.plugin_roots
        )
        self.addCleanup(lambda: asyncio.run(self.mounted.stop()))
        self.storage = self.mounted.loading_result._publication_metadata.storage_provider
        self.conversations = [
            asyncio.run(client.create_conversation(idempotency_key=str(uuid4()))).conversation
            for client in self.clients
        ]
        self.stage("three authenticated and enrolled private origins")

    def local(self, home, arguments):
        fixture = self.fixture
        result = subprocess.run(
            [str(fixture.interpreter), "-B", "-m", "branespace", *arguments, "--home", str(home)],
            cwd=fixture.source,
            env=fixture.env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        path = fixture.root / ("origin-command-" + uuid4().hex + ".log")
        path.write_text(result.stdout + result.stderr)
        path.chmod(0o600)
        self.assertEqual(result.returncode, 0, "Origin CLI failed; private log retained.")
        return result.stdout

    def prepare_origin(self, index):
        fixture = self.fixture
        home = fixture.root / ("origin-" + str(index))
        self.local(home, ["init"])
        for plugin in (
            "ai.branespace.core.models",
            "ai.branespace.core.agent_runtime",
            fixture.model_plugin,
            fixture.engine_plugin,
        ):
            for action in ("install", "enable", "activate"):
                if action == "activate" and plugin not in (
                    fixture.model_plugin,
                    fixture.engine_plugin,
                ):
                    continue
                command = ["plugins", action, plugin]
                if action in {"install", "activate"}:
                    for root in fixture.plugin_roots:
                        command.extend(("--plugin-source-root", str(root)))
                self.local(home, command)
        command = [
            "model-inference",
            "authority",
            "grant",
            "--caller-plugin-id",
            fixture.engine_plugin,
            "--provider-id",
            fixture.model_provider,
            "--model-id",
            fixture.model_id,
        ]
        for root in fixture.plugin_roots:
            command.extend(("--plugin-source-root", str(root)))
        self.local(home, command)
        configuration = read_managed_configuration(fixture.context_files[index])
        service = service_configuration(configuration)
        context = join_managed_context(
            home=home,
            configuration=configuration,
            command_origin="local.cli",
            opener=_browser(service, fixture.identity["accounts"][index]),
        )
        common = dict(home=home, context_id=context.context_id, command_origin="local.cli")
        try:
            prepared_node = prepare_local_node_binding(
                **common, expected_context_revision=context.revision, vault=self.vault
            )
        finally:
            binding = inspect_local_node_binding(**common)
            if binding is not None:
                self.references.add(binding.secret_ref)
        path = fixture.root / ("manifest-" + str(index) + ".json")
        path.write_text(json.dumps(prepared_node.manifest.payload()))
        enrolled = fixture.cli(["node", "enroll", "--manifest", str(path)])
        node = asyncio.run(
            prove_local_node_binding(
                **common,
                expected_revision=binding.revision,
                node_id=enrolled["node_id"],
                node_revision=enrolled["revision"],
                vault=self.vault,
            )
        )
        self.assertEqual(node.state, "active")
        client = ManagedMetadataClient(service)
        client.authenticate(opener=_browser(service, fixture.identity["accounts"][index]))
        self.clients.append(client)
        self.addCleanup(client.sign_out)
        return {"home": home, "context": context, "node": node}

    def stage(self, name, **facts):
        self.stages.append({"stage": name, **facts})
        self.preserve()

    def preserve(self):
        target = os.environ.get("BRANESPACE_MANAGED_JOURNEY_EVIDENCE")
        if not target:
            return
        folder = Path(target) / self._testMethodName
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        for path in self.fixture.root.glob("*.log"):
            shutil.copyfile(path, folder / path.name)
            (folder / path.name).chmod(0o600)
        for path in self.fixture.fault_directory.glob("*.json"):
            shutil.copyfile(path, folder / path.name)
        (folder / "stages.json").write_text(json.dumps(getattr(self, "stages", []), indent=2))

    def cleanup_credentials(self):
        for origin in self.origins:
            with _session(origin["home"], readonly=True) as (principal, store, _registry, _scope):
                for operation_id in self.operations:
                    record = store.find_operation(operation_id, local_principal_id=principal)
                    if record is not None:
                        self.references.add(record.preparation.new_work_credential.secret_ref)
                        self.references.add(record.preparation.evidence_credential.secret_ref)
        for reference in self.references:
            if self.vault.has_secret(reference):
                self.vault.delete_secret(reference)
            self.assertFalse(self.vault.has_secret(reference))
        self.stage("owned native vault credentials removed", count=len(self.references))

    def send(self, operation_id):
        self.operations.append(operation_id)
        return send_managed_turn(
            home=self.origin["home"],
            storage_provider=self.storage,
            context=self.origin["context"],
            node_binding=self.origin["node"],
            operation_id=operation_id,
            idempotency_key=operation_id,
            command_origin="local.cli",
            conversation_id=self.conversations[0].conversation_id,
            preset_id=self.fixture.preset["preset_id"],
            preset_revision=self.fixture.preset["revision"],
            text_blocks=("one private native acknowledgement journey",),
            mounted_runtime=self.mounted,
            plugin_source_roots=self.fixture.plugin_roots,
            vault=self.vault,
        )

    def custody(self, operation_id):
        return inspect_managed_operation(
            home=self.origin["home"],
            context_id=self.origin["context"].context_id,
            operation_id=operation_id,
            storage_provider=self.storage,
        )

    def canonical(self, custody):
        fixture = self.fixture
        # Maintenance authority is independent of the revoked human. Read via
        # the selected storage port; never supply a teammate with SQL access.
        with (
            patch.dict(
                os.environ,
                {
                    key: fixture.env[key]
                    for key in ("BRANESPACE_BOOT_OPERATOR", "BRANESPACE_BOOT_RUNTIME")
                },
            ),
            open_managed_operator(
                home=fixture.home, configuration_file=fixture.service_file
            ) as owner,
            owner.storage.session() as session,
            owner.namespace.admission(session),
            session.transactions.transaction() as scope,
        ):
            turn = session.turns.get(custody.assignment.origin.turn_id)
            retained = session.enrolled_nodes.get_attempt(
                custody.assignment.retained_authority_id, scope=scope
            )
            events = tuple(
                session.events.list_events_by_type(
                    event_types=(
                        MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                        "kernel.agent_run.managed_model_observed",
                    )
                )
            )
            return turn, retained, events

    def privacy(self):
        for index, client in enumerate(self.clients):
            for other, conversation in enumerate(self.conversations):
                if index == other:
                    current = asyncio.run(client.get_conversation(conversation.conversation_id))
                    self.assertEqual(current.conversation_id, conversation.conversation_id)
                else:
                    with self.assertRaises(ManagedClientError) as error:
                        asyncio.run(client.get_conversation(conversation.conversation_id))
                    self.assertEqual(error.exception.code, "not_found")

    def calls(self):
        path = self.fixture.root / "model-calls"
        return len(path.read_text().splitlines()) if path.exists() else 0

    def test_committed_evidence_without_acknowledgement_never_replays(self):
        directory = self.fixture.fault_directory
        (directory / "armed.json").write_text(
            json.dumps({"path": "/api/managed/v1/execution/model/evidence"})
        )
        operation_id = str(uuid4())
        summary, custody = self.send(operation_id)
        self.assertEqual(summary["state"], "outcome_unknown")
        self.assertEqual(custody.custody_state, "unresolved")
        self.assertIn("evidence", custody.unknown_phases)
        self.assertTrue(custody.model_effect_entered)
        self.assertTrue((directory / "committed.json").exists())
        self.assertTrue((directory / "disconnected.json").exists())
        turn, retained, events = self.canonical(custody)
        self.assertEqual(turn.state.value, "outcome_unknown")
        self.assertEqual(retained.custody_state, "unresolved")
        self.assertEqual(
            sum(event.event_type == MODEL_INVOCATION_COMPLETED_EVENT_TYPE for event in events), 1
        )
        self.assertEqual(self.calls(), 1)
        self.stage("committed model evidence, lost TLS acknowledgement, unknown turn")
        self.fixture.restart_service()
        self.assertEqual(self.custody(operation_id), custody)
        with self.assertRaises(LocalOriginCustodyUnavailable):
            self.send(operation_id)
        self.assertEqual(self.canonical(custody), (turn, retained, events))
        self.assertEqual(self.calls(), 1)
        self.privacy()
        self.stage("service restart and repeated intent preserve custody and one physical call")

    def test_late_evidence_survives_revocation_without_rewriting_unknown_turn(self):
        real_finish = ManagedExecutionClient.finish_model
        captured = {}

        def uncertain(client, dispatch, result):
            captured.update(client=client, dispatch=dispatch, result=result)
            return real_finish(
                client,
                dispatch,
                replace(result, invocation_state="outcome_unknown", response_envelope=None),
            )

        operation_id = str(uuid4())
        with patch.object(ManagedExecutionClient, "finish_model", new=uncertain):
            summary, custody = self.send(operation_id)
        self.assertEqual(summary["state"], "outcome_unknown")
        before, retained, events = self.canonical(custody)
        self.assertEqual(before.state.value, "outcome_unknown")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].payload["state"], "outcome_unknown")
        self.assertEqual(self.calls(), 1)
        self.fixture.cli(
            [
                "identity",
                "revoke",
                "--subject",
                self.fixture.identity["accounts"][0]["subject"],
                "--expected-revision",
                str(self.fixture.memberships[0]["revision"]),
            ]
        )
        with self.assertRaises(ManagedClientError) as denied:
            asyncio.run(self.clients[0].profile())
        self.assertEqual(denied.exception.code, "membership_required")
        client, dispatch, result = (captured[key] for key in ("client", "dispatch", "result"))
        with self.assertRaises(ManagedExecutionClientError) as new_work:
            self.send(str(uuid4()))
        self.assertEqual(new_work.exception.code, "authentication_required")
        self.fixture.restart_service()
        late = client.finish_model(dispatch, result)
        self.assertEqual(late.attempt_state, "succeeded")
        after, still_retained, later_events = self.canonical(custody)
        self.assertEqual(after, before)
        self.assertEqual(still_retained, retained)
        self.assertEqual(len(later_events), 2)
        self.assertIn(events[0], later_events)
        self.assertEqual(self.custody(operation_id), custody)
        # A repeated terminal-evidence mutation has no new success receipt. The
        # public transport conservatively reports uncertainty; inspect native
        # facts rather than interpreting that error as permission to retry.
        with self.assertRaises(TransactionOutcomeUnknownError):
            client.finish_model(dispatch, result)
        self.assertEqual(self.canonical(custody), (after, still_retained, later_events))
        self.assertEqual(self.calls(), 1)
        self.stage(
            "late actual model evidence survives human revocation and service restart",
            original_turn="outcome_unknown",
            physical_model_calls=1,
        )
