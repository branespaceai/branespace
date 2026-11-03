from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from typing import Any

from branespace.app.cli.commands.common.administration import (
    parse_positive_cli_int,
    plugin_source_roots_from_args,
)
from branespace.app.cli.presenters.rendering_values import format_cli_value, yes_no
from branespace.app.services.relevance.spatial_neighborhoods import (
    SpatialSemanticNeighborhoodError,
    SpatialSemanticNeighborhoodQuery,
    SpatialSemanticNeighborhoodResult,
    query_spatial_semantic_neighborhood_from_local_operator,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.spatial.semantic_neighborhood_rank import (
    DEFAULT_SPATIAL_NEIGHBORS,
    MAX_SPATIAL_NEIGHBORS,
)

ParserArgumentAdder = Callable[[argparse.ArgumentParser], None]


def register_spatial_parsers(
    subcommands: Any,
    *,
    add_home_argument: ParserArgumentAdder,
    add_plugin_source_roots_argument: ParserArgumentAdder,
) -> None:
    parser = subcommands.add_parser(
        "spatial",
        help="Inspect bounded spatial projections derived by Core.",
    )
    commands = parser.add_subparsers(dest="spatial_command", required=True)

    neighborhood_parser = commands.add_parser(
        "neighborhood",
        help="Inspect one bounded cross-session semantic neighborhood.",
    )
    neighborhood_parser.add_argument(
        "focus_session_id",
        help="Active session whose completed turns form the neighborhood focus.",
    )
    neighborhood_parser.add_argument(
        "--focus-turn-id",
        default=None,
        help="Optional completed turn to use as the exact focus.",
    )
    neighborhood_parser.add_argument(
        "--max-neighbors",
        default=str(DEFAULT_SPATIAL_NEIGHBORS),
        help=f"Maximum ranked neighbors to return (1-{MAX_SPATIAL_NEIGHBORS}).",
    )
    add_home_argument(neighborhood_parser)
    add_plugin_source_roots_argument(neighborhood_parser)
    neighborhood_parser.set_defaults(func=run_spatial_neighborhood)


def run_spatial_neighborhood(args: argparse.Namespace, *, selected_storage=None) -> int:
    try:
        max_neighbors = parse_positive_cli_int(
            "max-neighbors",
            args.max_neighbors,
            max_value=MAX_SPATIAL_NEIGHBORS,
        )
        result = query_spatial_semantic_neighborhood_from_local_operator(
            home=args.home,
            selected_storage=selected_storage,
            plugin_source_roots=plugin_source_roots_from_args(args),
            query=SpatialSemanticNeighborhoodQuery(
                focus_session_id=args.focus_session_id,
                focus_turn_id=args.focus_turn_id,
                max_neighbors=max_neighbors,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            ),
        )
    except (SpatialSemanticNeighborhoodError, ValueError) as exc:
        print(f"Spatial neighborhood query failed: {exc}", file=sys.stderr)
        return 1

    _print_spatial_neighborhood(result)
    return 0


def _print_spatial_neighborhood(result: SpatialSemanticNeighborhoodResult) -> None:
    print(f"state: {result.state}")
    print(f"focus_session_id: {format_cli_value(result.focus_session_id)}")
    print(f"focus_turn_id: {format_cli_value(result.focus_turn_id)}")
    print(f"source_watermark: {result.source_watermark}")
    print(f"provider_id: {format_cli_value(result.provider.provider_id)}")
    print(f"provider_plugin_id: {format_cli_value(result.provider.provider_plugin_id)}")
    print(f"capability: {format_cli_value(result.provider.capability_name)}")
    print(f"truncated: {yes_no(result.truncated)}")
    if result.reason_code is not None:
        print(f"reason_code: {format_cli_value(result.reason_code)}")
    if result.reason is not None:
        print(f"reason: {format_cli_value(result.reason)}")
    print(f"nodes: {len(result.nodes)}")
    print(f"neighbors: {len(result.edges)}")

    nodes_by_id = {node.brane_id: node for node in result.nodes}
    for edge in result.edges:
        target = nodes_by_id.get(edge.target_brane_id)
        print(f"neighbor_{edge.rank}:")
        print(f"  score: {edge.score}")
        print(f"  source_brane_id: {format_cli_value(edge.source_brane_id)}")
        print(f"  target_brane_id: {format_cli_value(edge.target_brane_id)}")
        print(
            "  target_session_id: "
            f"{format_cli_value(None if target is None else target.session_id)}"
        )
        print(f"  target_turn_id: {format_cli_value(None if target is None else target.turn_id)}")
        print(f"  target_title: {format_cli_value(None if target is None else target.title)}")
        print(f"  target_summary: {format_cli_value(None if target is None else target.summary)}")


__all__ = ("register_spatial_parsers", "run_spatial_neighborhood")
