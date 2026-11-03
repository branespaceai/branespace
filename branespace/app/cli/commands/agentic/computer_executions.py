from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Any

from branespace.app.cli.storage.lifetime import run_storage_command
from branespace.app.runtime.computer.execution_terminal import (
    open_local_computer_execution_controlling_terminal,
)
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.computer_executions.approvals.presenter import (
    LocalComputerExecutionPresenterState,
    approve_prepared_supervised_computer_execution_from_local_controlling_terminal,
    approve_supervised_computer_execution_from_local_controlling_terminal,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
    ComputerExecutionProcessGateShutdownState,
)
from branespace.app.services.computer_executions.direct.commands import (
    DirectSupervisedComputerExecutionService,
)
from branespace.app.services.computer_executions.direct.dtos import (
    ExecuteSupervisedComputerCommand,
    PrepareSupervisedComputerCommand,
    PrepareSupervisedComputerCommandResult,
    PrepareSupervisedComputerCommandState,
)
from branespace.app.services.computer_executions.direct.queries import (
    inspect_computer_execution_operation,
    list_mounted_computer_resources,
)
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.executions.execution_results import (
    revalidate_computer_execution_direct_result,
)
from branespace.kernel.domain.computer.executions.supervision_plans import (
    ComputerExecutionPrepareResult,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_PREPARE_REQUEST_SCHEMA_ID,
    ComputerExecutionDirectResultState,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_REQUEST_SCHEMA_VERSION,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    validate_computer_execution_request_payload,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceInspectionRecord,
    parse_computer_resource_inspection_record,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.json_values import to_json_compatible

_COMPUTER_EXECUTION_SHUTDOWN_TIMEOUT_SECONDS = 5.0
_COMPUTER_RESOURCES_COMMAND = "computer-resources"
_COMPUTER_EXECUTIONS_COMMAND = "computer-executions"
_COMPUTER_RESOURCES_LEAVES = frozenset(("list", "-h", "--help"))
_COMPUTER_EXECUTIONS_LEAVES = frozenset(("execute", "approve", "show", "-h", "--help"))
_SELECTION_PREFIX = b"select "


def register_computer_execution_parsers(
    subcommands: Any,
    *,
    add_home_argument: Callable[[argparse.ArgumentParser], None],
    add_plugin_source_roots_argument: Callable[[argparse.ArgumentParser], None],
) -> None:
    resources_parser = subcommands.add_parser(
        _COMPUTER_RESOURCES_COMMAND,
        description="Inspect safe resources from one mounted plugin-runtime generation.",
        help="Inspect safe resources from one mounted plugin-runtime generation.",
    )
    resource_subcommands = resources_parser.add_subparsers(
        dest="computer_resources_command",
        required=True,
    )
    resources_list_parser = resource_subcommands.add_parser(
        "list",
        help="List safe current-generation computer-resource descriptors.",
    )
    add_home_argument(resources_list_parser)
    add_plugin_source_roots_argument(resources_list_parser)
    resources_list_parser.set_defaults(func=run_computer_resources_list)

    executions_parser = subcommands.add_parser(
        _COMPUTER_EXECUTIONS_COMMAND,
        description="Run and inspect direct supervised computer executions.",
        help="Run and inspect direct supervised computer executions.",
    )
    execution_subcommands = executions_parser.add_subparsers(
        dest="computer_executions_command",
        required=True,
    )
    execute_parser = execution_subcommands.add_parser(
        "execute",
        help="Select, approve, and execute one exact trusted-host request.",
    )
    add_home_argument(execute_parser)
    add_plugin_source_roots_argument(execute_parser)
    execute_parser.add_argument(
        "--executable",
        required=True,
        help="Absolute executable path.",
    )
    execute_parser.add_argument(
        "--cwd",
        required=True,
        help="Absolute working-directory path.",
    )
    execute_parser.add_argument(
        "--argument",
        dest="arguments",
        action="append",
        default=None,
        help="One literal ordered argument excluding argv[0]. May be repeated.",
    )
    execute_parser.set_defaults(func=run_computer_executions_execute)

    approve_parser = execution_subcommands.add_parser(
        "approve",
        help="Approve one pasted HTTP challenge packet on the controlling terminal.",
    )
    add_home_argument(approve_parser)
    approve_parser.set_defaults(func=run_computer_executions_approve)

    show_parser = execution_subcommands.add_parser(
        "show",
        help="Inspect one durable metadata-only computer operation.",
    )
    show_parser.add_argument(
        "operation_id",
        help="Exact durable computer-execution operation id.",
    )
    add_home_argument(show_parser)
    show_parser.set_defaults(func=run_computer_executions_show)


def is_computer_execution_cli_argv(argv: Sequence[str]) -> bool:
    return bool(argv) and argv[0] in {
        _COMPUTER_RESOURCES_COMMAND,
        _COMPUTER_EXECUTIONS_COMMAND,
    }


def has_malformed_computer_execution_leaf(argv: Sequence[str]) -> bool:
    if not is_computer_execution_cli_argv(argv) or len(argv) < 2:
        return False
    if argv[0] == _COMPUTER_RESOURCES_COMMAND:
        return argv[1] not in _COMPUTER_RESOURCES_LEAVES
    return argv[1] not in _COMPUTER_EXECUTIONS_LEAVES


def run_computer_resources_list(args, *, selected_storage=None):
    return run_storage_command(
        args,
        _run_computer_resources_list,
        selector=select_core_storage,
        selected_storage=selected_storage,
    )


def _run_computer_resources_list(args, *, selected_storage):
    mounted_runtime = None
    exit_code = 1
    try:
        app_home = resolve_home(args.home)
        storage_provider = selected_storage.conversation_storage()
        mounted_runtime = load_and_mount_plugin_runtime(
            home=app_home,
            storage_provider=storage_provider,
            plugin_source_roots=_plugin_source_roots(args),
        )
        asyncio.run(mounted_runtime.start())
        records = list_mounted_computer_resources(
            home=app_home,
            storage_provider=storage_provider,
            catalog=mounted_runtime.computer_resources,
        )
        _print_canonical_json(_resource_record_payloads(records))
        exit_code = 0
    except Exception, KeyboardInterrupt:
        _print_fixed_error("Computer resource listing failed.")
    finally:
        if mounted_runtime is not None:
            try:
                asyncio.run(mounted_runtime.stop())
            except Exception, KeyboardInterrupt:
                _print_fixed_error("Computer resource runtime shutdown failed.")
                exit_code = 1
    return exit_code


def run_computer_executions_execute(args, *, selected_storage=None):
    try:
        request_payload = _request_payload_from_args(args)
    except Exception:
        _print_fixed_error("Computer execution request is invalid.")
        return 2
    return run_storage_command(
        args,
        partial(_run_computer_executions_execute, request_payload=request_payload),
        selector=select_core_storage,
        selected_storage=selected_storage,
    )


def _run_computer_executions_execute(args, *, selected_storage, request_payload):
    mounted_runtime = None
    service = None
    exit_code = 1
    try:
        app_home = resolve_home(args.home)
        storage_provider = selected_storage.conversation_storage()
        source_roots = _plugin_source_roots(args)
        mounted_runtime = load_and_mount_plugin_runtime(
            home=app_home,
            storage_provider=storage_provider,
            plugin_source_roots=source_roots,
        )
        asyncio.run(mounted_runtime.start())

        records = list_mounted_computer_resources(
            home=app_home,
            storage_provider=storage_provider,
            catalog=mounted_runtime.computer_resources,
        )
        record_payloads = _resource_record_payloads(records)
        selected_index = _select_current_generation_resource(
            records=records,
            record_payloads=record_payloads,
        )
        selected_record = records[selected_index]
        gates = ComputerExecutionProcessGates()
        service = DirectSupervisedComputerExecutionService(
            app_home=app_home,
            storage_provider=storage_provider,
            catalog=mounted_runtime.computer_resources,
            process_gates=gates,
        )

        prepared = service.prepare_supervised(
            PrepareSupervisedComputerCommand(
                prepare_request_payload={
                    "schema_id": COMPUTER_EXECUTION_PREPARE_REQUEST_SCHEMA_ID,
                    "resource_reference": selected_record.descriptor.resource_reference,
                    "request": request_payload,
                },
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                authority_scope=f"app_home:{app_home}",
            )
        )
        prepare_result = _require_prepared_result(prepared)
        packet_payload = prepare_result.challenge_packet.to_transport_payload()
        presenter_state = (
            approve_prepared_supervised_computer_execution_from_local_controlling_terminal(
                app_home=app_home,
                storage_provider=storage_provider,
                packet_payload=packet_payload,
            )
        )
        if presenter_state is not LocalComputerExecutionPresenterState.APPROVED:
            _print_fixed_error("Computer execution approval failed.")
        else:
            direct_result = revalidate_computer_execution_direct_result(
                service.execute_supervised(
                    ExecuteSupervisedComputerCommand(
                        packet_payload=packet_payload,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        authority_scope=f"app_home:{app_home}",
                        idempotency_key=None,
                    )
                )
            )
            _print_canonical_json(direct_result.to_payload())
            exit_code = (
                0 if direct_result.state is ComputerExecutionDirectResultState.SUCCEEDED else 1
            )
    except Exception, KeyboardInterrupt:
        _print_fixed_error("Computer execution failed.")
    finally:
        if service is not None:
            shutdown_failed = False
            try:
                service.begin_shutdown()
            except Exception, KeyboardInterrupt:
                shutdown_failed = True
            try:
                shutdown = service.finish_shutdown(
                    timeout_seconds=_COMPUTER_EXECUTION_SHUTDOWN_TIMEOUT_SECONDS,
                )
                if shutdown.state is not ComputerExecutionProcessGateShutdownState.COMPLETE:
                    shutdown_failed = True
            except Exception, KeyboardInterrupt:
                shutdown_failed = True
            if shutdown_failed:
                _print_fixed_error("Computer execution shutdown failed.")
                exit_code = 1
        if mounted_runtime is not None:
            try:
                asyncio.run(mounted_runtime.stop())
            except Exception, KeyboardInterrupt:
                _print_fixed_error("Computer resource runtime shutdown failed.")
                exit_code = 1
    return exit_code


def run_computer_executions_approve(args, *, selected_storage=None):
    return run_storage_command(
        args,
        _run_computer_executions_approve,
        selector=select_core_storage,
        selected_storage=selected_storage,
    )


def _run_computer_executions_approve(args, *, selected_storage):
    try:
        state = approve_supervised_computer_execution_from_local_controlling_terminal(
            app_home=resolve_home(args.home),
            storage_provider=selected_storage.conversation_storage(),
        )
    except Exception, KeyboardInterrupt:
        _print_fixed_error("Computer execution approval failed.")
        return 1
    _print_canonical_json({"state": state.value})
    return 0 if state is LocalComputerExecutionPresenterState.APPROVED else 1


def run_computer_executions_show(args, *, selected_storage=None):
    return run_storage_command(
        args,
        _run_computer_executions_show,
        selector=select_core_storage,
        selected_storage=selected_storage,
    )


def _run_computer_executions_show(args, *, selected_storage):
    try:
        inspection = inspect_computer_execution_operation(
            home=resolve_home(args.home),
            storage_provider=selected_storage.conversation_storage(),
            operation_id=args.operation_id,
        )
    except Exception:
        _print_fixed_error("Computer execution inspection failed.")
        return 1
    if inspection is None:
        _print_fixed_error("Computer execution operation was not found.")
        return 1
    _print_canonical_json(inspection.to_payload())
    return 0


def _request_payload_from_args(args: argparse.Namespace) -> dict[str, object]:
    arguments = list(args.arguments or ())
    payload: dict[str, object] = {
        "schema_version": COMPUTER_EXECUTE_REQUEST_SCHEMA_VERSION,
        "executable": args.executable,
        "arguments": arguments,
        "cwd": args.cwd,
    }
    for contract_id in (
        COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    ):
        try:
            validate_computer_execution_request_payload(
                payload,
                contract_id=contract_id,
            )
        except Exception:
            continue
        return payload
    raise ValueError("computer execution request is invalid")


def _select_current_generation_resource(
    *,
    records: tuple[Any, ...],
    record_payloads: list[dict[str, Any]],
) -> int:
    if not records:
        raise RuntimeError("computer resources are unavailable")
    selectable_indexes = tuple(
        index for index, record in enumerate(records) if record.execution_ready
    )
    if not selectable_indexes:
        raise RuntimeError("computer resources are unavailable")
    accepted_phrases = tuple(
        _SELECTION_PREFIX + records[index].descriptor.resource_reference.encode("ascii")
        for index in selectable_indexes
    )
    display_bytes = (
        b"Available computer resources:\n"
        + json.dumps(
            record_payloads,
            ensure_ascii=True,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("ascii")
        + b"\nType exactly: select <resource_reference>\n"
    )
    with open_local_computer_execution_controlling_terminal() as terminal:
        selected_phrase_index = terminal.present_and_select_exact(
            display_bytes=display_bytes,
            accepted_phrases=accepted_phrases,
        )
    if type(selected_phrase_index) is not int or not 0 <= selected_phrase_index < len(
        selectable_indexes
    ):
        raise RuntimeError("computer resource selection is unavailable")
    return selectable_indexes[selected_phrase_index]


def _require_prepared_result(
    value: object,
) -> ComputerExecutionPrepareResult:
    if (
        type(value) is not PrepareSupervisedComputerCommandResult
        or value.state is not PrepareSupervisedComputerCommandState.PREPARED
        or type(value.prepare_result) is not ComputerExecutionPrepareResult
    ):
        raise RuntimeError("computer execution preparation is unavailable")
    return value.prepare_result


def _resource_record_payloads(records: object) -> list[dict[str, Any]]:
    if type(records) is not tuple or len(records) > COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS:
        raise RuntimeError("computer resource listing is unavailable")
    payloads: list[dict[str, Any]] = []
    for record in records:
        if type(record) is not ComputerResourceInspectionRecord:
            raise RuntimeError("computer resource listing is unavailable")
        parsed = parse_computer_resource_inspection_record(record.payload)
        if parsed != record:
            raise RuntimeError("computer resource listing is unavailable")
        payloads.append(dict(to_json_compatible(parsed.payload)))
    return payloads


def _plugin_source_roots(args: argparse.Namespace) -> tuple[Path, ...]:
    return tuple(args.plugin_source_roots or ())


def _print_canonical_json(payload: object) -> None:
    print(canonical_json_bytes(payload).decode("utf-8"))


def _print_fixed_error(message: str) -> None:
    print(message, file=sys.stderr)
