from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from typing import Any

from branespace.app.cli.commands.common.administration import plugin_source_roots_from_args
from branespace.app.cli.presenters.rendering_memory import (
    memory_revectorization_cancel_cli_succeeded,
    memory_revectorization_start_cli_succeeded,
    print_memory_revectorization_cancel_result,
    print_memory_revectorization_start_result,
    print_memory_revectorization_status_result,
)
from branespace.app.cli.storage.lifetime import run_storage_command
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.memory.revectorizations import (
    MemoryRevectorizationCancelResult,
    MemoryRevectorizationStartResult,
    MemoryRevectorizationStatusResult,
    cancel_and_drive_memory_revectorization_from_local_operator,
    get_memory_revectorization_status,
    start_and_drive_memory_revectorization_from_local_operator,
)

CommandHandler = Callable[[argparse.Namespace], int]
ParserArgumentAdder = Callable[[argparse.ArgumentParser], None]


def register_memory_parsers(
    subcommands: Any,
    *,
    add_home_argument: ParserArgumentAdder,
    add_plugin_source_roots_argument: ParserArgumentAdder,
    run_memory_revectorize_start: CommandHandler,
    run_memory_revectorize_cancel: CommandHandler,
    run_memory_revectorize_status: CommandHandler,
) -> None:
    memory_parser = subcommands.add_parser(
        "memory",
        description="Run trusted local Memory operations.",
        help="Run trusted local Memory operations.",
    )
    memory_subcommands = memory_parser.add_subparsers(
        dest="memory_command",
        required=True,
    )
    memory_revectorize_parser = memory_subcommands.add_parser(
        "revectorize",
        help="Start, cancel, or inspect durable Memory revectorization.",
    )
    memory_revectorize_subcommands = memory_revectorize_parser.add_subparsers(
        dest="memory_revectorize_command",
        required=True,
    )

    memory_revectorize_start_parser = memory_revectorize_subcommands.add_parser(
        "start",
        help="Start and foreground-drive one durable Memory revectorization Job.",
    )
    add_home_argument(memory_revectorize_start_parser)
    add_plugin_source_roots_argument(memory_revectorize_start_parser)
    memory_revectorize_start_parser.add_argument(
        "--memory-provider-id",
        required=True,
        help="Exact active Memory provider id whose corpus should be revectorized.",
    )
    memory_revectorize_start_parser.add_argument(
        "--memory-scope-id",
        required=True,
        help="Exact Memory scope id whose active generation should be revectorized.",
    )
    memory_revectorize_start_parser.add_argument(
        "--expected-settings-revision",
        required=True,
        help="Exact desired Memory settings revision expected by this start.",
    )
    memory_revectorize_start_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who started revectorization.",
    )
    memory_revectorize_start_parser.add_argument(
        "--preview",
        action="store_true",
        help="Inspect the collection and target without creating a Job or invoking embeddings.",
    )
    memory_revectorize_start_parser.add_argument(
        "--approved-rebuild-digest",
        default=None,
        help="Approve the exact digest from --preview, including collection egress and model authority.",
    )
    memory_revectorize_start_parser.set_defaults(func=run_memory_revectorize_start)

    memory_revectorize_cancel_parser = memory_revectorize_subcommands.add_parser(
        "cancel",
        help="Cancel and foreground-drive one durable Memory revectorization Job.",
    )
    memory_revectorize_cancel_parser.add_argument(
        "job_id",
        help="Exact durable Memory revectorization Job id to cancel.",
    )
    add_home_argument(memory_revectorize_cancel_parser)
    add_plugin_source_roots_argument(memory_revectorize_cancel_parser)
    memory_revectorize_cancel_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who requested cancellation.",
    )
    memory_revectorize_cancel_parser.set_defaults(func=run_memory_revectorize_cancel)

    memory_revectorize_status_parser = memory_revectorize_subcommands.add_parser(
        "status",
        help="Inspect one durable Memory revectorization Job without loading plugins.",
    )
    memory_revectorize_status_parser.add_argument(
        "job_id",
        help="Exact durable Memory revectorization Job id to inspect.",
    )
    add_home_argument(memory_revectorize_status_parser)
    memory_revectorize_status_parser.set_defaults(func=run_memory_revectorize_status)


def run_memory_revectorize_start(args, *, selected_storage=None):
    return run_storage_command(
        args,
        _run_memory_revectorize_start,
        selector=select_core_storage,
        selected_storage=selected_storage,
    )


def _run_memory_revectorize_start(args, *, selected_storage):
    source_roots = plugin_source_roots_from_args(
        args, storage_provider=selected_storage.plugin_configuration_storage()
    )
    try:
        selected = selected_storage
        result, status = start_and_drive_memory_revectorization_from_local_operator(
            storage_provider=selected.conversation_storage(),
            native_vector_layouts=selected.memory_native_vector_layouts(),
            home=args.home,
            memory_provider_id=args.memory_provider_id,
            memory_scope_id=args.memory_scope_id,
            expected_settings_revision=args.expected_settings_revision,
            plugin_source_roots=source_roots,
            actor_id=args.actor_id,
            **({"preview_only": True} if getattr(args, "preview", False) else {}),
            **(
                {"approved_rebuild_digest": args.approved_rebuild_digest}
                if getattr(args, "approved_rebuild_digest", None) is not None
                else {}
            ),
        )
    except Exception:
        print("Memory revectorization start failed.", file=sys.stderr)
        return 1
    if type(result) is not MemoryRevectorizationStartResult or (
        status is not None and type(status) is not MemoryRevectorizationStatusResult
    ):
        print("Memory revectorization start failed.", file=sys.stderr)
        return 1
    print_memory_revectorization_start_result(result)
    if status is not None:
        print_memory_revectorization_status_result(status)
    elif result.job_id is not None and result.job_state in {"queued", "running"}:
        print("Memory revectorization foreground drive unavailable.", file=sys.stderr)
    return (
        0
        if result.result_state in {"ready", "compatible"}
        or memory_revectorization_start_cli_succeeded(result, status=status)
        else 1
    )


def run_memory_revectorize_cancel(args, *, selected_storage=None):
    return run_storage_command(
        args,
        _run_memory_revectorize_cancel,
        selector=select_core_storage,
        selected_storage=selected_storage,
    )


def _run_memory_revectorize_cancel(args, *, selected_storage):
    source_roots = plugin_source_roots_from_args(
        args, storage_provider=selected_storage.plugin_configuration_storage()
    )
    try:
        selected = selected_storage
        result, status = cancel_and_drive_memory_revectorization_from_local_operator(
            storage_provider=selected.conversation_storage(),
            native_vector_layouts=selected.memory_native_vector_layouts(),
            home=args.home,
            job_id=args.job_id,
            plugin_source_roots=source_roots,
            actor_id=args.actor_id,
        )
    except Exception:
        print("Memory revectorization cancellation failed.", file=sys.stderr)
        return 1
    if type(result) is not MemoryRevectorizationCancelResult or (
        status is not None and type(status) is not MemoryRevectorizationStatusResult
    ):
        print("Memory revectorization cancellation failed.", file=sys.stderr)
        return 1
    print_memory_revectorization_cancel_result(result)
    if status is not None:
        print_memory_revectorization_status_result(status)
    elif result.job_id is not None and result.job_state in {"queued", "running"}:
        print("Memory revectorization foreground drive unavailable.", file=sys.stderr)
    return 0 if memory_revectorization_cancel_cli_succeeded(result, status=status) else 1


def run_memory_revectorize_status(args, *, selected_storage=None):
    return run_storage_command(
        args,
        _run_memory_revectorize_status,
        selector=select_core_storage,
        selected_storage=selected_storage,
    )


def _run_memory_revectorize_status(args, *, selected_storage):
    try:
        result = get_memory_revectorization_status(
            storage_provider=selected_storage.conversation_storage(),
            app_home=args.home,
            job_id=args.job_id,
        )
    except Exception:
        print("Memory revectorization status failed.", file=sys.stderr)
        return 1
    if type(result) is not MemoryRevectorizationStatusResult:
        print("Memory revectorization status failed.", file=sys.stderr)
        return 1
    print_memory_revectorization_status_result(result)
    return 0 if result.result_state == "found" else 1
