"""Independent R&D Linux lifecycle with the official challenge/policy/supervisor fixtures. Only the terminal confirmation is supplied by the known test fixture."""
from __future__ import annotations
import asyncio
import base64
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.computer_executions.approvals import presenter
from branespace.app.services.computer_executions.custody.gates import ComputerExecutionProcessGates
from branespace.app.services.computer_executions.direct.commands import (
    DirectSupervisedComputerExecutionService,
)
from branespace.app.services.computer_executions.direct.dtos import (
    ExecuteSupervisedComputerCommand,
    PrepareSupervisedComputerCommand,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.computer.resources.resource_selections import (
    derive_computer_selection_id,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.json_values import to_json_compatible

from uuid import uuid4

_PROVIDER = 'ai.branespace.provider.computer.local_linux'
_PROVIDER_ID = _PROVIDER + '.current_user'

class LinuxApprovalLifecycle(unittest.TestCase):
    def runTest(self):
        if os.getuid() == 0 or os.geteuid() == 0:
            self.fail('requires ordinary test owner')
        catalog = Path(sys.argv[1]).resolve()
        core_stewards = Path(sys.argv[2]).resolve()
        roots = (core_stewards, catalog)
        selection = derive_computer_selection_id(provider_plugin_id=_PROVIDER, provider_id=_PROVIDER_ID, provider_resource_id='local_linux.current_user')
        with tempfile.TemporaryDirectory() as work:
            home = ensure_home(Path(work) / 'home')
            initialize_selected_core(home)
            binding = select_core_storage(home).binding
            p = dict(home=home, plugin_id=_PROVIDER, plugin_source_roots=roots, command_origin=LOCAL_CLI_COMMAND_ORIGIN)
            expected = json.loads((catalog/'provider.computer.local_linux/plugin.json').read_text())['version']
            self.assertEqual(install_plugin(**p).version, expected)
            self.assertTrue(enable_plugin(**p).enabled)
            activated = activate_plugin(**p)
            self.assertTrue(activated.activated, activated.failure_detail)
            refs = []
            for round_number in (1, 2):
                mounted = load_and_mount_plugin_runtime(home=home, plugin_source_roots=roots)
                try:
                    loaded = [r for r in mounted.loading_result.plugin_results if r.plugin_id == _PROVIDER]
                    self.assertEqual(len(loaded),1)
                    self.assertEqual(loaded[0].state.value,'loaded',loaded[0].detail)
                    self.assertEqual(loaded[0].provider_ids, (_PROVIDER_ID,))
                    records = mounted.computer_resources.inspection_records(durable_quarantined_physical_resource_lock_ids=())
                    self.assertEqual(len(records), 1)
                    self.assertTrue(records[0].execution_ready, records[0].unavailable_code)
                    descriptor = records[0].descriptor
                    self.assertEqual((descriptor.platform_family,descriptor.argument_transport_id),('linux','posix_argv'))
                    ref = mounted.computer_resources.resolve_current_resource_reference_for_selection(selection_id=selection,durable_quarantined_physical_resource_lock_ids=())
                    self.assertEqual(descriptor.resource_reference, ref)
                    refs.append(ref)
                    self._exercise_execution(home,mounted,ref)
                finally:
                    asyncio.run(mounted.stop())
            self.assertNotEqual(*refs)
            print('LINUX_APPROVAL='+json.dumps({'ordinary_uid':os.getuid(),'installed_version':expected,'stable_selection':True,'fresh_mounted_references':2,'denied_before_fixture_review':2,'fixture_terminal_confirmations':2,'real_commands':2,'durable_completed':2,'replay_refused':2,'human_test':False},sort_keys=True),flush=True)

    def _exercise_execution(self, home, mounted, reference):
        storage = select_core_storage(home).conversation_storage()
        service = DirectSupervisedComputerExecutionService(
            app_home=home,
            storage_provider=storage,
            catalog=mounted.computer_resources,
            process_gates=ComputerExecutionProcessGates(),
        )
        try:
            prepared = service.prepare_supervised(
                PrepareSupervisedComputerCommand(
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    authority_scope=f"app_home:{home}",
                    prepare_request_payload={
                        "schema_id": "computer.execute.prepare_request.direct_supervised.v1",
                        "resource_reference": reference,
                        "request": {
                            "schema_version": 1,
                            "executable": sys.executable,
                            "arguments": ["-I", "-B", "-c", "print('linux-lifecycle-ok')"],
                            "cwd": str(home),
                        },
                    },
                )
            )
            self.assertEqual(prepared.state.value, "prepared")
            packet = prepared.prepare_result.challenge_packet.to_transport_payload()
            command = ExecuteSupervisedComputerCommand(
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                authority_scope=f"app_home:{home}",
                packet_payload=packet,
                idempotency_key=None,
            )
            # Prove that installation/activation conferred no execution approval.
            self.assertEqual(service.execute_supervised(command).state.value, "approval_denied")
            # Only the human terminal is a fixture here. Challenge validation,
            # durable approval, policy, supervision and provider dispatch are real.
            with self._approval_context():
                approval = presenter.approve_prepared_supervised_computer_execution_from_local_controlling_terminal(
                    app_home=home,
                    storage_provider=storage,
                    packet_payload=packet,
                )
            self.assertEqual(approval.value, "approved")
            result = service.execute_supervised(command)
            self.assertEqual(result.state.value, "succeeded", result.reason_code)
            self.assertEqual(result.provider_response.payload["outcome"], "completed")
            stdout = result.provider_response.payload["stdout"]["data_base64"]
            self.assertEqual(base64.b64decode(stdout).strip(), b"linux-lifecycle-ok")
            with storage.session() as session:
                operation = session.computer_executions.get_operation(result.operation_id)
                self.assertEqual(operation.state.value, "terminal_recorded")
                events = json.dumps(
                    to_json_compatible([event.payload for event in session.events.list_events()])
                )
                self.assertNotIn("linux-lifecycle-ok", events)
            self.assertEqual(service.execute_supervised(command).state.value, "approval_denied")
        finally:
            service.begin_shutdown()
            self.assertEqual(service.finish_shutdown(timeout_seconds=3).state.value, "complete")

    def _approval_context(self):
        return patch.object(
            presenter,
            "open_local_computer_execution_controlling_terminal",
            return_value=_ApprovalTerminal(),
        )

class _ApprovalTerminal:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def present_and_confirm_prepared(self, *, display_bytes, expected_phrase):
        assert display_bytes.startswith(b"WARNING:")
        assert expected_phrase.startswith(b"execute ")
        return True

result=unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([LinuxApprovalLifecycle()]))
if result.testsRun != 1 or not result.wasSuccessful() or result.skipped: raise SystemExit(1)
