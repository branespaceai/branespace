from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from typing import Any

from branespace.app.cli.commands.common.administration import (
    plugin_source_roots_from_args,
    reject_json_constant,
)
from branespace.app.cli.presenters.rendering_capabilities import (
    print_capability_admission_inspection_result,
    print_capability_binding_inspection_result,
    print_capability_invocation_preflight_result,
    print_capability_route_inspection_result,
)
from branespace.app.cli.presenters.rendering_invocations import (
    print_capability_invocation_trace_list_result,
    print_capability_provider_traced_invocation_result,
)
from branespace.app.cli.presenters.rendering_permissions import (
    print_permission_decision_inspection_result,
    print_permission_grant_audit_list_result,
    print_permission_grant_command_result,
    print_permission_grant_list_result,
    print_permission_promptability_inspection_result,
    print_permission_recovery_command_result,
    print_permission_revoke_command_result,
)
from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_scope
from branespace.app.services.governance.capabilities.admissions import inspect_capability_admission
from branespace.app.services.governance.capabilities.bindings import inspect_capability_bindings
from branespace.app.services.governance.capabilities.invocation_preflights import (
    generic_capability_invocation_unsupported_reason,
    inspect_capability_invocation_preflight,
)
from branespace.app.services.governance.capabilities.invocation_traces import (
    TRACE_FAILED_STATE,
)
from branespace.app.services.governance.capabilities.routes import inspect_capability_route
from branespace.app.services.governance.permissions import (
    PermissionRecoveryCommandError,
    inspect_permission_decision,
    inspect_system_permission_gate_promptability,
    list_permission_grant_audit_entries,
    list_permission_grants,
    recover_system_permission_gate_prompt,
)
from branespace.app.services.governance.permissions.commands import (
    PermissionGrantCommandError,
    grant_permission,
    revoke_permission,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.capabilities.capability_binding import (
    CapabilityRoleBindingRequirement,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
)

CommandHandler = Callable[[argparse.Namespace], int]
ParserArgumentAdder = Callable[[argparse.ArgumentParser], None]


def register_permission_and_capability_parsers(
    subcommands: Any,
    *,
    add_home_argument: ParserArgumentAdder,
    add_plugin_source_roots_argument: ParserArgumentAdder,
    run_permission_grants_list: CommandHandler,
    run_permission_grants_audit: CommandHandler,
    run_permission_grants_grant: CommandHandler,
    run_permission_grants_revoke: CommandHandler,
    run_permission_decisions_inspect: CommandHandler,
    run_permission_prompts_inspect_system_gate: CommandHandler,
    run_permission_prompts_recover_system_gate: CommandHandler,
    run_capability_admissions_inspect: CommandHandler,
    run_capability_bindings_inspect: CommandHandler,
) -> None:
    permission_grants_parser = subcommands.add_parser(
        "permission-grants",
        help="Inspect and manage durable local permission grant state.",
    )
    permission_grant_subcommands = permission_grants_parser.add_subparsers(
        dest="permission_grants_command",
        required=True,
    )
    permission_grants_list_parser = permission_grant_subcommands.add_parser(
        "list",
        help="List durable local permission grants.",
    )
    add_home_argument(permission_grants_list_parser)
    permission_grants_list_parser.add_argument(
        "--caller-plugin-id",
        default=None,
        help="Filter grants by caller plugin id.",
    )
    permission_grants_list_parser.add_argument(
        "--capability-name",
        default=None,
        help="Filter grants by capability name.",
    )
    permission_grants_list_parser.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Maximum grants to return. Defaults to 50.",
    )
    permission_grants_list_parser.set_defaults(func=run_permission_grants_list)

    permission_grants_audit_parser = permission_grant_subcommands.add_parser(
        "audit",
        help="Inspect durable local permission grant lifecycle events.",
    )
    add_home_argument(permission_grants_audit_parser)
    permission_grants_audit_parser.add_argument(
        "--after-sequence",
        type=int,
        default=0,
        help="Return permission grant audit events after this ledger sequence.",
    )
    permission_grants_audit_parser.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Maximum audit entries to return. Defaults to 50.",
    )
    permission_grants_audit_parser.add_argument(
        "--caller-plugin-id",
        default=None,
        help="Filter valid audit entries by caller plugin id.",
    )
    permission_grants_audit_parser.add_argument(
        "--capability-name",
        default=None,
        help="Filter valid audit entries by capability name.",
    )
    permission_grants_audit_parser.set_defaults(func=run_permission_grants_audit)

    permission_grants_grant_parser = permission_grant_subcommands.add_parser(
        "grant",
        help="Create or reuse a durable local permission grant.",
    )
    add_home_argument(permission_grants_grant_parser)
    permission_grants_grant_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id receiving the grant.",
    )
    permission_grants_grant_parser.add_argument(
        "--capability-name",
        required=True,
        help="Capability name to grant.",
    )
    permission_grants_grant_parser.add_argument(
        "--risk-class",
        required=True,
        help="Provider-declared capability risk class.",
    )
    permission_grants_grant_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who granted permission.",
    )
    permission_grants_grant_parser.set_defaults(func=run_permission_grants_grant)

    permission_grants_revoke_parser = permission_grant_subcommands.add_parser(
        "revoke",
        help="Revoke a durable local permission grant.",
    )
    add_home_argument(permission_grants_revoke_parser)
    permission_grants_revoke_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id whose grant should be revoked.",
    )
    permission_grants_revoke_parser.add_argument(
        "--capability-name",
        required=True,
        help="Capability name to revoke.",
    )
    permission_grants_revoke_parser.add_argument(
        "--risk-class",
        required=True,
        help="Provider-declared capability risk class.",
    )
    permission_grants_revoke_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who revoked permission.",
    )
    permission_grants_revoke_parser.set_defaults(func=run_permission_grants_revoke)

    permission_decisions_parser = subcommands.add_parser(
        "permission-decisions",
        help="Inspect read-only capability permission decisions.",
    )
    permission_decision_subcommands = permission_decisions_parser.add_subparsers(
        dest="permission_decisions_command",
        required=True,
    )
    permission_decisions_inspect_parser = permission_decision_subcommands.add_parser(
        "inspect",
        help="Inspect whether a caller may request an active capability.",
    )
    add_home_argument(permission_decisions_inspect_parser)
    add_plugin_source_roots_argument(permission_decisions_inspect_parser)
    permission_decisions_inspect_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id requesting the capability.",
    )
    permission_decisions_inspect_parser.add_argument(
        "--capability-name",
        required=True,
        help="Capability name to inspect.",
    )
    permission_decisions_inspect_parser.set_defaults(func=run_permission_decisions_inspect)

    permission_prompts_parser = subcommands.add_parser(
        "permission-prompts",
        help="Inspect promptability diagnostics and run fixed trusted recovery.",
    )
    permission_prompt_subcommands = permission_prompts_parser.add_subparsers(
        dest="permission_prompts_command",
        required=True,
    )
    permission_prompts_inspect_parser = permission_prompt_subcommands.add_parser(
        "inspect-system-gate",
        help="Inspect promptability for the fixed permission gate dogfood path.",
        description="Inspect promptability for the fixed permission gate dogfood path.",
    )
    add_home_argument(permission_prompts_inspect_parser)
    add_plugin_source_roots_argument(permission_prompts_inspect_parser)
    permission_prompts_inspect_parser.set_defaults(
        func=run_permission_prompts_inspect_system_gate,
    )
    permission_prompts_recover_parser = permission_prompt_subcommands.add_parser(
        "recover-system-gate",
        help="Recover the fixed permission gate dogfood path when promptable.",
        description="Recover the fixed permission gate dogfood path when promptable.",
    )
    add_home_argument(permission_prompts_recover_parser)
    add_plugin_source_roots_argument(permission_prompts_recover_parser)
    permission_prompts_recover_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who recovered permission.",
    )
    permission_prompts_recover_parser.set_defaults(
        func=run_permission_prompts_recover_system_gate,
    )

    capability_admissions_parser = subcommands.add_parser(
        "capability-admissions",
        help="Inspect read-only capability request admission.",
    )
    capability_admission_subcommands = capability_admissions_parser.add_subparsers(
        dest="capability_admissions_command",
        required=True,
    )
    capability_admissions_inspect_parser = capability_admission_subcommands.add_parser(
        "inspect",
        help="Inspect whether a caller request would be admitted.",
    )
    add_home_argument(capability_admissions_inspect_parser)
    add_plugin_source_roots_argument(capability_admissions_inspect_parser)
    capability_admissions_inspect_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id requesting the capability.",
    )
    capability_admissions_inspect_parser.add_argument(
        "--capability-name",
        required=True,
        help="Capability name to inspect.",
    )
    capability_admissions_inspect_parser.add_argument(
        "--provider-id",
        default=None,
        help="Optional active provider id to inspect.",
    )
    capability_admissions_inspect_parser.set_defaults(func=run_capability_admissions_inspect)

    capability_bindings_parser = subcommands.add_parser(
        "capability-bindings",
        description="Inspect deterministic capability role bindings.",
        help="Inspect deterministic capability role bindings.",
    )
    capability_binding_subcommands = capability_bindings_parser.add_subparsers(
        dest="capability_bindings_command",
        required=True,
    )
    capability_bindings_inspect_parser = capability_binding_subcommands.add_parser(
        "inspect",
        help="Inspect one operation role binding without executing it.",
    )
    add_home_argument(capability_bindings_inspect_parser)
    add_plugin_source_roots_argument(capability_bindings_inspect_parser)
    capability_bindings_inspect_parser.add_argument(
        "--capability-name",
        default=None,
        help="Capability role name to bind.",
    )
    capability_bindings_inspect_parser.add_argument(
        "--provider-id",
        default=None,
        help="Optional explicit active provider id for the role.",
    )
    capability_bindings_inspect_parser.add_argument(
        "--requirements-json",
        default=None,
        help=(
            "JSON array of role requirements with capability_name, optional provider_id, "
            "and optional required."
        ),
    )
    capability_bindings_inspect_parser.set_defaults(func=run_capability_bindings_inspect)


def register_capability_invocation_parsers(
    subcommands: Any,
    *,
    add_home_argument: ParserArgumentAdder,
    add_plugin_source_roots_argument: ParserArgumentAdder,
    run_capability_invocations_preflight: CommandHandler,
    run_capability_invocations_invoke: CommandHandler,
    run_capability_invocations_traces: CommandHandler,
) -> None:
    capability_invocations_parser = subcommands.add_parser(
        "capability-invocations",
        description=("Inspect capability invocation preflight and run trusted local invocations."),
        help="Inspect capability invocation preflight and run trusted local invocations.",
    )
    capability_invocation_subcommands = capability_invocations_parser.add_subparsers(
        dest="capability_invocations_command",
        required=True,
    )
    capability_invocations_preflight_parser = capability_invocation_subcommands.add_parser(
        "preflight",
        help="Inspect whether a future capability invocation would be ready.",
    )
    add_home_argument(capability_invocations_preflight_parser)
    add_plugin_source_roots_argument(capability_invocations_preflight_parser)
    capability_invocations_preflight_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id requesting the capability.",
    )
    capability_invocations_preflight_parser.add_argument(
        "--capability-name",
        required=True,
        help="Capability name to preflight.",
    )
    capability_invocations_preflight_parser.add_argument(
        "--provider-id",
        default=None,
        help="Optional active provider id to preflight.",
    )
    capability_invocations_preflight_parser.set_defaults(func=run_capability_invocations_preflight)

    capability_invocations_invoke_parser = capability_invocation_subcommands.add_parser(
        "invoke",
        help="Invoke a capability provider through the trusted local CLI path.",
    )
    add_home_argument(capability_invocations_invoke_parser)
    add_plugin_source_roots_argument(capability_invocations_invoke_parser)
    capability_invocations_invoke_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id requesting the capability.",
    )
    capability_invocations_invoke_parser.add_argument(
        "--capability-name",
        required=True,
        help="Capability name to invoke.",
    )
    capability_invocations_invoke_parser.add_argument(
        "--provider-id",
        default=None,
        help="Optional active provider id to invoke.",
    )
    capability_invocations_invoke_parser.add_argument(
        "--payload-json",
        required=True,
        help="JSON object payload to pass to the selected provider.",
    )
    capability_invocations_invoke_parser.set_defaults(func=run_capability_invocations_invoke)

    capability_invocations_traces_parser = capability_invocation_subcommands.add_parser(
        "traces",
        help="Inspect durable capability invocation trace events.",
    )
    add_home_argument(capability_invocations_traces_parser)
    capability_invocations_traces_parser.add_argument(
        "--after-sequence",
        type=int,
        default=0,
        help="Only include trace events after this ledger sequence.",
    )
    capability_invocations_traces_parser.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Maximum number of trace events to inspect.",
    )
    capability_invocations_traces_parser.set_defaults(func=run_capability_invocations_traces)


def register_capability_route_parsers(
    subcommands: Any,
    *,
    add_home_argument: ParserArgumentAdder,
    add_plugin_source_roots_argument: ParserArgumentAdder,
    run_capability_routes_inspect: CommandHandler,
) -> None:
    capability_routes_parser = subcommands.add_parser(
        "capability-routes",
        help="Inspect read-only capability provider routes.",
    )
    capability_route_subcommands = capability_routes_parser.add_subparsers(
        dest="capability_routes_command",
        required=True,
    )
    capability_routes_inspect_parser = capability_route_subcommands.add_parser(
        "inspect",
        help="Inspect which active provider would satisfy a capability.",
    )
    add_home_argument(capability_routes_inspect_parser)
    add_plugin_source_roots_argument(capability_routes_inspect_parser)
    capability_routes_inspect_parser.add_argument(
        "--capability-name",
        required=True,
        help="Capability name to inspect.",
    )
    capability_routes_inspect_parser.add_argument(
        "--provider-id",
        default=None,
        help="Optional active provider id to inspect.",
    )
    capability_routes_inspect_parser.set_defaults(func=run_capability_routes_inspect)


def parse_capability_binding_requirements_json(
    value: str,
) -> tuple[CapabilityRoleBindingRequirement, ...]:
    try:
        parsed = json.loads(
            value,
            object_pairs_hook=json_object_without_duplicate_keys,
            parse_constant=reject_json_constant,
        )
    except (json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise ValueError("requirements-json must be a JSON array of objects.") from exc
    if not isinstance(parsed, list):
        raise ValueError("requirements-json must be a JSON array of objects.")
    if not parsed:
        raise ValueError("requirements-json must contain at least one requirement.")

    return tuple(
        capability_binding_requirement_from_json_item(item, index=index)
        for index, item in enumerate(parsed)
    )


def capability_binding_requirement_from_json_item(
    item: object,
    *,
    index: int,
) -> CapabilityRoleBindingRequirement:
    if not isinstance(item, dict):
        raise ValueError(f"requirements-json item {index} must be a JSON object.")
    allowed_fields = frozenset(("capability_name", "provider_id", "required"))
    unsupported_fields = sorted(str(field) for field in set(item) - allowed_fields)
    if unsupported_fields:
        raise ValueError(
            f"requirements-json item {index} has unsupported field: {unsupported_fields[0]}."
        )
    if "capability_name" not in item:
        raise ValueError(f"requirements-json item {index} requires capability_name.")
    capability_name = item["capability_name"]
    if not isinstance(capability_name, str):
        raise ValueError(f"requirements-json item {index} capability_name must be a string.")
    provider_id = item.get("provider_id")
    if provider_id is not None and not isinstance(provider_id, str):
        raise ValueError(f"requirements-json item {index} provider_id must be a string.")
    required = item.get("required", True)
    if not isinstance(required, bool):
        raise ValueError(f"requirements-json item {index} required must be a bool.")
    try:
        return CapabilityRoleBindingRequirement(
            capability_name=capability_name,
            provider_id=provider_id,
            required=required,
        )
    except ValueError as exc:
        raise ValueError(f"requirements-json item {index}: {exc}") from exc


def capability_binding_requirements_from_args(
    args: argparse.Namespace,
) -> tuple[CapabilityRoleBindingRequirement, ...]:
    if args.requirements_json is not None:
        if args.capability_name is not None or args.provider_id is not None:
            raise ValueError("provide either --capability-name or --requirements-json, not both.")
        return parse_capability_binding_requirements_json(args.requirements_json)
    if args.capability_name is None:
        raise ValueError("provide --capability-name or --requirements-json.")
    return (
        CapabilityRoleBindingRequirement(
            capability_name=args.capability_name,
            provider_id=args.provider_id,
        ),
    )


def run_permission_grants_list(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = list_permission_grants(
            home=args.home,
            storage_provider=storage_provider,
            caller_plugin_id=args.caller_plugin_id,
            capability_name=args.capability_name,
            limit=args.limit,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_permission_grant_list_result(result)
    return 0


def run_permission_grants_audit(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = list_permission_grant_audit_entries(
            home=args.home,
            storage_provider=storage_provider,
            after_sequence=args.after_sequence,
            limit=args.limit,
            caller_plugin_id=args.caller_plugin_id,
            capability_name=args.capability_name,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_permission_grant_audit_list_result(result)
    return 0


def run_permission_grants_grant(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = grant_permission(
            home=args.home,
            storage_provider=storage_provider,
            caller_plugin_id=args.caller_plugin_id,
            capability_name=args.capability_name,
            risk_class=args.risk_class,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except PermissionGrantCommandError as exc:
        message = str(exc)
        app_home = resolve_home(args.home)
        if not app_home.exists():
            message = f"{message} app_home does not exist: {app_home}"
        print(message, file=sys.stderr)
        return 1

    print_permission_grant_command_result(result)
    return 0


def run_permission_grants_revoke(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = revoke_permission(
            home=args.home,
            storage_provider=storage_provider,
            caller_plugin_id=args.caller_plugin_id,
            capability_name=args.capability_name,
            risk_class=args.risk_class,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except PermissionGrantCommandError as exc:
        message = str(exc)
        app_home = resolve_home(args.home)
        if not app_home.exists():
            message = f"{message} app_home does not exist: {app_home}"
        print(message, file=sys.stderr)
        return 1

    print_permission_revoke_command_result(result)
    return 0


def run_permission_decisions_inspect(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = inspect_permission_decision(
            home=args.home,
            storage_provider=storage_provider,
            caller_plugin_id=args.caller_plugin_id,
            capability_name=args.capability_name,
            plugin_source_roots=plugin_source_roots_from_args(args),
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_permission_decision_inspection_result(result)
    return 0


def run_permission_prompts_inspect_system_gate(
    args: argparse.Namespace, *, storage_provider=None
) -> int:
    result = inspect_system_permission_gate_promptability(
        home=args.home,
        storage_provider=storage_provider,
        plugin_source_roots=plugin_source_roots_from_args(args),
    )

    print_permission_promptability_inspection_result(result)
    return 0


def run_permission_prompts_recover_system_gate(
    args: argparse.Namespace, *, storage_provider=None
) -> int:
    try:
        result = recover_system_permission_gate_prompt(
            home=args.home,
            storage_provider=storage_provider,
            plugin_source_roots=plugin_source_roots_from_args(args),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except PermissionRecoveryCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_permission_recovery_command_result(result)
    return 0 if result.recovery_state == "recovered" else 1


def run_capability_admissions_inspect(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = inspect_capability_admission(
            home=args.home,
            storage_provider=storage_provider,
            caller_plugin_id=args.caller_plugin_id,
            capability_name=args.capability_name,
            provider_id=args.provider_id,
            plugin_source_roots=plugin_source_roots_from_args(args),
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    with runtime_result_scope(result.runtime_loading_result, owned=True):
        print_capability_admission_inspection_result(result)
    return 0


def run_capability_bindings_inspect(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        requirements = capability_binding_requirements_from_args(args)
        result = inspect_capability_bindings(
            home=args.home,
            storage_provider=storage_provider,
            requirements=requirements,
            plugin_source_roots=plugin_source_roots_from_args(args),
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_capability_binding_inspection_result(result)
    return 0


def run_capability_invocations_preflight(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = inspect_capability_invocation_preflight(
            home=args.home,
            storage_provider=storage_provider,
            caller_plugin_id=args.caller_plugin_id,
            capability_name=args.capability_name,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            provider_id=args.provider_id,
            plugin_source_roots=plugin_source_roots_from_args(args),
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    with runtime_result_scope(result.runtime_loading_result, owned=True):
        print_capability_invocation_preflight_result(result)
    return 0


def run_capability_invocations_invoke(args: argparse.Namespace, *, invoker) -> int:
    if generic_capability_invocation_unsupported_reason(args.capability_name) is not None:
        payload: Any = {}
        plugin_source_roots = ()
    else:
        try:
            payload = json.loads(
                args.payload_json,
                object_pairs_hook=json_object_without_duplicate_keys,
                parse_constant=reject_json_constant,
            )
        except json.JSONDecodeError, ValueError, RecursionError:
            print("payload_json must be valid JSON.", file=sys.stderr)
            return 1
        plugin_source_roots = plugin_source_roots_from_args(args)

    try:
        result = invoker(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            capability_name=args.capability_name,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            payload=payload,
            provider_id=args.provider_id,
            plugin_source_roots=plugin_source_roots,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_capability_provider_traced_invocation_result(result)
    if result.trace_state == TRACE_FAILED_STATE:
        return 1
    return 0


def run_capability_invocations_traces(args: argparse.Namespace, *, trace_reader) -> int:
    try:
        result = trace_reader(
            home=args.home,
            after_sequence=args.after_sequence,
            limit=args.limit,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_capability_invocation_trace_list_result(result)
    return 0


def run_capability_routes_inspect(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = inspect_capability_route(
            home=args.home,
            storage_provider=storage_provider,
            capability_name=args.capability_name,
            provider_id=args.provider_id,
            plugin_source_roots=plugin_source_roots_from_args(args),
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_capability_route_inspection_result(result)
    return 0


STORAGE_COMMANDS = (
    run_permission_grants_list,
    run_permission_grants_audit,
    run_permission_grants_grant,
    run_permission_grants_revoke,
    run_permission_decisions_inspect,
    run_permission_prompts_inspect_system_gate,
    run_permission_prompts_recover_system_gate,
    run_capability_admissions_inspect,
    run_capability_bindings_inspect,
    run_capability_invocations_preflight,
    run_capability_routes_inspect,
)
