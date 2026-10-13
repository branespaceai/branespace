"""Small explicit setup operations; never an automatic multi-command bootstrap."""

import json
import sys
from dataclasses import asdict
from pathlib import Path

from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError


def register_setup_parsers(actions, *, add_home_argument, add_plugin_source_roots_argument):
    operations = {
        "plugin": ("install", "enable", "activate", "disable", "list"),
        "preset": ("create", "replace", "delete", "list"),
        "model-authority": ("grant", "revoke", "inspect"),
    }
    for group, names in operations.items():
        parser = actions.add_parser(group, help="Explicit selected-service " + group + " setup.")
        commands = parser.add_subparsers(dest="managed_setup_action", required=True)
        for action in names:
            command = commands.add_parser(action)
            add_home_argument(command)
            command.add_argument("--configuration", required=True, type=Path)
            if group in {"plugin", "model-authority"}:
                add_plugin_source_roots_argument(command)
            if group == "plugin" and action != "list":
                command.add_argument("plugin_id")
            if group == "preset":
                if action in {"replace", "delete"}:
                    command.add_argument("preset_id")
                    command.add_argument("--expected-revision", required=True)
                if action in {"create", "replace"}:
                    for name in (
                        "display-name",
                        "agent-provider-id",
                        "agent-provider-plugin-id",
                        "model-provider-id",
                        "model-provider-plugin-id",
                        "model-id",
                    ):
                        command.add_argument("--" + name, required=True)
                if action == "list":
                    command.add_argument("--limit", type=int, default=50)
                    command.add_argument("--after-preset-id")
            if group == "model-authority":
                command.add_argument("--caller-plugin-id", required=True)
                command.add_argument("--provider-id", required=True)
                command.add_argument("--model-id", required=True)
            command.set_defaults(func=run_setup, managed_setup_group=group)


def run_setup(args):
    from branespace.app.runtime.managed_service.administration import ManagedOperatorStorage
    from branespace.app.runtime.managed_service.composition import open_managed_operator
    from branespace.app.services.agents.composition_presets.commands import (
        AgentRunCompositionPresetCommandOutcomeUnknown,
    )
    from branespace.app.services.models.inference.authority_commands import (
        ModelInferenceAuthorityOutcomeUnknown,
    )
    from branespace.bootstrap.home.paths import resolve_home

    try:
        home = resolve_home(args.home)
        with open_managed_operator(
            home=home, configuration_file=args.configuration.absolute()
        ) as selected:
            provider = ManagedOperatorStorage(selected.storage, selected.namespace)
            common = {"home": home, "storage_provider": provider}
            action = args.managed_setup_action
            if args.managed_setup_group == "plugin":
                result = _plugin(args, action, common)
            elif args.managed_setup_group == "preset":
                result = _preset(args, action, common)
            elif args.managed_setup_group == "model-authority":
                result = _model_authority(args, action, common, expected_history=selected.history)
            else:
                raise ValueError("Unknown managed setup operation.")
        print(
            json.dumps(
                result if isinstance(result, dict) else asdict(result), default=str, sort_keys=True
            )
        )
        if args.managed_setup_group == "plugin" and action == "activate":
            return 0 if result.activated else 1
        return 0
    except (
        TransactionOutcomeUnknownError,
        AgentRunCompositionPresetCommandOutcomeUnknown,
        ModelInferenceAuthorityOutcomeUnknown,
    ):
        print("Setup outcome is unconfirmed; inspect before any retry.", file=sys.stderr)
    except Exception:
        print(
            "Managed setup is unavailable; inspect configuration, artifacts and storage admission.",
            file=sys.stderr,
        )
    return 1


def _plugin(args, action, common):
    from branespace.app.services.extensions.management.lifecycle import commands, queries

    common = {**common, "plugin_source_roots": tuple(args.plugin_source_roots or ())}
    if action == "list":
        result = queries.list_plugins(**common)
        if result.lifecycle_error is not None or result.activation_error is not None:
            raise ValueError("Managed plugin configuration is unavailable.")
        return result
    owner = {
        "install": commands.install_plugin,
        "enable": commands.enable_plugin,
        "disable": commands.disable_plugin,
        "activate": commands.activate_plugin,
    }[action]
    return owner(
        **common,
        plugin_id=args.plugin_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id="local.node.operator",
    )


def _preset(args, action, common):
    from branespace.app.services.agents.composition_presets import commands, queries

    if action == "list":
        return queries.list_agent_run_composition_presets(
            **common, limit=args.limit, after_preset_id=args.after_preset_id
        )
    values = {"command_origin": LOCAL_CLI_COMMAND_ORIGIN, "actor_id": "local.node.operator"}
    if action in {"replace", "delete"}:
        values.update(preset_id=args.preset_id, expected_revision=args.expected_revision)
    if action in {"create", "replace"}:
        for name in (
            "display_name",
            "agent_provider_id",
            "agent_provider_plugin_id",
            "model_provider_id",
            "model_provider_plugin_id",
            "model_id",
        ):
            values[name] = getattr(args, name)
    owner = {
        "create": commands.create_agent_run_composition_preset,
        "replace": commands.replace_agent_run_composition_preset,
        "delete": commands.delete_agent_run_composition_preset,
    }[action]
    return owner(**common, **values)


def _model_authority(args, action, common, *, expected_history):
    from branespace.app.services.models.inference import authority_commands as commands

    values = {
        "caller_plugin_id": args.caller_plugin_id,
        "provider_id": args.provider_id,
        "model_id": args.model_id,
        "plugin_source_roots": tuple(args.plugin_source_roots or ()),
        "expected_history": expected_history,
    }
    if action in {"grant", "revoke"}:
        owner = {
            "grant": commands.grant_model_inference_authority,
            "revoke": commands.revoke_model_inference_authority,
        }[action]
        return owner(
            **common,
            **values,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id="local.node.operator",
        )
    return commands.inspect_model_inference_authority(**common, **values)
