from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from typing import Any

import branespace.app.services.agent_runs.memory_aware as memory_agent_runs
from branespace.app.cli.administration import (
    parse_positive_cli_int,
    plugin_source_roots_from_args,
)
from branespace.app.cli.rendering_agents import (
    print_agent_run_authority_command_result,
    print_agent_run_inspection_result,
    print_agent_run_invocation_result,
    print_local_model_inference_result,
    print_memory_aware_agent_run_authority_result,
    print_model_embedding_authority_command_result,
    print_model_inference_authority_command_result,
    print_model_provider_options_result,
    sanitized_agent_run_inspection_state,
)
from branespace.app.services.agent_runs.core import (
    grant_agent_run_authority,
    inspect_agent_run,
    invoke_agent_run,
    invoke_agent_run_from_local_operator,
    revoke_agent_run_authority,
)
from branespace.app.services.agent_runs.memory_aware import (
    grant_memory_aware_agent_run_observe_authority_in_foreground,
    grant_memory_aware_agent_run_recall_authority_in_foreground,
    invoke_memory_aware_agent_run_in_foreground_from_local_operator,
    revoke_memory_aware_agent_run_observe_authority_in_foreground,
    revoke_memory_aware_agent_run_recall_authority_in_foreground,
)
from branespace.app.services.capabilities.invocation_traces import TRACE_FAILED_STATE
from branespace.app.services.models.embedding import (
    grant_model_embedding_authority,
    revoke_model_embedding_authority,
)
from branespace.app.services.models.inference import (
    LocalModelInferenceInvocationResult,
    ModelInferenceAuthorityCommandError,
    grant_model_inference_authority,
    invoke_local_model_inference,
    revoke_model_inference_authority,
)
from branespace.app.services.models.provider_options import (
    MODEL_PROVIDER_OPTIONS_MAX_OPTIONS,
    list_model_provider_options_from_local_operator,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

CommandHandler = Callable[[argparse.Namespace], int]
ParserArgumentAdder = Callable[[argparse.ArgumentParser], None]


def register_agent_run_parsers(
    subcommands: Any,
    *,
    add_home_argument: ParserArgumentAdder,
    add_plugin_source_roots_argument: ParserArgumentAdder,
    add_agent_run_authority_arguments: ParserArgumentAdder,
    add_memory_aware_agent_run_profile_arguments: ParserArgumentAdder,
    add_memory_aware_agent_run_authority_arguments: ParserArgumentAdder,
    run_agent_runs_invoke: CommandHandler,
    run_agent_runs_inspect: CommandHandler,
    run_agent_runs_authority_grant: CommandHandler,
    run_agent_runs_authority_revoke: CommandHandler,
    run_memory_aware_agent_run_invoke: CommandHandler,
    run_memory_aware_agent_run_authority_grant: CommandHandler,
    run_memory_aware_agent_run_authority_revoke: CommandHandler,
) -> None:
    agent_runs_parser = subcommands.add_parser(
        "agent-runs",
        description="Invoke and authorize bounded agent runs through trusted local commands.",
        help="Invoke and authorize bounded agent runs through trusted local commands.",
    )
    agent_runs_subcommands = agent_runs_parser.add_subparsers(
        dest="agent_runs_command",
        required=True,
    )
    agent_runs_invoke_parser = agent_runs_subcommands.add_parser(
        "invoke",
        help="Invoke one bounded agent run through the trusted local CLI path.",
    )
    add_home_argument(agent_runs_invoke_parser)
    add_plugin_source_roots_argument(agent_runs_invoke_parser)
    agent_runs_invoke_parser.add_argument(
        "--caller-plugin-id",
        help=(
            "Optional real caller plugin id for plugin-delegated invocation. "
            "Omit for a direct local-operator attempt."
        ),
    )
    agent_runs_invoke_parser.add_argument(
        "--agent-provider-id",
        required=True,
        help="Explicit active agent provider id to invoke.",
    )
    agent_runs_invoke_parser.add_argument(
        "--model-provider-id",
        required=True,
        help="Explicit active leaf model provider id to bind.",
    )
    agent_runs_invoke_parser.add_argument(
        "--model-id",
        required=True,
        help="Exact leaf provider model id to bind.",
    )
    agent_runs_invoke_parser.add_argument(
        "--goal-text",
        dest="goal_text_blocks",
        action="append",
        required=True,
        help="Ordered goal text block. May be repeated.",
    )
    agent_runs_invoke_parser.set_defaults(func=run_agent_runs_invoke)

    agent_runs_inspect_parser = agent_runs_subcommands.add_parser(
        "inspect",
        help="Inspect one durable agent run through a fresh read-only connection.",
    )
    agent_runs_inspect_parser.add_argument(
        "job_id",
        help="Exact durable agent-run Job id to inspect.",
    )
    add_home_argument(agent_runs_inspect_parser)
    agent_runs_inspect_parser.set_defaults(func=run_agent_runs_inspect)

    agent_runs_authority_parser = agent_runs_subcommands.add_parser(
        "authority",
        help="Grant or revoke exact trusted local agent-run authority.",
    )
    agent_runs_authority_subcommands = agent_runs_authority_parser.add_subparsers(
        dest="agent_runs_authority_command",
        required=True,
    )
    agent_runs_authority_grant_parser = agent_runs_authority_subcommands.add_parser(
        "grant",
        help="Grant exact authority for one caller, agent provider, and leaf model.",
    )
    add_agent_run_authority_arguments(agent_runs_authority_grant_parser)
    agent_runs_authority_grant_parser.set_defaults(func=run_agent_runs_authority_grant)

    agent_runs_authority_revoke_parser = agent_runs_authority_subcommands.add_parser(
        "revoke",
        help="Revoke exact authority for one caller, agent provider, and leaf model.",
    )
    add_agent_run_authority_arguments(agent_runs_authority_revoke_parser)
    agent_runs_authority_revoke_parser.set_defaults(func=run_agent_runs_authority_revoke)

    memory_aware_agent_run_parser = agent_runs_subcommands.add_parser(
        "memory-aware-invoke",
        help="Invoke one Memory-aware agent run with the prompt read only from stdin.",
    )
    add_memory_aware_agent_run_profile_arguments(memory_aware_agent_run_parser)
    memory_aware_agent_run_parser.set_defaults(func=run_memory_aware_agent_run_invoke)

    memory_agent_authority_parser = agent_runs_subcommands.add_parser(
        "memory-authority",
        help="Grant or revoke one exact Memory-aware agent-run lane.",
    )
    memory_agent_authority_subcommands = memory_agent_authority_parser.add_subparsers(
        dest="memory_agent_authority_command",
        required=True,
    )
    memory_agent_authority_grant_parser = memory_agent_authority_subcommands.add_parser(
        "grant",
        help="Grant one exact Recall or Observe lane in a complete Memory-aware profile.",
    )
    add_memory_aware_agent_run_authority_arguments(memory_agent_authority_grant_parser)
    memory_agent_authority_grant_parser.set_defaults(
        func=run_memory_aware_agent_run_authority_grant
    )
    memory_agent_authority_revoke_parser = memory_agent_authority_subcommands.add_parser(
        "revoke",
        help="Revoke one exact Recall or Observe lane in a complete Memory-aware profile.",
    )
    add_memory_aware_agent_run_authority_arguments(memory_agent_authority_revoke_parser)
    memory_agent_authority_revoke_parser.set_defaults(
        func=run_memory_aware_agent_run_authority_revoke
    )


def register_model_parsers(
    subcommands: Any,
    *,
    add_home_argument: ParserArgumentAdder,
    add_plugin_source_roots_argument: ParserArgumentAdder,
    add_model_embedding_authority_arguments: ParserArgumentAdder,
    run_model_provider_options_list: CommandHandler,
    run_model_inference_invoke: CommandHandler,
    run_model_inference_authority_grant: CommandHandler,
    run_model_inference_authority_revoke: CommandHandler,
    run_model_embedding_authority_grant: CommandHandler,
    run_model_embedding_authority_revoke: CommandHandler,
) -> None:
    model_provider_options_parser = subcommands.add_parser(
        "model-provider-options",
        description="List transient model options from one exact active provider.",
        help="List transient model options from one exact active provider.",
    )
    model_provider_options_subcommands = model_provider_options_parser.add_subparsers(
        dest="model_provider_options_command",
        required=True,
    )
    model_provider_options_list_parser = model_provider_options_subcommands.add_parser(
        "list",
        help="List bounded model.infer or model.embed options without invoking a model.",
    )
    add_home_argument(model_provider_options_list_parser)
    add_plugin_source_roots_argument(model_provider_options_list_parser)
    model_provider_options_list_parser.add_argument(
        "--provider-id",
        required=True,
        help="Exact active model provider id to inspect.",
    )
    model_provider_options_list_parser.add_argument(
        "--max-options",
        default=str(MODEL_PROVIDER_OPTIONS_MAX_OPTIONS),
        help=(f"Maximum options to return. Defaults to {MODEL_PROVIDER_OPTIONS_MAX_OPTIONS}."),
    )
    model_provider_options_list_parser.set_defaults(func=run_model_provider_options_list)

    model_inference_parser = subcommands.add_parser(
        "model-inference",
        description="Invoke models through trusted local model inference commands.",
        help="Invoke models through trusted local model inference commands.",
    )
    model_inference_subcommands = model_inference_parser.add_subparsers(
        dest="model_inference_command",
        required=True,
    )
    model_inference_invoke_parser = model_inference_subcommands.add_parser(
        "invoke",
        help="Invoke a model provider through the trusted local CLI path.",
    )
    add_home_argument(model_inference_invoke_parser)
    add_plugin_source_roots_argument(model_inference_invoke_parser)
    model_inference_invoke_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id requesting model inference.",
    )
    model_inference_invoke_parser.add_argument(
        "--provider-id",
        required=True,
        help="Active model provider id to invoke.",
    )
    model_inference_invoke_parser.add_argument(
        "--model-id",
        required=True,
        help="Provider model id to request.",
    )
    model_inference_invoke_parser.add_argument(
        "--input-text",
        default=None,
        help="Text input to send. If omitted, stdin is read.",
    )
    model_inference_invoke_parser.set_defaults(func=run_model_inference_invoke)

    model_inference_authority_parser = model_inference_subcommands.add_parser(
        "authority",
        help="Grant or revoke trusted local model provider authority.",
    )
    model_inference_authority_subcommands = model_inference_authority_parser.add_subparsers(
        dest="model_inference_authority_command",
        required=True,
    )
    model_inference_authority_grant_parser = model_inference_authority_subcommands.add_parser(
        "grant",
        help="Grant exact authority for one caller, provider, and model.",
    )
    add_home_argument(model_inference_authority_grant_parser)
    add_plugin_source_roots_argument(model_inference_authority_grant_parser)
    model_inference_authority_grant_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id receiving model inference authority.",
    )
    model_inference_authority_grant_parser.add_argument(
        "--provider-id",
        required=True,
        help="Active model provider id to authorize.",
    )
    model_inference_authority_grant_parser.add_argument(
        "--model-id",
        required=True,
        help="Exact provider model id to authorize.",
    )
    model_inference_authority_grant_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who granted authority.",
    )
    model_inference_authority_grant_parser.set_defaults(func=run_model_inference_authority_grant)

    model_inference_authority_revoke_parser = model_inference_authority_subcommands.add_parser(
        "revoke",
        help="Revoke exact authority for one caller, provider, and model.",
    )
    add_home_argument(model_inference_authority_revoke_parser)
    add_plugin_source_roots_argument(model_inference_authority_revoke_parser)
    model_inference_authority_revoke_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id whose model inference authority should be revoked.",
    )
    model_inference_authority_revoke_parser.add_argument(
        "--provider-id",
        required=True,
        help="Active model provider id whose authority should be revoked.",
    )
    model_inference_authority_revoke_parser.add_argument(
        "--model-id",
        required=True,
        help="Exact provider model id whose authority should be revoked.",
    )
    model_inference_authority_revoke_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who revoked authority.",
    )
    model_inference_authority_revoke_parser.set_defaults(func=run_model_inference_authority_revoke)

    model_embedding_parser = subcommands.add_parser(
        "model-embedding",
        description="Authorize exact model embedding providers through trusted local commands.",
        help="Authorize exact model embedding providers through trusted local commands.",
    )
    model_embedding_subcommands = model_embedding_parser.add_subparsers(
        dest="model_embedding_command",
        required=True,
    )
    model_embedding_authority_parser = model_embedding_subcommands.add_parser(
        "authority",
        help="Grant or revoke exact model embedding authority.",
    )
    model_embedding_authority_subcommands = model_embedding_authority_parser.add_subparsers(
        dest="model_embedding_authority_command",
        required=True,
    )
    model_embedding_authority_grant_parser = model_embedding_authority_subcommands.add_parser(
        "grant",
        help="Grant exact model embedding authority to one caller plugin.",
    )
    add_model_embedding_authority_arguments(model_embedding_authority_grant_parser)
    model_embedding_authority_grant_parser.set_defaults(func=run_model_embedding_authority_grant)
    model_embedding_authority_revoke_parser = model_embedding_authority_subcommands.add_parser(
        "revoke",
        help="Revoke exact model embedding authority from one caller plugin.",
    )
    add_model_embedding_authority_arguments(model_embedding_authority_revoke_parser)
    model_embedding_authority_revoke_parser.set_defaults(func=run_model_embedding_authority_revoke)


def run_agent_runs_invoke(args: argparse.Namespace) -> int:
    try:
        arguments = {
            "home": args.home,
            "request_payload": agent_run_request_payload_from_args(args),
            "agent_provider_id": args.agent_provider_id,
            "model_provider_id": args.model_provider_id,
            "model_id": args.model_id,
            "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
            "plugin_source_roots": plugin_source_roots_from_args(args),
        }
        if args.caller_plugin_id is None:
            result = invoke_agent_run_from_local_operator(**arguments)
        else:
            result = invoke_agent_run(
                caller_plugin_id=args.caller_plugin_id,
                **arguments,
            )
    except OSError, RuntimeError, ValueError:
        print("Agent run invocation failed.", file=sys.stderr)
        return 1

    print_agent_run_invocation_result(result)
    return 0 if result.invocation_state == "succeeded" else 1


def run_agent_runs_inspect(args: argparse.Namespace) -> int:
    try:
        result = inspect_agent_run(home=args.home, job_id=args.job_id)
    except OSError, RuntimeError, ValueError:
        print("Agent run inspection failed.", file=sys.stderr)
        return 1

    state = sanitized_agent_run_inspection_state(result.inspection_state)
    print_agent_run_inspection_result(result, state=state)
    return 0 if state in {"interrupted", "completed", "failed"} else 1


def run_agent_runs_authority_grant(args: argparse.Namespace) -> int:
    return run_agent_runs_authority_command(args, operation="grant")


def run_agent_runs_authority_revoke(args: argparse.Namespace) -> int:
    return run_agent_runs_authority_command(args, operation="revoke")


def run_agent_runs_authority_command(
    args: argparse.Namespace,
    *,
    operation: str,
) -> int:
    command = grant_agent_run_authority if operation == "grant" else revoke_agent_run_authority
    try:
        result = command(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            agent_provider_id=args.agent_provider_id,
            model_provider_id=args.model_provider_id,
            model_id=args.model_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=plugin_source_roots_from_args(args),
            actor_id=args.actor_id,
        )
    except OSError, RuntimeError, ValueError:
        print(f"Agent run authority {operation} failed.", file=sys.stderr)
        return 1

    print_agent_run_authority_command_result(result)
    return 0


def run_memory_aware_agent_run_invoke(args: argparse.Namespace) -> int:
    try:
        prompt = sys.stdin.read()
        if not prompt:
            raise ValueError
        profile_plan = memory_aware_agent_run_profile_from_args(args)
        request_payload = {
            "schema_version": 1,
            "goal": [{"type": "text", "text": prompt}],
            "metadata": {},
        }
        result = invoke_memory_aware_agent_run_in_foreground_from_local_operator(
            home=args.home,
            request_payload=request_payload,
            profile_plan=profile_plan,
            agent_provider_id=args.agent_provider_id,
            model_provider_id=args.model_provider_id,
            model_id=args.model_id,
            plugin_source_roots=plugin_source_roots_from_args(args),
        )
    except OSError, RuntimeError, TypeError, ValueError:
        print("Memory-aware agent run invocation failed.", file=sys.stderr)
        return 1

    print_agent_run_invocation_result(result)
    return 0 if result.invocation_state == "succeeded" else 1


def run_memory_aware_agent_run_authority_grant(args: argparse.Namespace) -> int:
    return run_memory_aware_agent_run_authority_command(args, operation="grant")


def run_memory_aware_agent_run_authority_revoke(args: argparse.Namespace) -> int:
    return run_memory_aware_agent_run_authority_command(args, operation="revoke")


def run_memory_aware_agent_run_authority_command(
    args: argparse.Namespace,
    *,
    operation: str,
) -> int:
    try:
        profile_plan = memory_aware_agent_run_profile_from_args(args)
        commands = {
            (
                "grant",
                "recall",
            ): grant_memory_aware_agent_run_recall_authority_in_foreground,
            (
                "grant",
                "observe",
            ): grant_memory_aware_agent_run_observe_authority_in_foreground,
            (
                "revoke",
                "recall",
            ): revoke_memory_aware_agent_run_recall_authority_in_foreground,
            (
                "revoke",
                "observe",
            ): revoke_memory_aware_agent_run_observe_authority_in_foreground,
        }
        command = commands[(operation, args.memory_role)]
        result = command(
            home=args.home,
            profile_plan=profile_plan,
            memory_provider_id=args.memory_provider_id,
            agent_provider_id=args.agent_provider_id,
            model_provider_id=args.model_provider_id,
            model_id=args.model_id,
            plugin_source_roots=plugin_source_roots_from_args(args),
            actor_id=args.actor_id,
        )
    except KeyError, OSError, RuntimeError, TypeError, ValueError:
        print(f"Memory-aware agent run authority {operation} failed.", file=sys.stderr)
        return 1

    print_memory_aware_agent_run_authority_result(result)
    return 0


def run_model_provider_options_list(args: argparse.Namespace) -> int:
    try:
        max_options = parse_positive_cli_int(
            "max-options",
            args.max_options,
            max_value=MODEL_PROVIDER_OPTIONS_MAX_OPTIONS,
        )
        result = list_model_provider_options_from_local_operator(
            home=args.home,
            plugin_source_roots=plugin_source_roots_from_args(args),
            provider_id=args.provider_id,
            max_options=max_options,
        )
    except OSError, RuntimeError, TypeError, ValueError:
        print("Model provider options listing failed.", file=sys.stderr)
        return 1

    print_model_provider_options_result(result)
    return 0 if result.state == "ready" else 1


def run_model_inference_invoke(args: argparse.Namespace) -> int:
    try:
        result = invoke_local_model_inference(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            provider_id=args.provider_id,
            model_id=args.model_id,
            input_text=model_inference_input_text_from_args(args),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=plugin_source_roots_from_args(args),
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_local_model_inference_result(result)
    return 0 if local_model_inference_cli_succeeded(result) else 1


def run_model_inference_authority_grant(args: argparse.Namespace) -> int:
    try:
        result = grant_model_inference_authority(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            provider_id=args.provider_id,
            model_id=args.model_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=plugin_source_roots_from_args(args),
            actor_id=args.actor_id,
        )
    except ModelInferenceAuthorityCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_model_inference_authority_command_result(result)
    return 0


def run_model_inference_authority_revoke(args: argparse.Namespace) -> int:
    try:
        result = revoke_model_inference_authority(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            provider_id=args.provider_id,
            model_id=args.model_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=plugin_source_roots_from_args(args),
            actor_id=args.actor_id,
        )
    except ModelInferenceAuthorityCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_model_inference_authority_command_result(result)
    return 0


def run_model_embedding_authority_grant(args: argparse.Namespace) -> int:
    return run_model_embedding_authority_command(args, operation="grant")


def run_model_embedding_authority_revoke(args: argparse.Namespace) -> int:
    return run_model_embedding_authority_command(args, operation="revoke")


def run_model_embedding_authority_command(
    args: argparse.Namespace,
    *,
    operation: str,
) -> int:
    command = (
        grant_model_embedding_authority
        if operation == "grant"
        else revoke_model_embedding_authority
    )
    try:
        result = command(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            provider_id=args.provider_id,
            model_id=args.model_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=plugin_source_roots_from_args(args),
            actor_id=args.actor_id,
        )
    except OSError, RuntimeError, TypeError, ValueError:
        print(f"Model embedding authority {operation} failed.", file=sys.stderr)
        return 1

    print_model_embedding_authority_command_result(result)
    return 0


def model_inference_input_text_from_args(args: argparse.Namespace) -> str:
    if args.input_text is not None:
        return args.input_text
    return sys.stdin.read()


def agent_run_request_payload_from_args(args: argparse.Namespace) -> dict[str, object]:
    return {
        "schema_version": 1,
        "goal": [{"type": "text", "text": text} for text in args.goal_text_blocks],
        "metadata": {},
    }


def memory_aware_agent_run_profile_from_args(
    args: argparse.Namespace,
) -> memory_agent_runs.MemoryAwareAgentRunProfilePlan:
    def required(mode: object) -> bool:
        if mode == "required":
            return True
        if mode == "optional":
            return False
        raise ValueError

    recall = tuple(
        memory_agent_runs.AgentRunMemoryRecallSelection(
            provider_id=selection[0],
            memory_scope_id=selection[1],
            required=required(selection[2]),
        )
        for selection in (args.memory_recall_selections or ())
    )
    observe = tuple(
        memory_agent_runs.AgentRunMemoryObserveSelection(
            provider_id=selection[0],
            memory_scope_id=selection[1],
            required=required(selection[2]),
        )
        for selection in (args.memory_observe_selections or ())
    )
    return memory_agent_runs.MemoryAwareAgentRunProfilePlan(recall=recall, observe=observe)


def local_model_inference_cli_succeeded(
    result: LocalModelInferenceInvocationResult,
) -> bool:
    return result.invocation_state == "succeeded" and result.trace_state != TRACE_FAILED_STATE
