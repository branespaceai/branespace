from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable
from typing import Any

from branespace.app.cli.commands.common.administration import (
    parse_positive_cli_int,
    plugin_source_roots_from_args,
)
from branespace.app.cli.presenters.rendering_values import format_cli_value, yes_no
from branespace.app.cli.sequential.function_tool_inspection import (
    add_page_arguments,
    run_tool_receipts,
)
from branespace.app.cli.storage.lifetime import run_storage_command
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.sessions import (
    AgentSessionConflict,
    AgentSessionError,
    AgentSessionService,
    AgentSessionSummary,
    AgentSessionTurnView,
)
from branespace.app.services.agents.sessions.personal.storage import (
    personal_execution_storage_from_selection,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

ParserArgumentAdder = Callable[[argparse.ArgumentParser], None]


def register_agent_session_parsers(
    subcommands: Any,
    *,
    add_home_argument: ParserArgumentAdder,
    add_plugin_source_roots_argument: ParserArgumentAdder,
) -> None:
    parser = subcommands.add_parser(
        "agent-sessions",
        help="Create, submit, and inspect durable Agentic sessions.",
    )
    commands = parser.add_subparsers(dest="agent_session_command", required=True)
    from branespace.app.cli.sequential.function_tool_run import register_run_parser

    register_run_parser(
        commands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
    )

    list_parser = commands.add_parser("list", help="List durable Agentic sessions.")
    add_home_argument(list_parser)
    add_plugin_source_roots_argument(list_parser)
    list_parser.add_argument("--limit", default="50")
    list_parser.add_argument(
        "--include-archived",
        action="store_true",
        help="Include archived sessions in the result.",
    )
    list_parser.set_defaults(func=run_list)

    create_parser = commands.add_parser("create", help="Create one durable Agentic session.")
    add_home_argument(create_parser)
    add_plugin_source_roots_argument(create_parser)
    create_parser.add_argument("--idempotency-key", required=True)
    create_parser.set_defaults(func=run_create)

    show_parser = commands.add_parser("show", help="Show one session and its durable turns.")
    show_parser.add_argument("session_id")
    add_home_argument(show_parser)
    add_plugin_source_roots_argument(show_parser)
    show_parser.add_argument("--limit", default="100")
    show_parser.add_argument("--after-sequence", default=None)
    show_parser.set_defaults(func=run_show)

    turn_parser = commands.add_parser("turn", help="Show one exact durable session turn.")
    turn_parser.add_argument("session_id")
    turn_parser.add_argument("turn_id")
    add_home_argument(turn_parser)
    add_plugin_source_roots_argument(turn_parser)
    turn_parser.set_defaults(func=run_turn)

    receipts_parser = commands.add_parser(
        "tool-receipts", help="Inspect bounded, durable tool receipt metadata for a turn."
    )
    receipts_parser.add_argument("session_id")
    receipts_parser.add_argument("turn_id")
    add_home_argument(receipts_parser)
    add_page_arguments(receipts_parser)
    receipts_parser.set_defaults(func=run_tool_receipts)

    submit_parser = commands.add_parser(
        "submit",
        help="Durably queue one model-only turn for the Core-owned worker.",
    )
    submit_parser.add_argument("session_id")
    add_home_argument(submit_parser)
    add_plugin_source_roots_argument(submit_parser)
    submit_parser.add_argument("--preset-id", required=True)
    submit_parser.add_argument("--preset-revision", required=True)
    submit_parser.add_argument("--model-id", default=None)
    submit_parser.add_argument(
        "--goal-text",
        dest="goal_text_blocks",
        action="append",
        required=True,
        help="Ordered goal text block. May be repeated.",
    )
    submit_parser.add_argument("--idempotency-key", required=True)
    submit_parser.set_defaults(func=run_submit)

    rename_parser = commands.add_parser("rename", help="Rename one durable Agentic session.")
    rename_parser.add_argument("session_id")
    rename_parser.add_argument("title")
    add_home_argument(rename_parser)
    add_plugin_source_roots_argument(rename_parser)
    rename_parser.add_argument("--idempotency-key", required=True)
    rename_parser.set_defaults(func=run_rename)

    archive_parser = commands.add_parser(
        "archive",
        help="Archive one durable Agentic session without deleting its history.",
    )
    archive_parser.add_argument("session_id")
    add_home_argument(archive_parser)
    add_plugin_source_roots_argument(archive_parser)
    archive_parser.add_argument("--idempotency-key", required=True)
    archive_parser.set_defaults(func=run_archive)

    restore_parser = commands.add_parser("restore", help="Restore one archived session.")
    restore_parser.add_argument("session_id")
    add_home_argument(restore_parser)
    add_plugin_source_roots_argument(restore_parser)
    restore_parser.add_argument("--idempotency-key", required=True)
    restore_parser.set_defaults(func=run_restore)

    cancel_parser = commands.add_parser(
        "cancel",
        help="Request conservative cancellation of one queued or running turn.",
    )
    cancel_parser.add_argument("session_id")
    cancel_parser.add_argument("turn_id")
    add_home_argument(cancel_parser)
    add_plugin_source_roots_argument(cancel_parser)
    cancel_parser.add_argument("--idempotency-key", required=True)
    cancel_parser.set_defaults(func=run_cancel)

    watch_parser = commands.add_parser(
        "watch",
        help="Watch one durable turn until it reaches a terminal state.",
    )
    watch_parser.add_argument("session_id")
    watch_parser.add_argument("turn_id")
    add_home_argument(watch_parser)
    add_plugin_source_roots_argument(watch_parser)
    watch_parser.add_argument("--poll-seconds", default="1.0")
    watch_parser.add_argument(
        "--timeout-seconds",
        default="300.0",
        help="Maximum watch duration; use 0 to wait without a deadline.",
    )
    watch_parser.set_defaults(func=run_watch)


def run_list(args: argparse.Namespace, *, selected_storage=None) -> int:
    return run_storage_command(
        args,
        _run_list,
        selector=select_core_storage,
        selected_storage=selected_storage,
    )


def _run_list(args, *, selected_storage):
    try:
        sessions = _service(args, selected_storage).list_sessions(
            limit=parse_positive_cli_int("limit", args.limit, max_value=100),
            include_archived=args.include_archived,
        )
    except (AgentSessionError, ValueError) as exc:
        return _failed(exc)
    print(f"returned_count: {len(sessions)}")
    for index, session in enumerate(sessions):
        print(f"session_{index}:")
        print_summary(session, prefix="  ")
    if not sessions:
        print("sessions: none")
    return 0


def run_create(args: argparse.Namespace, *, selected_storage=None) -> int:
    return run_storage_command(
        args,
        _run_create,
        selector=select_core_storage,
        selected_storage=selected_storage,
    )


def _run_create(args, *, selected_storage):
    service = _service(args, selected_storage)
    try:
        result = service.create_session(
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            authority_scope=_authority_scope(service),
            idempotency_key=args.idempotency_key,
        )
    except (AgentSessionError, ValueError) as exc:
        return _failed(exc)
    print(f"duplicate: {yes_no(result.duplicate)}")
    print_summary(result.session)
    return 0


def run_show(args: argparse.Namespace, *, selected_storage=None) -> int:
    return run_storage_command(
        args,
        _run_show,
        selector=select_core_storage,
        selected_storage=selected_storage,
    )


def _run_show(args, *, selected_storage):
    try:
        after_sequence = (
            None
            if args.after_sequence is None
            else _parse_nonnegative_cli_int("after-sequence", args.after_sequence)
        )
        view = _service(args, selected_storage).get_session(
            session_id=args.session_id,
            limit=parse_positive_cli_int("limit", args.limit, max_value=100),
            after_sequence=after_sequence,
        )
    except (AgentSessionError, ValueError) as exc:
        return _failed(exc)
    print_summary(view.summary)
    print(f"has_more: {yes_no(view.has_more)}")
    print(f"next_cursor: {format_cli_value(view.next_cursor)}")
    for index, turn in enumerate(view.turns):
        print(f"turn_{index}:")
        print_turn(turn, prefix="  ")
    if not view.turns:
        print("turns: none")
    return 0


def run_turn(args: argparse.Namespace, *, selected_storage=None) -> int:
    return run_storage_command(
        args,
        _run_turn,
        selector=select_core_storage,
        selected_storage=selected_storage,
    )


def _run_turn(args, *, selected_storage):
    try:
        turn = _service(args, selected_storage).get_turn(
            session_id=args.session_id,
            turn_id=args.turn_id,
        )
    except (AgentSessionError, ValueError) as exc:
        return _failed(exc)
    print_turn(turn)
    return 0


def run_submit(args: argparse.Namespace, *, selected_storage=None) -> int:
    return run_storage_command(
        args,
        _run_submit,
        selector=select_core_storage,
        selected_storage=selected_storage,
    )


def _run_submit(args, *, selected_storage):
    service = _service(args, selected_storage)
    try:
        result = service.submit_turn(
            session_id=args.session_id,
            preset_id=args.preset_id,
            preset_revision=args.preset_revision,
            model_id=args.model_id,
            text_blocks=tuple(args.goal_text_blocks),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            authority_scope=_authority_scope(service),
            idempotency_key=args.idempotency_key,
        )
    except (AgentSessionError, ValueError) as exc:
        return _failed(exc)
    print(f"duplicate: {yes_no(result.duplicate)}")
    print_turn(result.turn)
    print("execution: queued for the Core-owned session worker")
    return 0


def run_rename(args: argparse.Namespace, *, selected_storage=None) -> int:
    return run_storage_command(
        args,
        _run_rename,
        selector=select_core_storage,
        selected_storage=selected_storage,
    )


def _run_rename(args, *, selected_storage):
    service = _service(args, selected_storage)
    try:
        result = service.rename_session(
            session_id=args.session_id,
            title=args.title,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            authority_scope=_authority_scope(service),
            idempotency_key=args.idempotency_key,
        )
    except (AgentSessionError, ValueError) as exc:
        return _failed(exc)
    print(f"duplicate: {yes_no(result.duplicate)}")
    print_summary(result.session)
    return 0


def run_archive(args: argparse.Namespace, *, selected_storage=None) -> int:
    return run_storage_command(
        args,
        _run_archive,
        selector=select_core_storage,
        selected_storage=selected_storage,
    )


def _run_archive(args, *, selected_storage):
    return _run_archive_state(args, restore=False, selected_storage=selected_storage)


def run_restore(args: argparse.Namespace, *, selected_storage=None) -> int:
    return run_storage_command(
        args,
        _run_restore,
        selector=select_core_storage,
        selected_storage=selected_storage,
    )


def _run_restore(args, *, selected_storage):
    return _run_archive_state(args, restore=True, selected_storage=selected_storage)


def _run_archive_state(args: argparse.Namespace, *, restore: bool, selected_storage) -> int:
    service = _service(args, selected_storage)
    try:
        command = service.restore_session if restore else service.archive_session
        result = command(
            session_id=args.session_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            authority_scope=_authority_scope(service),
            idempotency_key=args.idempotency_key,
        )
    except (AgentSessionError, ValueError) as exc:
        return _failed(exc)
    print(f"duplicate: {yes_no(result.duplicate)}")
    print_summary(result.session)
    return 0


def run_cancel(args: argparse.Namespace, *, selected_storage=None) -> int:
    return run_storage_command(
        args,
        _run_cancel,
        selector=select_core_storage,
        selected_storage=selected_storage,
    )


def _run_cancel(args, *, selected_storage):
    service = _service(args, selected_storage)
    try:
        result = service.cancel_turn(
            session_id=args.session_id,
            turn_id=args.turn_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            authority_scope=_authority_scope(service),
            idempotency_key=args.idempotency_key,
        )
    except (AgentSessionError, ValueError) as exc:
        return _failed(exc)
    print(f"duplicate: {yes_no(result.duplicate)}")
    print_turn(result.turn)
    return 0


def run_watch(args: argparse.Namespace, *, selected_storage=None) -> int:
    return run_storage_command(
        args,
        _run_watch,
        selector=select_core_storage,
        selected_storage=selected_storage,
    )


def _run_watch(args, *, selected_storage):
    try:
        poll_seconds = _parse_bounded_seconds(
            "poll-seconds",
            args.poll_seconds,
            minimum=0.1,
            maximum=60.0,
        )
        timeout_seconds = _parse_bounded_seconds(
            "timeout-seconds",
            args.timeout_seconds,
            minimum=0.0,
            maximum=86_400.0,
        )
        service = _service(args, selected_storage)
        started = time.monotonic()
        last_revision = 0
        while True:
            turn = service.get_turn(session_id=args.session_id, turn_id=args.turn_id)
            if turn.revision != last_revision:
                print_turn(turn)
                last_revision = turn.revision
            if turn.state in {"cancelled", "completed", "failed", "outcome_unknown"}:
                return 0
            if 0.0 < timeout_seconds <= time.monotonic() - started:
                print(
                    "Agentic session watch timed out; Core work was not cancelled.", file=sys.stderr
                )
                return 2
            time.sleep(poll_seconds)
    except (AgentSessionError, ValueError) as exc:
        return _failed(exc)


def print_summary(value: AgentSessionSummary, *, prefix: str = "") -> None:
    for label, item in (
        ("session_id", value.session_id),
        ("title", value.title),
        ("archived", value.archived),
        ("revision", value.revision),
        ("turn_count", value.turn_count),
        ("latest_turn_id", value.latest_turn_id),
        ("latest_turn_state", value.latest_turn_state),
        ("active_turn_id", value.active_turn_id),
        ("active_turn_state", value.active_turn_state),
        ("created_at", value.created_at),
        ("updated_at", value.updated_at),
    ):
        print(f"{prefix}{label}: {format_cli_value(item)}")


def print_turn(value: AgentSessionTurnView, *, prefix: str = "") -> None:
    selection = value.selection
    for label, item in (
        ("turn_id", value.turn_id),
        ("session_id", value.session_id),
        ("state", value.state),
        ("reason_code", value.reason_code),
        ("reason", value.reason),
        ("profile", selection.preset_display_name),
        ("preset_id", selection.preset_id),
        ("preset_revision", selection.preset_revision),
        ("model_id", selection.model_id),
        ("agent_run_invocation_id", value.agent_run_invocation_id),
        ("job_id", value.job_id),
        ("run_id", value.run_id),
        ("move_id", value.move_id),
        ("created_at", value.created_at),
        ("updated_at", value.updated_at),
    ):
        print(f"{prefix}{label}: {format_cli_value(item)}")
    _print_text_blocks("submitted_text", value.submitted_text_blocks, prefix=prefix)
    _print_text_blocks("output_text", value.output_text_blocks, prefix=prefix)


def _print_text_blocks(label: str, values: tuple[str, ...], *, prefix: str) -> None:
    if not values:
        print(f"{prefix}{label}: none")
        return
    print(f"{prefix}{label}:")
    for value in values:
        print(f"{prefix}  {value}")


def _service(args: argparse.Namespace, selected_storage) -> AgentSessionService:
    execution_storage = personal_execution_storage_from_selection(selected_storage)
    return AgentSessionService(
        app_home=resolve_home(args.home),
        plugin_source_roots=plugin_source_roots_from_args(
            args, storage_provider=selected_storage.plugin_configuration_storage()
        ),
        storage_provider=execution_storage.provider,
        native_stats_repository=execution_storage.statistics,
        execution_storage=execution_storage,
    )


def _authority_scope(service: AgentSessionService) -> str:
    return f"app_home:{service.app_home}"


def _parse_nonnegative_cli_int(label: str, value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ValueError(f"{label} must be an integer.") from exc
    if not 0 <= parsed <= 2**63 - 1:
        raise ValueError(f"{label} must be between 0 and {2**63 - 1}.")
    return parsed


def _parse_bounded_seconds(
    label: str,
    value: str,
    *,
    minimum: float,
    maximum: float,
) -> float:
    try:
        parsed = float(value)
    except ValueError as exc:
        raise ValueError(f"{label} must be a number.") from exc
    if not minimum <= parsed <= maximum:
        raise ValueError(f"{label} must be between {minimum} and {maximum}.")
    return parsed


def _failed(exc: Exception) -> int:
    label = "rejected" if isinstance(exc, AgentSessionConflict) else "unavailable"
    print(f"Agentic session {label}: {exc}", file=sys.stderr)
    return 1


STORAGE_COMMANDS = (
    run_list,
    run_create,
    run_show,
    run_turn,
    run_submit,
    run_rename,
    run_archive,
    run_restore,
    run_cancel,
    run_watch,
)
