"""CLI grammar, normalization, and inspection for ADR-123 sequential Runs."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from branespace.app.cli.presenters.rendering_agents import (
    print_agent_run_inspection_result,
    sanitized_agent_run_inspection_state,
    sanitized_agent_run_output_value,
)
from branespace.app.cli.sequential.function_tool_inspection import (
    add_page_arguments,
    run_function_tool_inspect,
)
from branespace.app.cli.sequential.sequential_agent_run_runtime import (
    invoke_local_cli_sequential_agent_run,
)
from branespace.app.cli.storage.lifetime import run_storage_command
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.core import (
    AgentRunInspectionDispatchReason,
    AgentRunInspectionProfileKind,
    AgentRunInspectionResult,
    ProfileAwareAgentRunInspectionResult,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.cli_approval import (
    approve_sequential_run_challenge_from_local_controlling_terminal,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_MAX_AGENT_REQUEST_BYTES,
    SEQUENTIAL_RUN_MAX_PREPARE_REQUEST_BYTES,
    SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID,
    SequentialRunApprovalDecisionResult,
    SequentialRunApprovalDecisionResultState,
    SequentialRunPrepareRequest,
    validate_sequential_run_approval_decision_result_payload,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contracts import (
    AGENT_RUN_SEQUENTIAL_COMPUTER_PREDICATE_SCHEMA_ID,
    AgentRunSequentialCommandResult,
    AgentRunSequentialCommandResultState,
    revalidate_agent_run_sequential_command_result,
    serialize_agent_run_sequential_command_result,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER
from branespace.kernel.domain.substrate.json_values import to_json_compatible

CommandHandler = Callable[[argparse.Namespace], int]
ParserArgumentAdder = Callable[[argparse.ArgumentParser], None]


@dataclass(frozen=True, slots=True, repr=False)
class _SequentialComputerPredicateSelection:
    predicate_kind: str
    values: tuple[str, ...]

    def __repr__(self) -> str:
        return "<_SequentialComputerPredicateSelection values=redacted>"


class _AppendSequentialComputerPredicate(argparse.Action):
    """Append either predicate shape without losing mixed option order."""

    def __init__(
        self,
        option_strings: list[str],
        dest: str,
        *,
        predicate_kind: str,
        **kwargs: Any,
    ) -> None:
        if predicate_kind not in {"exact_executable", "advertised_shell"}:
            raise ValueError("predicate_kind is unsupported.")
        self._predicate_kind = predicate_kind
        super().__init__(option_strings, dest, **kwargs)

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: Any,
        option_string: str | None = None,
    ) -> None:
        del parser, option_string
        if type(values) is not list or not all(type(value) is str for value in values):
            raise argparse.ArgumentError(self, "computer predicate is invalid")
        selections = tuple(getattr(namespace, self.dest, None) or ())
        setattr(
            namespace,
            self.dest,
            (
                *selections,
                _SequentialComputerPredicateSelection(
                    predicate_kind=self._predicate_kind,
                    values=tuple(values),
                ),
            ),
        )


class _CaptureSequentialResponseConstructionSelection(argparse.Action):
    """Capture only bare enablement and discard any attached value."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: Any,
        option_string: str | None = None,
    ) -> None:
        del parser, option_string
        setattr(namespace, self.dest, values is True)


def register_sequential_agent_run_parsers(
    agent_runs_subcommands: Any,
    *,
    add_home_argument: ParserArgumentAdder,
    add_plugin_source_roots_argument: ParserArgumentAdder,
    run_agent_runs_sequential_invoke: CommandHandler,
    run_agent_runs_sequential_approve: CommandHandler,
    run_agent_runs_inspect: CommandHandler,
) -> None:
    sequential_invoke_description = (
        "Invoke one foreground sequential trusted-host agent Run with the text "
        "request read only from stdin and exact live resource selection through "
        "the controlling terminal."
    )
    sequential_invoke_parser = agent_runs_subcommands.add_parser(
        "sequential-invoke",
        description=sequential_invoke_description,
        help=sequential_invoke_description,
    )
    add_home_argument(sequential_invoke_parser)
    add_plugin_source_roots_argument(sequential_invoke_parser)
    sequential_invoke_parser.add_argument(
        "--agent-provider-id",
        required=True,
        help="Exact active sequential agent provider id to invoke.",
    )
    sequential_invoke_parser.add_argument(
        "--model-provider-id",
        required=True,
        help="Exact active leaf model provider id to bind.",
    )
    sequential_invoke_parser.add_argument(
        "--model-id",
        required=True,
        help="Exact leaf provider model id to bind.",
    )
    sequential_invoke_parser.add_argument(
        "--memory-mode",
        required=True,
        help=(
            "Exact Memory mode: disabled or bound. Disabled forbids Memory "
            "selectors; bound requires all three selectors."
        ),
    )
    sequential_invoke_parser.add_argument(
        "--memory-recall-provider-id",
        default=None,
        help="Exact Recall provider id required only in bound Memory mode.",
    )
    sequential_invoke_parser.add_argument(
        "--memory-observe-provider-id",
        default=None,
        help="Exact Observe provider id required only in bound Memory mode.",
    )
    sequential_invoke_parser.add_argument(
        "--memory-scope-id",
        default=None,
        help="Exact shared Memory scope id required only in bound Memory mode.",
    )
    sequential_invoke_parser.add_argument(
        "--computer-cwd",
        required=True,
        help="Exact absolute computer working-directory spelling to approve.",
    )
    sequential_invoke_parser.add_argument(
        "--exact-executable",
        dest="sequential_computer_predicates",
        action=_AppendSequentialComputerPredicate,
        predicate_kind="exact_executable",
        nargs=2,
        metavar=("EXECUTABLE", "APPROVAL"),
        help=(
            "Append an exact executable predicate and explicit "
            "run_delegated|per_operation approval. May be mixed with "
            "--advertised-shell and repeated up to 16 times."
        ),
    )
    sequential_invoke_parser.add_argument(
        "--advertised-shell",
        dest="sequential_computer_predicates",
        action=_AppendSequentialComputerPredicate,
        predicate_kind="advertised_shell",
        nargs=5,
        metavar=(
            "SHELL_PROFILE_ID",
            "EXECUTABLE",
            "EXECUTABLE_REVISION",
            "DIALECT_ID",
            "APPROVAL",
        ),
        help=(
            "Append an exact advertised-shell descriptor and explicit "
            "run_delegated|per_operation approval. May be mixed with "
            "--exact-executable and repeated up to 16 times."
        ),
    )
    sequential_invoke_parser.add_argument(
        "--computer-allowance",
        required=True,
        help="Explicit positive computer operation allowance, subject to current policy.",
    )
    sequential_invoke_parser.add_argument(
        "--delegation-lifetime-seconds",
        required=True,
        help="Explicit positive delegation lifetime in seconds, subject to current policy.",
    )
    sequential_invoke_parser.add_argument(
        "--response-construction",
        action=_CaptureSequentialResponseConstructionSelection,
        nargs="?",
        const=True,
        default=argparse.SUPPRESS,
        help=(
            "Select the explicit response-construction v2 path. An enabled "
            "selection with no operator providers is the mandatory zero-stage path."
        ),
    )
    sequential_invoke_parser.add_argument(
        "--response-operator-provider-id",
        dest="response_operator_provider_ids",
        action="append",
        default=argparse.SUPPRESS,
        metavar="PROVIDER_ID",
        help=(
            "Append one response-construction operator provider in exact execution "
            "order. Requires --response-construction and may be repeated."
        ),
    )
    sequential_invoke_parser.set_defaults(func=run_agent_runs_sequential_invoke)

    sequential_approve_description = (
        "Approve one challenge packet pasted only through the verified, "
        "no-echo controlling terminal (/dev/tty)."
    )
    sequential_approve_parser = agent_runs_subcommands.add_parser(
        "sequential-approve",
        description=sequential_approve_description,
        help=sequential_approve_description,
    )
    add_home_argument(sequential_approve_parser)
    sequential_approve_parser.set_defaults(func=run_agent_runs_sequential_approve)

    agent_runs_inspect_parser = agent_runs_subcommands.add_parser(
        "inspect",
        help="Inspect one durable agent run through a fresh, bounded read-only connection.",
    )
    agent_runs_inspect_parser.add_argument(
        "job_id",
        help="Exact durable agent-run Job id to inspect.",
    )
    add_home_argument(agent_runs_inspect_parser)
    agent_runs_inspect_parser.add_argument(
        "--after-sequence",
        default="0",
        help="Return sequential Moves strictly after this nonnegative sequence.",
    )
    agent_runs_inspect_parser.add_argument(
        "--page-limit",
        default="256",
        help="Return from 1 through 256 sequential Move items. Defaults to 256.",
    )
    agent_runs_inspect_parser.set_defaults(func=run_agent_runs_inspect)

    function_tool_inspect = agent_runs_subcommands.add_parser(
        "function-tool-inspect",
        help="Inspect durable function-tool Run status and safe receipt metadata.",
    )
    function_tool_inspect.add_argument("job_id")
    add_home_argument(function_tool_inspect)
    add_page_arguments(function_tool_inspect)
    function_tool_inspect.set_defaults(func=run_function_tool_inspect)


def run_agent_runs_sequential_invoke(args: argparse.Namespace, *, selected_storage=None) -> int:
    """Run one trusted local sequential agent invocation in the foreground."""

    if hasattr(args, "response_construction") or hasattr(
        args,
        "response_operator_provider_ids",
    ):
        return _run_agent_runs_sequential_response_construction(
            args, selected_storage=selected_storage
        )

    try:
        request_text = _read_bounded_utf8_stdin()
        prepare_request_for_resource = _sequential_agent_run_prepare_request_binder_from_args(
            args,
            request_text=request_text,
        )
    except OSError, RuntimeError, TypeError, ValueError:
        print("Sequential agent run invocation input is invalid.", file=sys.stderr)
        return 2

    try:
        result = invoke_local_cli_sequential_agent_run(
            home=args.home,
            plugin_source_roots=tuple(args.plugin_source_roots or ()),
            prepare_request_for_resource=prepare_request_for_resource,
            selected_storage=selected_storage,
        )
        if type(result) is not AgentRunSequentialCommandResult:
            raise ValueError("sequential agent Run result is unavailable.")
        result = revalidate_agent_run_sequential_command_result(result)
        output = canonical_json_bytes(serialize_agent_run_sequential_command_result(result)).decode(
            "utf-8"
        )
    except Exception, KeyboardInterrupt:
        print("Sequential agent run invocation is unavailable.", file=sys.stderr)
        return 1
    print(output)
    return 0 if result.state is AgentRunSequentialCommandResultState.SUCCEEDED else 1


def _run_agent_runs_sequential_response_construction(
    args: argparse.Namespace, *, selected_storage=None
) -> int:
    try:
        selection = sequential_agent_run_response_construction_selection_from_args(args)
        if selection is None:
            raise ValueError("selected response construction is absent.")
        request_text = _read_bounded_utf8_stdin()
        prepare_request_for_resource = _sequential_agent_run_prepare_request_binder_from_args(
            args,
            request_text=request_text,
        )
    except OSError, RuntimeError, TypeError, ValueError:
        print("Sequential agent run invocation input is invalid.", file=sys.stderr)
        return 2

    try:
        from branespace.app.cli.sequential.sequential_response_construction_runtime import (
            invoke_local_cli_sequential_response_construction,
        )

        return invoke_local_cli_sequential_response_construction(
            home=args.home,
            plugin_source_roots=tuple(args.plugin_source_roots or ()),
            prepare_request_for_resource=prepare_request_for_resource,
            selected_storage=selected_storage,
            selection=selection,
            output_stream=getattr(sys.stdout, "buffer", None),
            diagnostic_stream=sys.stderr,
        )
    except Exception, KeyboardInterrupt:
        print("Sequential agent run invocation is unavailable.", file=sys.stderr)
        return 1


def sequential_agent_run_response_construction_selection_from_args(
    args: argparse.Namespace,
) -> Any:
    """Normalize presence-selected CLI values to the one exact v2 selection."""

    from branespace.kernel.domain.agents.construction.sequential_response_construction import (
        AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID,
        AgentRunSequentialResponseConstructionSelection,
    )

    if type(args) is not argparse.Namespace:
        raise TypeError("args must be an argparse Namespace.")
    enabled_present = hasattr(args, "response_construction")
    providers_present = hasattr(args, "response_operator_provider_ids")
    if not enabled_present and not providers_present:
        return None
    if not enabled_present or args.response_construction is not True:
        raise ValueError("response construction selection is invalid.")
    provider_ids = args.response_operator_provider_ids if providers_present else []
    if type(provider_ids) is not list or not all(
        type(provider_id) is str for provider_id in provider_ids
    ):
        raise ValueError("response construction providers are invalid.")
    return AgentRunSequentialResponseConstructionSelection(
        {
            "schema_id": AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID,
            "schema_version": 1,
            "operator_provider_ids": provider_ids,
        }
    )


def _read_bounded_utf8_stdin() -> str:
    """Read one request from raw stdin without crossing the public byte bound."""

    binary_stdin = getattr(sys.stdin, "buffer", None)
    if binary_stdin is None:
        raise TypeError("stdin must expose its raw byte stream.")
    request_bytes = binary_stdin.read(SEQUENTIAL_RUN_MAX_AGENT_REQUEST_BYTES + 1)
    if type(request_bytes) is not bytes:
        raise TypeError("stdin raw read must return exact bytes.")
    if not request_bytes or len(request_bytes) > SEQUENTIAL_RUN_MAX_AGENT_REQUEST_BYTES:
        raise ValueError("request text is empty or exceeds its read bound.")
    return request_bytes.decode("utf-8", errors="strict")


def run_agent_runs_sequential_approve(args: argparse.Namespace, *, selected_storage=None) -> int:
    return run_storage_command(
        args,
        _run_agent_runs_sequential_approve,
        selector=select_core_storage,
        selected_storage=selected_storage,
    )


def _run_agent_runs_sequential_approve(args, *, selected_storage):
    """Approve one packet through the service-owned controlling terminal."""

    try:
        result = approve_sequential_run_challenge_from_local_controlling_terminal(
            home=args.home,
            storage_provider=selected_storage.conversation_storage(),
        )
        if type(result) is not SequentialRunApprovalDecisionResult:
            raise ValueError("sequential Run approval result is unavailable.")
        payload = validate_sequential_run_approval_decision_result_payload(result.payload)
        output = canonical_json_bytes(payload).decode("utf-8")
        state = SequentialRunApprovalDecisionResultState(payload["state"])
    except Exception, KeyboardInterrupt:
        print("Sequential agent run approval is unavailable.", file=sys.stderr)
        return 1
    print(output)
    return 0 if state is SequentialRunApprovalDecisionResultState.APPROVED else 1


def run_agent_runs_inspect(args: argparse.Namespace, *, inspector: Callable) -> int:
    try:
        after_sequence, page_limit = agent_run_inspection_paging_from_args(args)
        result = inspector(
            home=args.home,
            job_id=args.job_id,
            after_sequence=after_sequence,
            page_limit=page_limit,
        )
        state = print_profile_aware_agent_run_inspection_result(result)
    except OSError, RuntimeError, TypeError, ValueError:
        print("Agent run inspection failed.", file=sys.stderr)
        return 1

    return (
        0
        if state
        in {
            "interrupted",
            "running",
            "completed",
            "failed",
            "cancelled",
            "outcome_unknown",
        }
        else 1
    )


def sequential_agent_run_prepare_request_from_args(
    args: argparse.Namespace,
    *,
    request_text: str,
    resource_reference: str,
) -> SequentialRunPrepareRequest:
    """Purely bind normalized CLI inputs to one current-generation resource."""

    return _sequential_agent_run_prepare_request_binder_from_args(
        args,
        request_text=request_text,
    )(resource_reference)


def _sequential_agent_run_prepare_request_binder_from_args(
    args: argparse.Namespace,
    *,
    request_text: str,
) -> Callable[[str], SequentialRunPrepareRequest]:
    """Normalize all non-resource inputs before the runtime is mounted."""

    if type(args) is not argparse.Namespace:
        raise TypeError("args must be an argparse Namespace.")
    if type(request_text) is not str or not request_text:
        raise ValueError("request text must be non-empty.")
    computer_predicates = _sequential_computer_predicates_from_args(args)
    computer_allowance = _parse_cli_decimal_integer(
        "computer-allowance",
        args.computer_allowance,
    )
    delegation_lifetime_seconds = _parse_cli_decimal_integer(
        "delegation-lifetime-seconds",
        args.delegation_lifetime_seconds,
    )
    if (
        not 1 <= len(computer_predicates) <= 16
        or computer_allowance > MAX_EXACT_INTEGER
        or delegation_lifetime_seconds > MAX_EXACT_INTEGER
    ):
        raise ValueError("sequential agent Run bounds are invalid.")
    _require_cli_memory_selection(args)
    for value in (
        args.agent_provider_id,
        args.model_provider_id,
        args.model_id,
        args.computer_cwd,
    ):
        if type(value) is not str or not value:
            raise ValueError("sequential agent Run selection is invalid.")

    payload_without_resource = {
        "schema_id": SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID,
        "schema_version": 1,
        "agent_provider_id": args.agent_provider_id,
        "model_provider_id": args.model_provider_id,
        "model_id": args.model_id,
        "presenter_session_id": None,
        "memory_mode": args.memory_mode,
        "memory_recall_provider_id": args.memory_recall_provider_id,
        "memory_observe_provider_id": args.memory_observe_provider_id,
        "memory_scope_id": args.memory_scope_id,
        "computer_cwd": args.computer_cwd,
        "computer_predicates": computer_predicates,
        "computer_allowance": computer_allowance,
        "delegation_lifetime_seconds": delegation_lifetime_seconds,
        "request": {
            "schema_version": 1,
            "goal": [{"type": "text", "text": request_text}],
            "metadata": {},
        },
    }
    _validate_cli_payload_without_resource(payload_without_resource)

    def bind_resource_reference(resource_reference: str) -> SequentialRunPrepareRequest:
        return SequentialRunPrepareRequest(
            {
                **payload_without_resource,
                "resource_reference": resource_reference,
            }
        )

    return bind_resource_reference


def _require_cli_memory_selection(args: argparse.Namespace) -> None:
    selectors = (
        args.memory_recall_provider_id,
        args.memory_observe_provider_id,
        args.memory_scope_id,
    )
    if args.memory_mode == "disabled":
        if any(value is not None for value in selectors):
            raise ValueError("disabled Memory forbids provider selections.")
        return
    if args.memory_mode != "bound" or any(
        type(value) is not str or not value for value in selectors
    ):
        raise ValueError("bound Memory requires every provider selection.")
    for value in selectors:
        _require_cli_unpadded_text(value, maximum=255)


def _validate_cli_payload_without_resource(payload: dict[str, object]) -> None:
    for field_name in ("agent_provider_id", "model_provider_id", "model_id"):
        _require_cli_unpadded_text(payload[field_name], maximum=255)
    _require_cli_unpadded_text(payload["computer_cwd"], maximum=4_096)
    predicates = payload["computer_predicates"]
    if type(predicates) is not list:
        raise ValueError("computer predicates are invalid.")
    executables: set[str] = set()
    for predicate in predicates:
        if type(predicate) is not dict:
            raise ValueError("computer predicate is invalid.")
        executable = _require_cli_unpadded_text(
            predicate.get("executable"),
            maximum=4_096,
        )
        if executable in executables or predicate.get("approval_requirement") not in {
            "run_delegated",
            "per_operation",
        }:
            raise ValueError("computer predicate is invalid.")
        executables.add(executable)
        if predicate.get("predicate_kind") == "advertised_shell":
            for field_name in ("shell_profile_id", "executable_revision", "dialect_id"):
                _require_cli_unpadded_text(predicate.get(field_name), maximum=255)
    validation_payload = {
        **payload,
        "resource_reference": "00000000-0000-4000-8000-000000000000",
    }
    if (
        len(canonical_json_bytes(payload["request"])) > SEQUENTIAL_RUN_MAX_AGENT_REQUEST_BYTES
        or len(canonical_json_bytes(validation_payload)) > SEQUENTIAL_RUN_MAX_PREPARE_REQUEST_BYTES
    ):
        raise ValueError("sequential agent Run request exceeds its canonical bound.")


def _require_cli_unpadded_text(value: object, *, maximum: int) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
        or len(value.encode("utf-8")) > maximum
    ):
        raise ValueError("sequential agent Run text selection is invalid.")
    return value


def agent_run_inspection_paging_from_args(args: argparse.Namespace) -> tuple[int, int]:
    """Normalize the bounded sequential inspection page without touching storage."""

    if type(args) is not argparse.Namespace:
        raise TypeError("args must be an argparse Namespace.")
    after_sequence = _parse_cli_decimal_integer(
        "after-sequence",
        args.after_sequence,
        allow_zero=True,
    )
    page_limit = _parse_cli_decimal_integer("page-limit", args.page_limit)
    if after_sequence > (1 << 63) - 1 or page_limit > 256:
        raise ValueError("agent Run inspection page is out of bounds.")
    return after_sequence, page_limit


def _sequential_computer_predicates_from_args(
    args: argparse.Namespace,
) -> list[dict[str, object]]:
    selections = args.sequential_computer_predicates or ()
    if type(selections) is not tuple:
        raise ValueError("computer predicates are invalid.")
    predicates: list[dict[str, object]] = []
    for ordinal, selection in enumerate(selections, start=1):
        if type(selection) is not _SequentialComputerPredicateSelection:
            raise ValueError("computer predicate selection is invalid.")
        values = selection.values
        common: dict[str, object] = {
            "schema_id": AGENT_RUN_SEQUENTIAL_COMPUTER_PREDICATE_SCHEMA_ID,
            "schema_version": 1,
            "predicate_ordinal": ordinal,
            "approval_requirement": values[-1] if values else None,
            "predicate_kind": selection.predicate_kind,
        }
        if selection.predicate_kind == "exact_executable" and len(values) == 2:
            common["executable"] = values[0]
        elif selection.predicate_kind == "advertised_shell" and len(values) == 5:
            common.update(
                {
                    "shell_profile_id": values[0],
                    "executable": values[1],
                    "executable_revision": values[2],
                    "dialect_id": values[3],
                    "arbitrary_shell_script": True,
                }
            )
        else:
            raise ValueError("computer predicate selection is invalid.")
        predicates.append(common)
    return predicates


def _parse_cli_decimal_integer(
    label: str,
    value: object,
    *,
    allow_zero: bool = False,
) -> int:
    if type(value) is not str or not value or not value.isascii() or not value.isdecimal():
        raise ValueError(f"{label} must be an unsigned decimal integer.")
    parsed = int(value, 10)
    if parsed == 0 and not allow_zero:
        raise ValueError(f"{label} must be positive.")
    return parsed


def print_profile_aware_agent_run_inspection_result(
    result: ProfileAwareAgentRunInspectionResult,
) -> str:
    """Render the established legacy form or exact sequential contract JSON."""

    if type(result) is not ProfileAwareAgentRunInspectionResult:
        raise TypeError("profile-aware agent Run inspection result is invalid.")
    if result.profile_kind is AgentRunInspectionProfileKind.LEGACY:
        legacy = result.legacy_inspection
        if type(legacy) is not AgentRunInspectionResult:
            raise ValueError("legacy agent Run inspection result is invalid.")
        state = sanitized_agent_run_inspection_state(legacy.inspection_state)
        print_agent_run_inspection_result(legacy, state=state)
        return state
    if result.profile_kind is AgentRunInspectionProfileKind.SEQUENTIAL:
        sequential = result.sequential_inspection
        if sequential is None:
            raise ValueError("sequential agent Run inspection result is invalid.")
        print(
            json.dumps(
                to_json_compatible(sequential.to_payload()),
                ensure_ascii=True,
                allow_nan=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        )
        return sequential.classification

    state = (
        "invalid" if result.profile_kind is AgentRunInspectionProfileKind.INVALID else "unavailable"
    )
    reason = _sanitized_agent_run_dispatch_reason(result.reason_code, state=state)
    print(f"Branespace home: {sanitized_agent_run_output_value(result.app_home)}")
    print(f"Agent run inspection: {state}")
    print(f"reason: {reason}")
    print(f"job_id: {sanitized_agent_run_output_value(result.job_id)}")
    print("agent_run_invocation_id: none")
    print("run_id: none")
    print("move_id: none")
    print("child_model_invocation_id: none")
    print("job_state: none")
    print("run_state: none")
    print("move_state: none")
    print("relation_id: none")
    print("outer_trace_event_id: none")
    print("failure_closure_event_id: none")
    print("validation_error_count: 1")
    return state


def _sanitized_agent_run_dispatch_reason(
    reason: AgentRunInspectionDispatchReason | None,
    *,
    state: str,
) -> str:
    safe_reasons = {
        AgentRunInspectionDispatchReason.DATABASE_MISSING,
        AgentRunInspectionDispatchReason.DATABASE_UNAVAILABLE,
        AgentRunInspectionDispatchReason.DATABASE_INCOMPATIBLE,
        AgentRunInspectionDispatchReason.JOB_NOT_FOUND,
        AgentRunInspectionDispatchReason.PROFILE_INVALID,
    }
    if reason in safe_reasons:
        return reason.value
    return "agent_run_profile_invalid" if state == "invalid" else "agent_run_facts_unavailable"
