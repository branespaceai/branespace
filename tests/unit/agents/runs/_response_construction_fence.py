"""Shared mounted runtime for the local CLI response construction fence tests."""

from __future__ import annotations

import asyncio
import unittest
from pathlib import Path

from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime.fence import (
    _open_local_cli_sequential_response_construction_runtime_fence,
    _require_local_cli_sequential_response_construction_runtime_scope,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.app.services.extensions.runtime.loading.queries import PluginRuntimeLoadingResult
from branespace.app.services.extensions.runtime.mounted.mount import (
    MountedPluginRuntime,
    mount_plugin_runtime,
)


def mount_runtime(test: unittest.TestCase, home: Path) -> MountedPluginRuntime:
    home = home.resolve()
    home.mkdir(parents=True, exist_ok=True)
    runtime = mount_plugin_runtime(
        home=home,
        loading_result=PluginRuntimeLoadingResult.empty(),
        source_roots=(),
    )
    test.addCleanup(lambda: asyncio.run(runtime.stop()))
    return runtime


class RuntimeFence:
    def __init__(self, test: unittest.TestCase, home: Path) -> None:
        self.runtime = mount_runtime(test, home)
        self.gates = ComputerExecutionProcessGates()
        self.owner = _open_local_cli_sequential_response_construction_runtime_fence()
        self.binding = self.owner._bind(mounted_runtime=self.runtime, process_gates=self.gates)

    def bind_scope(self, destination_binding) -> None:
        self.destination_binding = destination_binding
        self.scope = _require_local_cli_sequential_response_construction_runtime_scope(
            self.binding,
            destination_binding=destination_binding,
            mounted_runtime=self.runtime,
            process_gates=self.gates,
        )
