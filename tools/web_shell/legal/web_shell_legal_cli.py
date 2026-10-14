"""Command-line adapter for the authenticated Web Shell legal generator."""

from __future__ import annotations

import argparse
import os
from collections.abc import Sequence
from pathlib import Path

from tools.web_shell.legal.web_shell_legal_support import (
    LegalInputError,
    canonical_json_bytes,
    strict_json,
)


def run(argv: Sequence[str] | None = None) -> int:
    from tools.web_shell.legal.web_shell_legal import LegalBundleSpec, build_legal_bundle

    parser = argparse.ArgumentParser(description="Generate authenticated Web Shell legal evidence.")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--source-root", required=True, type=Path)
    parser.add_argument("--npm-cache", required=True, type=Path)
    parser.add_argument("--node-modules", required=True, type=Path)
    parser.add_argument("--dist", required=True, type=Path)
    parser.add_argument("--source-date-epoch", required=True, type=int)
    parser.add_argument("--document-namespace", required=True)
    parser.add_argument(
        "--build-target-json",
        help="Explicit v2 npm platform/CPU/libc profile; omission preserves legacy policy.",
    )
    arguments = parser.parse_args(argv)
    try:
        identity = build_legal_bundle(
            LegalBundleSpec(
                output=arguments.output,
                source_root=arguments.source_root,
                npm_cache=arguments.npm_cache,
                node_modules=arguments.node_modules,
                dist_root=arguments.dist,
                source_date_epoch=arguments.source_date_epoch,
                document_namespace=arguments.document_namespace,
                build_target=(
                    strict_json(arguments.build_target_json.encode("utf-8"), role="build target")
                    if arguments.build_target_json is not None
                    else None
                ),
            )
        )
    except LegalInputError as exc:
        parser.error(str(exc))
    value = {
        name: os.fspath(found) if name == "path" else found
        for name, found in (
            (field, getattr(identity, field)) for field in identity.__dataclass_fields__
        )
    }
    print(canonical_json_bytes(value).decode("utf-8"), end="")
    return 0
