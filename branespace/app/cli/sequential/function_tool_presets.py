"""Standalone inspection and tombstone commands for saved function-tool intent."""

from __future__ import annotations

import argparse
import json
import sys

from branespace.app.cli.commands.common.administration import parse_positive_cli_int
from branespace.app.services.sequential_agent_run_composition_presets.function_tools import (
    FunctionToolPresetConflict,
    FunctionToolPresetError,
    FunctionToolPresetNotFound,
    FunctionToolPresetOutcomeUnknown,
    FunctionToolPresetService,
    FunctionToolPresetUnavailable,
)


def register_parsers(subcommands, *, add_home_argument) -> None:
    parser = subcommands.add_parser(
        "function-tool-presets",
        help="Inspect and delete saved function-tool profiles.",
        description=(
            "Inspect and delete saved function-tool profiles. "
            "Create and replace profiles through the hosted System Profiles surface."
        ),
    )
    commands = parser.add_subparsers(dest="function_tool_preset_command", required=True)
    listing = commands.add_parser("list", help="List active function-tool profiles.")
    add_home_argument(listing)
    listing.add_argument("--limit", default="50")
    listing.add_argument("--after-preset-id", default=None)
    listing.set_defaults(func=run)
    showing = commands.add_parser("show", help="Show one saved profile, including a tombstone.")
    showing.add_argument("preset_id")
    add_home_argument(showing)
    showing.set_defaults(func=run)
    deleting = commands.add_parser("delete", help="Tombstone one profile by exact revision.")
    deleting.add_argument("preset_id")
    deleting.add_argument("--expected-revision", required=True)
    deleting.add_argument("--actor-id", default="local.node.operator")
    add_home_argument(deleting)
    deleting.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    service = FunctionToolPresetService(home=args.home)
    try:
        if args.function_tool_preset_command == "list":
            result = service.list(
                limit=parse_positive_cli_int("limit", args.limit, max_value=100),
                after_preset_id=args.after_preset_id,
            )
            output = dict(
                presets=[_profile(preset) for preset in result.presets],
                limit=result.limit,
                returned_count=result.returned_count,
                next_after_preset_id=result.next_after_preset_id,
            )
        elif args.function_tool_preset_command == "show":
            output = _profile(service.get(args.preset_id))
        elif args.function_tool_preset_command == "delete":
            result = service.delete(
                preset_id=args.preset_id,
                expected_revision=args.expected_revision,
                command_origin="local.cli",
                actor_id=args.actor_id,
            )
            output = dict(preset=_profile(result.preset), changed=result.changed)
        else:
            raise ValueError
    except FunctionToolPresetOutcomeUnknown:
        return _error("Function tool profile outcome is unknown; refetch before another command.")
    except FunctionToolPresetConflict:
        return _error("Function tool profile revision changed or is in use; refetch first.")
    except FunctionToolPresetNotFound:
        return _error("Function tool profile was not found.")
    except FunctionToolPresetUnavailable:
        return _error("Function tool profile registry is unavailable.")
    except FunctionToolPresetError, ValueError:
        return _error("Function tool profile command was rejected.")
    finally:
        service.close()
    # Provider-authored labels remain quoted data, including terminal controls.
    print(json.dumps(output, ensure_ascii=True, indent=2))
    return 0


def _profile(preset):
    fields = (
        "family",
        "execution_profile",
        "preset_id",
        "display_name",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "model_provider_id",
        "model_provider_plugin_id",
        "model_id",
        "memory_mode",
        "memory_plugin_id",
        "memory_recall_provider_id",
        "memory_observe_provider_id",
        "memory_scope_id",
        "computer_selection_id",
        "image_generation_provider_id",
        "image_generation_provider_plugin_id",
        "image_generation_model_id",
        "web_search_provider_id",
        "web_search_provider_plugin_id",
        "web_search_model_id",
        "revision",
        "status",
        "created_at",
        "updated_at",
        "deleted_at",
        "function_tool_binding_set_digest",
    )
    return {
        **{name: getattr(preset, name) for name in fields},
        "function_tool_bindings": [
            {
                **{
                    name: binding[name]
                    for name in (
                        "binding_id",
                        "ordinal",
                        "source_class",
                        "source_id",
                        "public_name",
                        "public_description",
                    )
                },
                "risk_class": binding["effective_policy"]["risk_floor"],
                "effect_class": binding["effective_policy"]["effect_floor"],
                "data_egress_class": binding["effective_policy"]["data_egress_floor"],
            }
            for binding in preset.function_tool_bindings
        ],
    }


def _error(message: str) -> int:
    print(message, file=sys.stderr)
    return 1
