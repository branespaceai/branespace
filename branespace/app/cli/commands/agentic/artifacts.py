from __future__ import annotations

import argparse
import mimetypes
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from branespace.app.cli.commands.common.administration import plugin_source_roots_from_args
from branespace.app.services.artifacts import (
    DEFAULT_ARTIFACT_MEDIA_TYPE,
    ArtifactImportError,
    import_artifact,
    read_local_artifact_file,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

ParserArgumentAdder = Callable[[argparse.ArgumentParser], None]


def register_artifact_parsers(
    subcommands: Any,
    *,
    add_home_argument: ParserArgumentAdder,
    add_plugin_source_roots_argument: ParserArgumentAdder,
) -> None:
    parser = subcommands.add_parser(
        "artifacts",
        help="Import exact local files as durable Branespace artifacts.",
    )
    commands = parser.add_subparsers(dest="artifact_command", required=True)
    import_parser = commands.add_parser(
        "import",
        help="Import one regular local file without sending it to a provider.",
    )
    import_parser.add_argument("path", type=Path)
    import_parser.add_argument(
        "--display-name",
        default=None,
        help="Transient display name; defaults to the selected file name.",
    )
    import_parser.add_argument(
        "--media-type",
        default=None,
        help="Transient parameter-free media type; defaults from the suffix when known.",
    )
    add_home_argument(import_parser)
    add_plugin_source_roots_argument(import_parser)
    import_parser.set_defaults(func=run_artifact_import)


def run_artifact_import(args: argparse.Namespace, *, storage_provider=None) -> int:
    display_name = args.display_name if args.display_name is not None else args.path.name
    media_type = args.media_type
    if media_type is None:
        guessed, _encoding = mimetypes.guess_file_type(args.path, strict=False)
        media_type = guessed or DEFAULT_ARTIFACT_MEDIA_TYPE
    try:
        content = read_local_artifact_file(args.path)
        result = import_artifact(
            home=args.home,
            storage_provider=storage_provider,
            plugin_source_roots=plugin_source_roots_from_args(args),
            content=content,
            display_name=display_name,
            media_type=media_type,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id="local.node.operator",
        )
    except (ArtifactImportError, ValueError) as exc:
        print(f"Artifact import failed: {exc}", file=sys.stderr)
        return 1
    print("state: imported")
    print(f"artifact_id: {result.artifact_id}")
    print(f"version_id: {result.version_id}")
    print(f"content_object_id: {result.content_object_id}")
    print(f"content_size_bytes: {result.content_size_bytes}")
    print(f"display_name: {result.display_name}")
    print(f"media_type: {result.media_type}")
    return 0
