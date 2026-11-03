from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Iterable
from typing import Any

from branespace.app.cli.commands.common.administration import plugin_source_roots_from_args
from branespace.app.cli.presenters.rendering_values import format_cli_value, yes_no
from branespace.app.services.onboarding import (
    OnboardingCommandError,
    OnboardingCommandOutcomeUnknown,
    OnboardingPlanResult,
    OnboardingQueryError,
    compile_onboarding_plan,
    inspect_onboarding,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    json_object_without_duplicate_keys,
)

ParserArgumentAdder = Callable[[argparse.ArgumentParser], None]
MAX_ONBOARDING_STDIN_BYTES = 65_536


def register_onboarding_parsers(
    subcommands: Any,
    *,
    add_home_argument: ParserArgumentAdder,
    add_plugin_source_roots_argument: ParserArgumentAdder,
) -> None:
    parser = subcommands.add_parser(
        "onboarding",
        help="Inspect, plan, or apply the host-owned first-run setup.",
    )
    commands = parser.add_subparsers(dest="onboarding_command", required=True)

    status_parser = commands.add_parser(
        "status",
        help="Inspect onboarding state without changing it.",
    )
    add_home_argument(status_parser)
    add_plugin_source_roots_argument(status_parser)
    status_parser.set_defaults(func=run_onboarding_status)

    plan_parser = commands.add_parser(
        "plan",
        help="Compile provider selections without changing state or reading secrets.",
    )
    _add_plan_arguments(
        plan_parser,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
        include_secrets=False,
    )
    plan_parser.set_defaults(func=run_onboarding_plan)

    apply_parser = commands.add_parser(
        "apply",
        help=(
            "Apply one compiled setup. Secret values are accepted only from a bounded "
            "JSON object on stdin."
        ),
    )
    _add_plan_arguments(
        apply_parser,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
        include_secrets=True,
    )
    apply_parser.set_defaults(func=run_onboarding_apply)

    prepare_provider_parser = commands.add_parser(
        "prepare-provider",
        help=("Install, enable, activate, and configure one provider before model discovery."),
    )
    add_home_argument(prepare_provider_parser)
    add_plugin_source_roots_argument(prepare_provider_parser)
    prepare_provider_parser.add_argument("--provider", required=True)
    prepare_provider_parser.add_argument(
        "--setting",
        action="append",
        default=[],
        metavar="NAME=JSON_VALUE",
    )
    prepare_provider_parser.add_argument(
        "--secrets-json-stdin",
        action="store_true",
        help=(
            "Read one bounded requirement-name to secret-value JSON object from "
            "stdin. Never place secret values in arguments."
        ),
    )
    prepare_provider_parser.set_defaults(func=run_onboarding_prepare_provider)


def _add_plan_arguments(
    parser: argparse.ArgumentParser,
    *,
    add_home_argument: ParserArgumentAdder,
    add_plugin_source_roots_argument: ParserArgumentAdder,
    include_secrets: bool,
) -> None:
    add_home_argument(parser)
    add_plugin_source_roots_argument(parser)
    parser.add_argument("--inference-provider", required=True)
    parser.add_argument("--inference-model", required=True)
    parser.add_argument("--embedding-provider", required=True)
    parser.add_argument("--embedding-model", required=True)
    parser.add_argument(
        "--inference-setting",
        action="append",
        default=[],
        metavar="NAME=JSON_VALUE",
    )
    parser.add_argument(
        "--embedding-setting",
        action="append",
        default=[],
        metavar="NAME=JSON_VALUE",
    )
    if include_secrets:
        parser.add_argument(
            "--secrets-json-stdin",
            action="store_true",
            help=(
                'Read exactly {"inference": {...}, "embedding": {...}} '
                "from stdin. Never place secret values in arguments."
            ),
        )


def run_onboarding_status(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = inspect_onboarding(
            home=args.home,
            storage_provider=storage_provider,
            plugin_source_roots=plugin_source_roots_from_args(args),
        )
    except (OnboardingQueryError, ValueError) as exc:
        return _failure("Onboarding status failed", exc)
    print(f"state: {result.state}")
    print(f"default_inference_preset: {yes_no(result.has_default_preset)}")
    print(f"default_embedding_preset: {yes_no(result.has_default_embedding_preset)}")
    if result.default_inference is not None:
        print(
            "default_inference_selection: "
            f"{format_cli_value(result.default_inference.provider_key or result.default_inference.provider_id)} "
            f"/ {format_cli_value(result.default_inference.model_id)}"
        )
    if result.default_embedding is not None:
        print(
            "default_embedding_selection: "
            f"{format_cli_value(result.default_embedding.provider_key or result.default_embedding.provider_id)} "
            f"/ {format_cli_value(result.default_embedding.model_id)}"
        )
    print(f"restart_required: {yes_no(result.restart_required)}")
    print("providers:")
    for provider in result.providers:
        print(f"  {provider.provider_key}:")
        print(f"    support_state: {provider.support_state}")
        print(f"    source_discovered: {yes_no(provider.source_discovered)}")
        print(f"    default_connection_available: {yes_no(provider.default_connection_available)}")
        if provider.suggested_base_url is not None:
            print(f"    suggested_base_url: {format_cli_value(provider.suggested_base_url)}")
    return 0



def run_onboarding_plan(args: argparse.Namespace) -> int:
    try:
        plan = _compile_from_args(args, secrets={"inference": {}, "embedding": {}})
    except (OnboardingCommandError, ValueError) as exc:
        return _failure("Onboarding plan failed", exc)
    _print_plan(plan)
    return 0


def run_onboarding_apply(args: argparse.Namespace, *, command) -> int:
    secrets: dict[str, dict[str, str]] = {"inference": {}, "embedding": {}}
    if args.secrets_json_stdin:
        try:
            secrets = _read_secrets_json_stdin()
        except ValueError as exc:
            return _failure("Onboarding apply failed", exc)
    try:
        settings = _settings_from_args(args)
        result = command(
            home=args.home,
            plugin_source_roots=plugin_source_roots_from_args(args),
            inference_provider_key=args.inference_provider,
            inference_model_id=args.inference_model,
            inference_settings=settings["inference"],
            inference_secret_values=secrets["inference"],
            embedding_provider_key=args.embedding_provider,
            embedding_model_id=args.embedding_model,
            embedding_settings=settings["embedding"],
            embedding_secret_values=secrets["embedding"],
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            expand_runtime_generation=True,
        )
    except OnboardingCommandOutcomeUnknown as exc:
        _print_completed_steps(exc.completed_steps)
        return _failure("Onboarding outcome is unknown; inspect status before another command", exc)
    except (OnboardingCommandError, ValueError) as exc:
        _print_completed_steps(getattr(exc, "completed_steps", ()))
        return _failure("Onboarding apply failed", exc)
    print(f"state: {result.state}")
    print(f"restart_required: {yes_no(result.restart_required)}")
    print(f"inference_preset_id: {format_cli_value(result.inference_preset_id)}")
    print(f"embedding_preset_id: {format_cli_value(result.embedding_preset_id)}")
    _print_completed_steps(result.completed_steps)
    return 0


def run_onboarding_prepare_provider(args: argparse.Namespace, *, command) -> int:
    secrets: dict[str, str] = {}
    if args.secrets_json_stdin:
        try:
            secrets = _read_provider_secrets_json_stdin()
        except ValueError as exc:
            return _failure("Onboarding provider preparation failed", exc)
    try:
        result = command(
            home=args.home,
            plugin_source_roots=plugin_source_roots_from_args(args),
            provider_key=args.provider,
            settings=_parse_settings(args.setting),
            secret_values=secrets,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            expand_runtime_generation=True,
        )
    except OnboardingCommandOutcomeUnknown as exc:
        _print_completed_steps(exc.completed_steps)
        return _failure("Onboarding outcome is unknown; inspect status before another command", exc)
    except (OnboardingCommandError, ValueError) as exc:
        _print_completed_steps(getattr(exc, "completed_steps", ()))
        return _failure("Onboarding provider preparation failed", exc)
    print(f"state: {result.state}")
    print(f"provider: {format_cli_value(result.provider_key)}")
    print(f"restart_required: {yes_no(result.restart_required)}")
    _print_completed_steps(result.completed_steps)
    return 0


def _compile_from_args(
    args: argparse.Namespace,
    *,
    secrets: dict[str, dict[str, str]],
) -> OnboardingPlanResult:
    settings = _settings_from_args(args)
    return compile_onboarding_plan(
        inference_provider_key=args.inference_provider,
        inference_model_id=args.inference_model,
        inference_settings=settings["inference"],
        inference_secret_values=secrets["inference"],
        embedding_provider_key=args.embedding_provider,
        embedding_model_id=args.embedding_model,
        embedding_settings=settings["embedding"],
        embedding_secret_values=secrets["embedding"],
    )


def _settings_from_args(args: argparse.Namespace) -> dict[str, dict[str, Any]]:
    return {
        "inference": _parse_settings(args.inference_setting),
        "embedding": _parse_settings(args.embedding_setting),
    }


def _parse_settings(values: list[str]) -> dict[str, Any]:
    if len(values) > 16:
        raise ValueError("onboarding settings exceed their supported count.")
    parsed: dict[str, Any] = {}
    for item in values:
        name, separator, raw_value = item.partition("=")
        if not separator or not name or name != name.strip() or name in parsed:
            raise ValueError("onboarding settings must use unique NAME=JSON_VALUE entries.")
        if len(item.encode("utf-8")) > 4_096:
            raise ValueError("onboarding setting exceeds its supported size.")
        try:
            value = json.loads(raw_value)
        except json.JSONDecodeError:
            value = raw_value
        parsed[name] = value
    return parsed


def _read_secrets_json_stdin() -> dict[str, dict[str, str]]:
    buffer = bytearray(sys.stdin.buffer.read(MAX_ONBOARDING_STDIN_BYTES + 1))
    try:
        if not buffer or len(buffer) > MAX_ONBOARDING_STDIN_BYTES:
            raise ValueError("onboarding secret input is empty or too large.")
        try:
            value = json.loads(
                bytes(buffer),
                object_pairs_hook=json_object_without_duplicate_keys,
            )
        except (
            UnicodeDecodeError,
            json.JSONDecodeError,
            JsonValueValidationError,
            RecursionError,
        ) as exc:
            raise ValueError("onboarding secret input must be valid JSON.") from exc
        if not isinstance(value, dict) or set(value) != {"inference", "embedding"}:
            raise ValueError(
                "onboarding secret input must contain exactly inference and embedding."
            )
        return {
            "inference": _secret_object(value["inference"]),
            "embedding": _secret_object(value["embedding"]),
        }
    finally:
        for index in range(len(buffer)):
            buffer[index] = 0
        buffer.clear()


def _read_provider_secrets_json_stdin() -> dict[str, str]:
    buffer = bytearray(sys.stdin.buffer.read(MAX_ONBOARDING_STDIN_BYTES + 1))
    try:
        if not buffer or len(buffer) > MAX_ONBOARDING_STDIN_BYTES:
            raise ValueError("onboarding provider secret input is empty or too large.")
        try:
            value = json.loads(
                bytes(buffer),
                object_pairs_hook=json_object_without_duplicate_keys,
            )
        except (
            UnicodeDecodeError,
            json.JSONDecodeError,
            JsonValueValidationError,
            RecursionError,
        ) as exc:
            raise ValueError("onboarding provider secret input must be valid JSON.") from exc
        return _secret_object(value)
    finally:
        for index in range(len(buffer)):
            buffer[index] = 0
        buffer.clear()


def _secret_object(value: object) -> dict[str, str]:
    if not isinstance(value, dict) or len(value) > 16:
        raise ValueError("onboarding role secrets must be a bounded JSON object.")
    if not all(type(name) is str and type(secret) is str for name, secret in value.items()):
        raise ValueError("onboarding role secrets must map names to strings.")
    return dict(value)


def _print_plan(plan: OnboardingPlanResult) -> None:
    print("required_plugins:")
    for plugin_id in plan.required_plugin_ids:
        print(f"  - {format_cli_value(plugin_id)}")
    print("connections:")
    for connection in plan.connections:
        print(f"  {connection.connection_type_id}:")
        print(
            f"    required_secret_names: {format_cli_value(list(connection.required_secret_names))}"
        )
        print(
            f"    provided_secret_names: {format_cli_value(list(connection.provided_secret_names))}"
        )
    print(f"inference_model_id: {format_cli_value(plan.inference_preset.model_id)}")
    print(f"embedding_model_id: {format_cli_value(plan.embedding_preset.embedding_model_id)}")


def _print_completed_steps(steps: Iterable[str]) -> None:
    if not steps:
        return
    print("completed_steps:")
    for step in steps:
        print(f"  - {format_cli_value(step)}")


def _failure(label: str, error: Exception) -> int:
    print(f"{label}: {error}", file=sys.stderr)
    return 1
