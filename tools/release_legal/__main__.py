"""Command-line entry point for isolated release-legal evidence generation."""

from __future__ import annotations

import argparse
from pathlib import Path

from tools.release_legal.generator import ComplianceSpec, generate_compliance
from tools.release_legal.render import canonical_json_bytes


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--core-wheel", type=Path, required=True)
    parser.add_argument("--core-sdist", type=Path, required=True)
    parser.add_argument("--compatibility-lock", type=Path, required=True)
    parser.add_argument("--server-lock", type=Path, required=True)
    parser.add_argument("--dev-lock", type=Path, required=True)
    parser.add_argument("--wheelhouse", type=Path, required=True)
    parser.add_argument(
        "--cargo-legal-corpus", type=Path, help="Exact source-bound Cargo license-text corpus."
    )
    parser.add_argument("--source-date-epoch", type=int, required=True)
    parser.add_argument("--document-namespace", required=True)
    parser.add_argument("--core-source-license", type=Path)
    parser.add_argument("--core-source-notice", type=Path)
    parser.add_argument("--core-source-copyright", type=Path)
    parser.add_argument("--core-source-licensing", type=Path)
    parser.add_argument("--strict-public", action="store_true")
    parser.add_argument("--redistribute-wheelhouse", action="store_true")
    args = parser.parse_args()
    identity = generate_compliance(
        ComplianceSpec(
            output=args.output,
            core_wheel=args.core_wheel,
            core_sdist=args.core_sdist,
            compatibility_lock=args.compatibility_lock,
            server_lock=args.server_lock,
            dev_lock=args.dev_lock,
            wheelhouse=args.wheelhouse,
            source_date_epoch=args.source_date_epoch,
            document_namespace=args.document_namespace,
            strict_public=args.strict_public,
            redistribute_wheelhouse=args.redistribute_wheelhouse,
            core_source_license=args.core_source_license,
            core_source_notice=args.core_source_notice,
            core_source_copyright=args.core_source_copyright,
            core_source_licensing=args.core_source_licensing,
            cargo_legal_corpus=args.cargo_legal_corpus,
        )
    )
    print(
        canonical_json_bytes(
            {
                "legal_tree_sha256": identity.legal_tree_sha256,
                "manifest_sha256": identity.manifest_sha256,
                "notices_sha256": identity.notices_sha256,
                "output": str(identity.output),
                "spdx_sha256": identity.spdx_sha256,
            }
        ).decode("utf-8"),
        end="",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
