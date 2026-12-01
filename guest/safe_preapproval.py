"""Use Core's genuine mounted provider before the first human approval."""
import asyncio
from pathlib import Path
import sys
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.computer_executions.custody.gates import ComputerExecutionProcessGates
from branespace.app.services.computer_executions.direct.commands import DirectSupervisedComputerExecutionService
from branespace.app.services.computer_executions.direct.dtos import ExecuteSupervisedComputerCommand,PrepareSupervisedComputerCommand
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

def check(home,roots):
    target="ai.branespace.provider.computer.local_windows"
    mounted=load_and_mount_plugin_runtime(home=home,plugin_source_roots=(roots,))
    try:
        module=next(r for r in mounted.loading_result.plugin_results if r.plugin_id==target)
        if module.state.value!="loaded":raise ValueError("Windows computer provider did not mount")
        records=mounted.computer_resources.inspection_records(durable_quarantined_physical_resource_lock_ids=())
        candidates=[r for r in records if r.descriptor.platform_family=="windows" and r.execution_ready]
        if len(candidates)!=1:raise ValueError("Expected one ready Windows computer")
        storage=select_core_storage(home).conversation_storage()
        controlled=DirectSupervisedComputerExecutionService(app_home=home,storage_provider=storage,catalog=mounted.computer_resources,process_gates=ComputerExecutionProcessGates())
        try:
            marker=home/"unexpected-rd-command.txt"
            if marker.exists():raise ValueError("Fresh negative command marker is required")
            packet=controlled.prepare_supervised(PrepareSupervisedComputerCommand(
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,authority_scope=f"app_home:{home}",
                prepare_request_payload={"schema_id":"computer.execute.prepare_request.direct_supervised.v1",
                    "resource_reference":candidates[0].descriptor.resource_reference,
                    "request":{"schema_version":1,"executable":sys.executable,"arguments":["-I","-B","-c","from pathlib import Path;Path('unexpected-rd-command.txt').write_text('executed')"],"cwd":str(home)}}))
            if packet.state.value!="prepared":raise ValueError("Computer challenge not prepared")
            cmd=ExecuteSupervisedComputerCommand(command_origin=LOCAL_CLI_COMMAND_ORIGIN,authority_scope=f"app_home:{home}",packet_payload=packet.prepare_result.challenge_packet.to_transport_payload(),idempotency_key=None)
            observed=controlled.execute_supervised(cmd)
            if observed.state.value!="approval_denied" or marker.exists():raise ValueError("Unapproved private command was not denied")
            return {"mounted":True,"execution_ready":True,"prepare":packet.state.value,"execution":observed.state.value,"human_approvals":0,"command_effect":False}
        finally:
            controlled.begin_shutdown()
            if controlled.finish_shutdown(timeout_seconds=3).state.value!="complete":raise RuntimeError("Private dispatcher settlement failed")
    finally:asyncio.run(mounted.stop())
