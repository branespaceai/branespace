"""Disposable native Windows lifecycle rehearsal against explicit plugin sources."""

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
from tests.integration.extensions.runtime_core.test_plugin_windows_artifacts import (
    _restore_fixture_acl,
)

_PLUGIN_ID = "ai.branespace.provider.computer.local_windows"
_PROVIDER_ID = _PLUGIN_ID + ".current_user"
_CORE_ROOT = Path(__file__).resolve().parents[4]


@unittest.skipUnless(sys.platform == "win32", "requires the native Windows provider envelope")
class NativeWindowsPluginLifecycleTests(unittest.TestCase):
    def test_discover_install_activate_mount_and_resolve_exact_windows_selection(self) -> None:
        configured = os.environ.get("BRANESPACE_COMPUTER_PLUGIN_ROOT")
        if not configured:
            self.skipTest("explicit native computer plugin source catalog is required")
        catalog = Path(configured)
        source = catalog / "provider.computer.local_windows"
        if not (source / "plugin.json").is_file():
            self.skipTest("explicit native computer plugin source catalog is required")
        roots = (_CORE_ROOT / "plugins", catalog)
        discovery = discover_source_plugins(roots)
        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        candidates = [record for record in discovery.records if record.manifest.id == _PLUGIN_ID]
        self.assertEqual(len(candidates), 1)
        manifest = json.loads((source / "plugin.json").read_text())
        artifacts = manifest["runtime_artifacts"]
        self.assertEqual(len(artifacts), len(set(artifacts)))
        self.assertEqual(
            set(artifacts),
            {
                path.relative_to(source).as_posix()
                for path in (source / "branespace_computer_local_windows").rglob("*.py")
            },
        )
        selection = derive_computer_selection_id(
            provider_plugin_id=_PLUGIN_ID,
            provider_id=_PROVIDER_ID,
            provider_resource_id="local_windows.current_user",
        )
        with tempfile.TemporaryDirectory() as directory:
            home = ensure_home(Path(directory) / ".branespace")
            initialize_selected_core(home)
            binding = select_core_storage(home).binding
            try:
                roots = self._install(home, roots, manifest)
                enabled = enable_plugin(
                    home=home,
                    plugin_id=_PLUGIN_ID,
                    plugin_source_roots=roots,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
                self.assertTrue(enabled.enabled)
                activated = activate_plugin(
                    home=home,
                    plugin_id=_PLUGIN_ID,
                    plugin_source_roots=roots,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
                self.assertTrue(activated.activated, activated.failure_detail)
                references: list[str] = []
                # Restart mounting from the same durable activation also proves that
                # selection is stable while the transient resource reference rotates.
                for _ in range(2):
                    mounted = load_and_mount_plugin_runtime(home=home, plugin_source_roots=roots)
                    try:
                        result = next(
                            value
                            for value in mounted.loading_result.plugin_results
                            if value.plugin_id == _PLUGIN_ID
                        )
                        self.assertEqual(result.state.value, "loaded", result.detail)
                        self.assertEqual(result.provider_ids, (_PROVIDER_ID,))
                        records = mounted.computer_resources.inspection_records(
                            durable_quarantined_physical_resource_lock_ids=(),
                        )
                        self.assertEqual(len(records), 1)
                        record = records[0]
                        self.assertTrue(record.execution_ready, record.unavailable_code)
                        self.assertEqual(record.descriptor.platform_family, "windows")
                        self.assertEqual(select_core_storage(home).binding, binding)
                        self.assertEqual(
                            record.descriptor.argument_transport_id, "windows_create_process_msvcrt"
                        )
                        reference = mounted.computer_resources.resolve_current_resource_reference_for_selection(
                            selection_id=selection,
                            durable_quarantined_physical_resource_lock_ids=(),
                        )
                        self.assertEqual(reference, record.descriptor.resource_reference)
                        references.append(reference)
                        self._exercise_execution(home, mounted, reference)
                    finally:
                        asyncio.run(mounted.stop())
                self.assertNotEqual(references[0], references[1])
            finally:
                _restore_generated_stages(home)
                # Native custody admits deep NTFS trees independently of the
                # machine's Win32 long-path policy. Cleanup must also address
                # those exact disposable bytes with extended path syntax.
                shutil.rmtree("\\\\?\\" + str(Path(directory).absolute()))

    def _install(self, home, roots, manifest):
        installed = install_plugin(
            home=home,
            plugin_id=_PLUGIN_ID,
            plugin_source_roots=roots,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        self.assertEqual(installed.version, manifest["version"])
        self.assertFalse(installed.already_installed)
        return roots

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
                            "arguments": ["-I", "-B", "-c", "print('windows-lifecycle-ok')"],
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
            self.assertEqual(base64.b64decode(stdout).strip(), b"windows-lifecycle-ok")
            with storage.session() as session:
                operation = session.computer_executions.get_operation(result.operation_id)
                self.assertEqual(operation.state.value, "terminal_recorded")
                events = json.dumps(
                    to_json_compatible([event.payload for event in session.events.list_events()])
                )
                self.assertNotIn("windows-lifecycle-ok", events)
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


def _restore_generated_stages(home):
    root = home / "runtime_artifacts"
    if root.exists():
        for stage in root.iterdir():
            names = tuple(path.relative_to(stage).as_posix() for path in stage.rglob("*"))
            _restore_fixture_acl(stage, names)


if __name__ == "__main__":
    unittest.main()
