"""Foreground saved-Profile conversations through the shared function-tool services."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from contextlib import ExitStack
from dataclasses import asdict
from threading import Event
from uuid import uuid4

from branespace.app.cli.commands.common.administration import (
    parse_positive_cli_int,
    plugin_source_roots_from_args,
)
from branespace.app.cli.sequential.sequential_agent_run_runtime import (
    _SequentialRunLiveSigintControl,
)
from branespace.app.cli.sequential.sequential_agent_runs import (
    _AppendSequentialComputerPredicate,
    _read_bounded_utf8_stdin,
    _sequential_computer_predicates_from_args,
)
from branespace.app.cli.storage.lifetime import run_storage_command, runtime_storage_arguments
from branespace.app.runtime.computer.execution_terminal import (
    open_local_computer_execution_controlling_terminal,
)
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.function_tools.preparation.owner import (
    prepare_function_tool_cli_initial_run,
)
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sessions.context.function_tool_context import (
    prepare_function_tool_cli_turn,
)
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.agents.sessions.lifecycle.submission import (
    submit_function_tool_cli_turn,
)
from branespace.app.services.agents.sessions.personal.storage import (
    personal_execution_storage_from_selection,
)
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
    fail_unpublished_function_tool_turn,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    prepare_function_tool_cli_roles,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.app.services.governance.connections.catalog.authority import RemoteCatalogAuthority
from branespace.app.services.governance.connections.catalog.discovery import RemoteCatalogDiscovery
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnAttachment
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json


def register_run_parser(commands, *, add_home_argument, add_plugin_source_roots_argument):
    parser = commands.add_parser(
        "run-tools",
        help="Run a saved tool Profile in this session, with the prompt read from stdin.",
    )
    parser.add_argument("session_id")
    add_home_argument(parser)
    add_plugin_source_roots_argument(parser)
    parser.add_argument("--preset-id", required=True)
    parser.add_argument("--preset-revision", required=True)
    parser.add_argument("--idempotency-key", required=True)
    parser.add_argument(
        "--response-construction",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Review an explicit response-filter stack before this Run.",
    )
    parser.add_argument(
        "--response-operator",
        dest="response_operator_provider_ids",
        action="append",
        default=argparse.SUPPRESS,
        help="Exact response-filter provider, in execution order.",
    )
    parser.add_argument(
        "--read-request-set",
        help="JSON list of exact typed-read argument sets and maximum call counts to review for this Run.",
    )
    parser.add_argument(
        "--attachment-manifest", help="JSON list of exact imported artifact versions to attach."
    )
    parser.add_argument(
        "--confirm-attachment-egress",
        action="store_true",
        help="Allow these attachments to reach the Profile's selected model.",
    )
    parser.add_argument("--computer-allowance", required=True)
    parser.add_argument("--delegation-lifetime-seconds", required=True)
    for flag, kind, arity, names in (
        (
            "--exact-executable",
            "exact_executable",
            2,
            ("EXECUTABLE", "APPROVAL"),
        ),
        (
            "--advertised-shell",
            "advertised_shell",
            5,
            ("PROFILE", "EXECUTABLE", "REVISION", "DIALECT", "APPROVAL"),
        ),
    ):
        parser.add_argument(
            flag,
            dest="sequential_computer_predicates",
            action=_AppendSequentialComputerPredicate,
            predicate_kind=kind,
            nargs=arity,
            metavar=names,
            help="Append a computer predicate with explicit per_operation or run_delegated approval.",
        )
    parser.set_defaults(func=run)


def run(args, *, selected_storage=None):
    return run_storage_command(
        args,
        _run,
        selector=select_core_storage,
        selected_storage=selected_storage,
    )


def _run(args, *, selected_storage):
    """Keep roles, consent, worker and SIGINT custody on their foreground owner."""
    service = claimed = owner = None
    try:
        prompt = _read_bounded_utf8_stdin()
        attachments = _attachments(args.attachment_manifest)
        read_requests = _read_requests(getattr(args, "read_request_set", None))
        from branespace.app.cli.sequential.sequential_agent_runs import (
            sequential_agent_run_response_construction_selection_from_args,
        )

        construction = sequential_agent_run_response_construction_selection_from_args(args)
        predicates = _sequential_computer_predicates_from_args(args)
        allowance = parse_positive_cli_int(
            "computer allowance", args.computer_allowance, max_value=MAX_EXACT_INTEGER
        )
        lifetime = parse_positive_cli_int(
            "delegation lifetime", args.delegation_lifetime_seconds, max_value=MAX_EXACT_INTEGER
        )
        home, roots = (
            resolve_home(args.home),
            plugin_source_roots_from_args(
                args, storage_provider=selected_storage.plugin_configuration_storage()
            ),
        )
        with ExitStack() as resources:
            mounted = load_and_mount_plugin_runtime(
                home=home,
                plugin_source_roots=roots,
                **runtime_storage_arguments(selected_storage),
            )
            resources.callback(lambda: asyncio.run(mounted.stop()))
            asyncio.run(mounted.start())
            authority = RemoteCatalogAuthority.for_controlling_terminal(
                storage_provider=runtime_storage_provider(home, mounted.loading_result),
                home=home,
                plugin_source_roots=roots,
                mounted_runtime=mounted,
            )
            resources.callback(authority.close)
            catalog = RemoteCatalogDiscovery(
                authority=authority, vault=default_secret_vault_registry()
            )
            resources.callback(catalog.close)
            roles = resources.enter_context(
                prepare_function_tool_cli_roles(
                    home=home,
                    plugin_source_roots=roots,
                    mounted_runtime=mounted,
                    preset_id=args.preset_id,
                    expected_revision=args.preset_revision,
                    predicate_count=len(predicates),
                    computer_allowance=allowance,
                    delegation_lifetime_seconds=lifetime,
                    remote_catalog=catalog,
                )
            )
            execution_storage = personal_execution_storage_from_selection(selected_storage)
            service = AgentSessionService(
                app_home=home,
                plugin_source_roots=roots,
                storage_provider=execution_storage.provider,
                native_stats_repository=execution_storage.statistics,
                execution_storage=execution_storage,
            )
            submitted, claimed = submit_function_tool_cli_turn(
                service=service,
                profile=roles.profile,
                session_id=args.session_id,
                text_blocks=(prompt,),
                generation_id=str(uuid4()),
                idempotency_key=args.idempotency_key,
                attachments=attachments,
                attachment_egress_confirmed=args.confirm_attachment_egress,
            )
            if claimed is None:
                return _print_turn(submitted.turn, duplicate=True)
            _review_missing_grants(resources, roles)
            prepared = prepare_function_tool_cli_turn(
                profile=roles.profile,
                computer=roles.computer,
                memory=roles.memory,
                claimed=claimed,
                computer_predicates=predicates,
                read_requests=read_requests,
                response_construction=None if construction is None else construction.payload,
            )
            if prepared.memory_owner is not None:
                resources.callback(prepared.memory_owner.revoke)
            owner = prepare_function_tool_cli_initial_run(prepared)
            resources.callback(owner.close)
            initialized = owner.present_and_consume()
            if initialized.state.value != "initialized":
                terminal = fail_unpublished_function_tool_turn(
                    service, claimed, unknown=initialized.state.value == "outcome_unknown"
                )
            else:
                resources.callback(initialized.custody.close)
                gates = ComputerExecutionProcessGates()
                resources.callback(gates.finish_shutdown, timeout_seconds=1)
                resources.callback(gates.begin_shutdown)
                interrupt = _SequentialRunLiveSigintControl()
                interrupt.start()
                resources.callback(_settle_interrupt, interrupt)
                cancellation = _CliCancellation(service, claimed)

                def ready(control):
                    cancellation.control = control
                    interrupt.bind_live_cancellation(cancellation)

                terminal = execute_function_tool_cli_turn(
                    initialized.custody, computer_process_gates=gates, live_control_ready=ready
                )
            view = service._turn_view(terminal)
        return _print_turn(view, duplicate=False)
    except Exception, KeyboardInterrupt:
        if service is not None and claimed is not None:
            try:
                terminal = fail_unpublished_function_tool_turn(
                    service,
                    claimed,
                    unknown=owner is not None and owner._consumption_attempted,
                )
                return _print_turn(service._turn_view(terminal), duplicate=False)
            except Exception:
                pass
        print(
            "The tool Run could not start or its outcome could not be read. Inspect the session before retrying.",
            file=sys.stderr,
        )
        return 1


def _review_missing_grants(resources, roles):
    authority = FunctionToolProfileAuthority(
        profile=roles.profile, computer=roles.computer, memory=roles.memory
    )
    resources.callback(authority.close)
    review = authority.inspect()
    if all(item.grant_status == "active" for item in review.requirements):
        return
    phrase = ("AUTHORIZE PROFILE " + review.grant_requirements_snapshot_id).encode("ascii")
    rendering = json.dumps(asdict(review), ensure_ascii=True, indent=2).encode("ascii")
    with open_local_computer_execution_controlling_terminal() as terminal:
        approved = terminal.present_and_confirm_prepared(
            display_bytes=b"Review persistent Profile permissions:\n"
            + rendering
            + b"\nType exactly to authorize: "
            + phrase
            + b"\n",
            expected_phrase=phrase,
            interruption_event=None,
        )
    if approved is not True:
        raise RuntimeError("function_tool_profile_authorization_declined")
    authority.authorize_all(
        grant_requirements_snapshot_id=review.grant_requirements_snapshot_id,
        expected_preset_revision=review.preset_revision,
        idempotency_key=str(uuid4()),
        command_origin="local.cli",
    )


def _read_requests(path):
    if path is None:
        return ()
    with open(path, "rb") as stream:
        value = parse_bounded_json(stream.read(131_073).decode("utf-8"), maximum_bytes=131_072)
    if type(value) is not FrozenJsonArray or not 1 <= len(value) <= 32:
        raise ValueError("tool_read_request_set_invalid")
    return value


def _attachments(path):
    if path is None:
        return ()
    with open(path, "rb") as stream:
        value = parse_bounded_json(stream.read(16_385).decode("utf-8"), maximum_bytes=16_384)
    if type(value) is not FrozenJsonArray or not 1 <= len(value) <= 8:
        raise ValueError
    return tuple(AgentSessionTurnAttachment(**item) for item in value)


class _CliCancellation:
    def __init__(self, service, turn):
        self.service, self.turn = service, turn
        self.control = None
        self.event = Event()

    def interrupt_event_for_owner(self):
        return self.event

    def cancel(self):
        self.service.cancel_turn(
            session_id=self.turn.conversation_id,
            turn_id=self.turn.turn_id,
            command_origin="local.cli",
            authority_scope=f"app_home:{self.service._app_home}",
            idempotency_key=str(uuid4()),
        )
        return self.control.cancel(reason_code="operator_cancelled")


def _settle_interrupt(control):
    if control.settle():
        raise RuntimeError("function_tool_cli_cancellation_cleanup_unavailable")


def _print_turn(turn, *, duplicate):
    print(
        json.dumps(
            {
                "session_id": turn.session_id,
                "turn_id": turn.turn_id,
                "state": turn.state,
                "reason_code": turn.reason_code,
                "job_id": turn.job_id,
                "run_id": turn.run_id,
                "duplicate": duplicate,
                "output": list(turn.output_text_blocks),
                "output_artifacts": [asdict(item) for item in turn.output_artifacts],
            },
            ensure_ascii=True,
            indent=2,
        )
    )
    return 0 if turn.state == "completed" else 1
