"""Agent and computer plugin sources used by sequential execution fixtures."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path

from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_CONTRACT_DIGEST,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
)
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
)

AGENT_PLUGIN_ID = "ai.branespace.fixture.sequential_agent"


AGENT_PROVIDER_ID = f"{AGENT_PLUGIN_ID}.local"


COMPUTER_PLUGIN_ID = "ai.branespace.fixture.sequential_computer"


COMPUTER_PROVIDER_ID = f"{COMPUTER_PLUGIN_ID}.local"


AGENT_VERSION = "0.1.0"


_AGENT_CONTRACT_REFERENCE = {
    "steward_plugin_id": "ai.branespace.core.agent_runtime",
    "contract_id": "agent.run.sequential.trusted_host.v1",
    "contract_digest": AGENT_RUN_SEQUENTIAL_CONTRACT_DIGEST,
}


_MODEL_CONTRACT_REFERENCE = {
    "steward_plugin_id": "ai.branespace.core.models",
    "contract_id": MODEL_INFER_CONTRACT_ID,
    "contract_digest": MODEL_INFER_CONTRACT_DIGEST,
}


_COMPUTER_CONTRACT_REFERENCE = {
    "steward_plugin_id": COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    "contract_id": COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    "contract_digest": COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
}


def _write_agent_plugin(
    source_root: Path,
    *,
    handler_source: str,
    handler_name: str,
    agent_contract_reference: Mapping[str, str] = _AGENT_CONTRACT_REFERENCE,
    model_contract_reference: Mapping[str, str] = _MODEL_CONTRACT_REFERENCE,
) -> None:
    execution_profile = agent_contract_reference["contract_id"]
    plugin = source_root / "sequential_agent"
    plugin.mkdir()
    manifest = {
        "id": AGENT_PLUGIN_ID,
        "name": "Sequential agent fixture",
        "version": AGENT_VERSION,
        "type": "feature",
        "entrypoints": {"python": "runtime:register"},
        "runtime_artifacts": ["runtime.py", "sequential.py"],
        "capabilities": {
            "provides": [
                {
                    "name": "agent.run",
                    "risk_class": "high",
                    "contract_references": [dict(agent_contract_reference)],
                }
            ],
            "requires": ["model.infer"],
            "contract_requirements": [
                {"name": "model.infer", "accepts": [dict(model_contract_reference)]}
            ],
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    (plugin / "plugin.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (plugin / "runtime.py").write_text(
        f"""def register(context):
    context.provide_capability(
        provider_id={AGENT_PROVIDER_ID!r},
        capability_name="agent.run",
        risk_class="high",
    )
    context.declare_agent_run_worker_handler(
        provider_id={AGENT_PROVIDER_ID!r},
        execution_profile={execution_profile!r},
        staged_module_name="sequential",
        handler_name={handler_name!r},
    )
    context.declare_provider_contract(
        provider_id={AGENT_PROVIDER_ID!r},
        steward_plugin_id="ai.branespace.core.agent_runtime",
        contract_id={execution_profile!r},
        contract_digest={agent_contract_reference["contract_digest"]!r},
    )
""",
        encoding="utf-8",
    )
    (plugin / "sequential.py").write_text(handler_source, encoding="utf-8")


def _write_computer_plugin(
    source_root: Path,
    *,
    response_payload: Mapping[str, object],
    cancel_response_on_signal: bool = False,
    call_log_path: Path | None = None,
) -> None:
    windows = sys.platform == "win32"
    contract_id = (
        COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID
        if windows
        else COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID
    )
    contract_digest = (
        COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST
        if windows
        else COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST
    )
    contract_reference = dict(
        _COMPUTER_CONTRACT_REFERENCE, contract_id=contract_id, contract_digest=contract_digest
    )
    shell = str(Path(os.environ["SYSTEMROOT"]) / "System32" / "cmd.exe") if windows else "/bin/sh"
    plugin = source_root / "sequential_computer"
    plugin.mkdir()
    manifest = {
        "id": COMPUTER_PLUGIN_ID,
        "name": "Sequential computer fixture",
        "version": "0.1.0",
        "type": "provider",
        "entrypoints": {"python": "runtime:register"},
        "runtime_artifacts": ["runtime.py"],
        "capabilities": {
            "provides": [
                {
                    "name": "computer.execute",
                    "risk_class": "critical",
                    "contract_references": [contract_reference],
                }
            ],
            "requires": [],
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    (plugin / "plugin.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    call_log_body = (
        """    with open(CALL_LOG_PATH, "a", encoding="utf-8") as stream:
        stream.write("computer.execute called\\n")
        stream.flush()
"""
        if call_log_path is not None
        else ""
    )
    execute_body = call_log_body + (
        """    while not context.cancellation_requested():
        time.sleep(0.002)
    return ComputerExecutionResponse.from_payload(
        {"schema_version": 1, "outcome": "cancelled"},
        contract_id=CONTRACT_ID,
    )
"""
        if cancel_response_on_signal
        else f"""    return ComputerExecutionResponse.from_payload(
        {response_payload!r},
        contract_id=CONTRACT_ID,
    )
"""
    )
    (plugin / "runtime.py").write_text(
        f"""from branespace.app.runtime.computer.host import resolve_local_computer_host_facts
import time

from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionResponse,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import ComputerExecutionLimits
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceAffordances,
    ComputerResourceDescriptorDeclaration,
    ComputerResourceShellProfile,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
    COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
)
from branespace.kernel.domain.governance.permissions import RiskClass

CONTRACT_ID = {contract_id!r}
CALL_LOG_PATH = {None if call_log_path is None else str(call_log_path)!r}


def resource():
    facts = resolve_local_computer_host_facts()
    return ComputerResourceDescriptorDeclaration(
        schema_id=COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
        provider_resource_id="sequential.local",
        provider_principal_revision="sequential-fixture-principal-v1",
        display_label="Sequential fixture computer",
        target_kind="local_current_host",
        platform_family=facts.platform_family,
        platform_release=facts.platform_release,
        platform_build=facts.platform_build,
        architecture=facts.architecture,
        shell_profiles=(ComputerResourceShellProfile(
            shell_profile_id={"shell.windows.cmd.v1" if windows else "shell.posix.sh.v1"!r},
            executable={shell!r},
            executable_revision="sequential-fixture-shell-v1",
            dialect_id={"shell.windows.cmd.v1" if windows else "shell.posix.v1"!r},
        ),),
        principal_class="current_user",
        trust_class="trusted_host",
        containment="none",
        affordances=ComputerResourceAffordances(
            filesystem="ambient", network="ambient", persistence="ambient",
            stdin="eof", pty="unsupported", streaming="buffered",
            background="unsupported", descendant_lifetime="unmanaged",
        ),
        limits=ComputerExecutionLimits(
            schema_id=COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
            deadline_milliseconds=120000, stdout_bytes=786432,
            stderr_bytes=786432, argument_count=128, argument_bytes=8192,
            aggregate_argument_bytes=65536, command_line_limit={32767 if windows else None!r},
            command_line_unit={"utf16_code_units" if windows else "none"!r}, concurrency=1,
        ),
    )


def execute(request, context):
{execute_body}


def register(context):
    context.provide_capability(
        provider_id={COMPUTER_PROVIDER_ID!r},
        capability_name="computer.execute",
        risk_class=RiskClass.CRITICAL,
        handler=execute,
    )
    context.declare_computer_resource_resolver(
        provider_id={COMPUTER_PROVIDER_ID!r}, resolver=resource,
    )
    context.declare_provider_contract(
        provider_id={COMPUTER_PROVIDER_ID!r},
        steward_plugin_id={COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={contract_id!r},
        contract_digest={contract_digest!r},
    )
""",
        encoding="utf-8",
    )
