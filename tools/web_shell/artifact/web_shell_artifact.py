#!/usr/bin/env python3
"""Build and validate the deterministic separately packaged Web Shell artifact."""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
SOURCE_REPOSITORY_ROOT = REPOSITORY_ROOT
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))
sys.dont_write_bytecode = True

from branespace.app.runtime.web_shell.runtime_support import (  # noqa: E402
    SupportProfileError,
    validate_profile,
)
from tools.web_shell.artifact._web_shell_artifact_legal import (  # noqa: E402
    ArtifactLegalError,
    artifact_dist_tree_sha256,
    capture_validated_legal_bundle,
    validate_receipt_legal_correlations,
)
from tools.web_shell.artifact._web_shell_artifact_source import (  # noqa: E402
    ArtifactSourceError,
    capture_source_package_inputs,
)
from tools.web_shell.artifact._web_shell_artifact_support import (  # noqa: E402
    INTEGRATION_CONTRACT_SOURCE_PATH,
    LEGAL_PATHS,
    SCHEMA_PATH,
    SERVER_SOURCE_DIRECTORY,
    ArtifactIdentity,
    WebShellArtifactError,
    capture_clean_git_source_commit,
    capture_tree,
    normalize_spdx_sbom,
    read_regular_file,
    runtime_module,
    safe_new_output,
    sha256,
    temporary_output,
    validate_artifact,
    validate_artifact_bytes,
    validate_manifest_bytes,
    validate_package_lock,
    write_normalized_archive,
)
from tools.web_shell.artifact.web_shell_build_receipt import (  # noqa: E402
    QualifiedBuildReceiptError,
    validate_qualified_build_receipt_bytes,
)
from tools.web_shell.legal.web_shell_legal import _ProjectLegalPolicy  # noqa: E402
from tools.web_shell.legal.web_shell_legal_git import capture_clean_git_legal_source  # noqa: E402
from tools.web_shell.legal.web_shell_legal_support import LegalInputError  # noqa: E402

__all__ = [
    "ArtifactIdentity",
    "ArtifactSpec",
    "SCHEMA_PATH",
    "WebShellArtifactError",
    "build_artifact",
    "validate_artifact",
    "validate_artifact_bytes",
    "validate_manifest_bytes",
]


@dataclass(frozen=True, slots=True)
class ArtifactSpec:
    output: Path
    dist_root: Path
    dependency_sbom: Path | None
    artifact_version: str
    build_command: tuple[str, ...]
    node: dict[str, str]
    npm: dict[str, str]
    server_runtime: dict[str, str]
    operating_systems: tuple[dict[str, str], ...]
    browsers: tuple[dict[str, str], ...]
    legal_files: dict[str, Path | None]
    license_texts_root: Path | None
    dependency_legal_bundle: Path | None = None
    dependency_node_modules: Path | None = None
    qualified_build_receipt: Path | None = None
    dependency_npm_cache: Path | None = None
    strict_public: bool = False
    support_profile: dict[str, object] | None = None


def build_artifact(
    spec: ArtifactSpec,
    *,
    _project_legal_policy: _ProjectLegalPolicy | None = None,
    _source_repository_root: Path | None = None,
) -> ArtifactIdentity:
    """Build one normalized tar.gz without invoking Node or mutating source inputs."""

    if _project_legal_policy is not None and not spec.strict_public:
        raise WebShellArtifactError("project legal policy is only valid in strict-public mode")
    runtime = runtime_module()
    source_repository_root = (
        SOURCE_REPOSITORY_ROOT if _source_repository_root is None else _source_repository_root
    )
    source_commit = capture_clean_git_source_commit(source_repository_root)
    try:
        source_packages = capture_source_package_inputs(source_repository_root)
    except ArtifactSourceError as exc:
        raise WebShellArtifactError("Web Shell fixed source package inputs are invalid") from exc
    output = safe_new_output(spec.output, dist_root=spec.dist_root)
    package_json = source_packages.package_json
    package_lock = source_packages.package_lock
    validate_package_lock(package_lock)
    public_source = None
    if spec.strict_public:
        try:
            public_source = capture_clean_git_legal_source(source_repository_root)
        except LegalInputError as exc:
            raise WebShellArtifactError(
                "public Web Shell artifact source legal inputs are invalid"
            ) from exc
        if (
            public_source.commit != source_commit
            or public_source.package_json != package_json
            or public_source.package_lock != package_lock
        ):
            raise WebShellArtifactError(
                "public Web Shell artifact source identity changed during capture"
            )
    stable = spec.artifact_version == "0.1.0"
    contract_path = (
        INTEGRATION_CONTRACT_SOURCE_PATH.with_name("0.1.0-web-shell-integration-v2.md")
        if stable
        else INTEGRATION_CONTRACT_SOURCE_PATH
    )
    contract_version = "0.1.0" if stable else "0.1.0rc1"
    integration_contract = read_regular_file(
        contract_path,
        maximum=runtime.MAX_ASSET_FILE_BYTES,
    )
    if not integration_contract.startswith(
        f"# Branespace {contract_version} Web Shell Integration Contract v2\n".encode("ascii")
    ):
        raise WebShellArtifactError("Web Shell integration-contract source is invalid")
    server_payloads = {
        name: read_regular_file(
            SERVER_SOURCE_DIRECTORY / name,
            maximum=runtime.MAX_ASSET_FILE_BYTES,
        )
        for name in runtime.SERVER_SOURCE_PATHS
    }
    server_records = tuple(
        runtime.FileRecord(path=name, size=len(contents), sha256=sha256(contents))
        for name, contents in sorted(server_payloads.items())
    )
    asset_payloads = capture_tree(spec.dist_root)
    asset_records = tuple(
        runtime.AssetRecord(path=path, size=len(contents), sha256=sha256(contents))
        for path, contents in sorted(asset_payloads.items())
    )
    if not asset_records or "index.html" not in asset_payloads:
        raise WebShellArtifactError("Web Shell dist must contain index.html")

    qualified_receipt_bytes: bytes | None = None
    qualified_receipt_value: object = None
    if spec.strict_public:
        if spec.qualified_build_receipt is None:
            raise WebShellArtifactError(
                "public Web Shell artifacts require a qualified-build receipt"
            )
        qualified_receipt_bytes = read_regular_file(
            spec.qualified_build_receipt,
            maximum=runtime.MAX_ASSET_FILE_BYTES,
        )
        try:
            receipt = validate_qualified_build_receipt_bytes(qualified_receipt_bytes)
        except QualifiedBuildReceiptError as exc:
            raise WebShellArtifactError("Web Shell qualified-build receipt is invalid") from exc
        toolchain = receipt["toolchain"]
        output_receipt = receipt["output"]
        expected_node = {
            "architecture": toolchain["architecture"],
            "implementation": toolchain["node"]["implementation"],
            "platform": toolchain["platform"],
            "version": toolchain["node"]["version"],
        }
        expected_npm = {
            "implementation": toolchain["npm"]["implementation"],
            "version": toolchain["npm"]["version"],
        }
        if (
            "source_date_epoch" not in receipt
            or receipt["source"]["commit"] != source_commit
            or receipt["source"]["package_json"]["sha256"] != sha256(package_json)
            or receipt["source"]["package_json"]["size"] != len(package_json)
            or receipt["source"]["package_lock"]["sha256"] != sha256(package_lock)
            or receipt["source"]["package_lock"]["size"] != len(package_lock)
            or tuple(receipt["commands"][-1]["argv"]) != spec.build_command
            or dict(spec.node) != expected_node
            or dict(spec.npm) != expected_npm
            or output_receipt["files_count"] != len(asset_records)
            or output_receipt["total_size"] != sum(record.size for record in asset_records)
            or output_receipt["tree_sha256"] != artifact_dist_tree_sha256(asset_payloads)
        ):
            raise WebShellArtifactError(
                "Web Shell qualified-build receipt differs from captured build inputs"
            )
        receipt_path = "provenance/qualified-build-receipt.json"
        qualified_receipt_value = {
            "path": receipt_path,
            "sha256": sha256(qualified_receipt_bytes),
            "size": len(qualified_receipt_bytes),
        }
    elif spec.qualified_build_receipt is not None:
        raise WebShellArtifactError("qualified-build receipts require strict-public mode")

    dependency_bundle_payloads: dict[str, bytes] = {}
    dependency_bundle_value: object = None
    dependency_license_payloads: dict[str, bytes] | None = None
    dependency_notices: bytes | None = None
    if spec.strict_public:
        if (
            spec.dependency_legal_bundle is None
            or spec.dependency_node_modules is None
            or spec.dependency_npm_cache is None
        ):
            raise WebShellArtifactError(
                "public Web Shell artifacts require generated legal evidence, npm cache, "
                "and node_modules"
            )
        if (
            spec.dependency_sbom is not None
            or any(value is not None for value in spec.legal_files.values())
            or spec.license_texts_root is not None
        ):
            raise WebShellArtifactError(
                "public Web Shell legal inputs must come only from the generated bundle"
            )
        assert public_source is not None
        try:
            dependency_bundle = capture_validated_legal_bundle(
                spec.dependency_legal_bundle,
                expected_package_json=package_json,
                expected_package_lock=package_lock,
                expected_project_license=public_source.project_license,
                expected_project_copyright=public_source.project_copyright,
                expected_project_licensing=public_source.project_licensing,
                expected_project_notice=public_source.project_notice,
                expected_source_commit=source_commit,
                expected_npm_cache=spec.dependency_npm_cache,
                expected_node_modules=spec.dependency_node_modules,
                expected_dist_payloads=asset_payloads,
                _project_legal_policy=_project_legal_policy,
            )
            assert isinstance(receipt, dict)
            validate_receipt_legal_correlations(receipt, dependency_bundle)
        except ArtifactLegalError as exc:
            raise WebShellArtifactError(
                "public Web Shell dependency legal bundle validation failed"
            ) from exc
        dependency_sbom = dependency_bundle.sbom
        dependency_notices = dependency_bundle.third_party_notices
        project_license = dependency_bundle.project_license
        project_copyright = dependency_bundle.project_copyright
        project_licensing = dependency_bundle.project_licensing
        project_notice = dependency_bundle.project_notice
        dependency_license_payloads = dict(dependency_bundle.license_texts)
        bundle_path = "provenance/dependency-legal-bundle-manifest.json"
        dependency_bundle_payloads[bundle_path] = dependency_bundle.manifest
        dependency_bundle_value = {
            "path": bundle_path,
            "sha256": sha256(dependency_bundle.manifest),
            "size": len(dependency_bundle.manifest),
        }
    else:
        if (
            spec.dependency_legal_bundle is not None
            or spec.dependency_node_modules is not None
            or spec.dependency_npm_cache is not None
        ):
            raise WebShellArtifactError(
                "generated dependency legal bundles require strict-public mode"
            )
        if spec.dependency_sbom is None:
            raise WebShellArtifactError("Web Shell dependency SBOM is required")
        dependency_sbom = normalize_spdx_sbom(
            read_regular_file(spec.dependency_sbom, maximum=runtime.MAX_ASSET_FILE_BYTES)
        )

    legal_values: dict[str, object] = {
        "dependency_bundle_manifest": dependency_bundle_value,
    }
    legal_payloads: dict[str, bytes] = {}
    if set(spec.legal_files) != set(LEGAL_PATHS):
        raise WebShellArtifactError("Web Shell legal-file slots are invalid")
    for slot, archive_path in LEGAL_PATHS.items():
        if spec.strict_public:
            strict_contents = {
                "license": project_license,
                "copyright": project_copyright,
                "licensing": project_licensing,
                "notice": project_notice,
                "third_party_notices": dependency_notices,
            }
            contents = strict_contents[slot]
            assert contents is not None
            legal_payloads[archive_path] = contents
            legal_values[slot] = {
                "path": archive_path,
                "sha256": sha256(contents),
                "size": len(contents),
            }
            continue
        source = spec.legal_files[slot]
        if source is None:
            legal_values[slot] = None
            continue
        contents = read_regular_file(source, maximum=runtime.MAX_ASSET_FILE_BYTES)
        if spec.strict_public and not contents.strip():
            raise WebShellArtifactError("public Web Shell legal files must not be empty")
        legal_payloads[archive_path] = contents
        legal_values[slot] = {
            "path": archive_path,
            "sha256": sha256(contents),
            "size": len(contents),
        }
    license_text_values: object = None
    license_text_payloads: dict[str, bytes] = {}
    captured: dict[str, bytes] | None = None
    if dependency_license_payloads is not None:
        captured = dependency_license_payloads
    elif spec.license_texts_root is not None:
        captured = capture_tree(spec.license_texts_root)
    if captured is not None:
        records = tuple(
            runtime.FileRecord(path=path, size=len(contents), sha256=sha256(contents))
            for path, contents in sorted(captured.items())
        )
        if not records:
            raise WebShellArtifactError("Web Shell license-text inventory is empty")
        license_text_values = {
            "file_count": len(records),
            "files": [record.as_manifest_value() for record in records],
            "root": "legal/licenses",
            "tree_sha256": runtime.record_tree_sha256(records),
        }
        license_text_payloads = {
            f"legal/licenses/{path}": contents for path, contents in captured.items()
        }
    if spec.strict_public and license_text_values is None:
        raise WebShellArtifactError("public Web Shell artifacts require dependency license texts")
    legal_values["license_texts"] = license_text_values
    if spec.strict_public and any(value is None for value in legal_values.values()):
        raise WebShellArtifactError("public Web Shell artifacts require every legal-file slot")

    manifest = {
        "artifact": {"version": spec.artifact_version},
        "assets": {
            "file_count": len(asset_records),
            "files": [record.as_manifest_value() for record in asset_records],
            "total_bytes": sum(record.size for record in asset_records),
            "tree_sha256": runtime.asset_tree_sha256(asset_records),
        },
        "build": {
            "command": list(spec.build_command),
            "dependency_sbom": {
                "format": "spdx-json-2.3",
                "path": "provenance/dependencies.spdx.json",
                "sha256": sha256(dependency_sbom),
            },
            "node": dict(spec.node),
            "npm": dict(spec.npm),
            "package_json_path": "provenance/package.json",
            "package_json_sha256": sha256(package_json),
            "package_lock_path": "provenance/package-lock.json",
            "package_lock_sha256": sha256(package_lock),
            "qualified_build_receipt": qualified_receipt_value,
        },
        "integration_contract": {
            "bundle_path": (
                runtime.STABLE_INTEGRATION_CONTRACT_BUNDLE_PATH
                if spec.artifact_version == "0.1.0"
                else runtime.INTEGRATION_CONTRACT_BUNDLE_PATH
            ),
            "id": runtime.INTEGRATION_CONTRACT_ID,
            "sha256": sha256(integration_contract),
            "version": 2,
        },
        "legal": legal_values,
        "schema_id": runtime.SCHEMA_ID,
        "schema_version": runtime.SCHEMA_VERSION,
        "server": {
            "files": [record.as_manifest_value() for record in server_records],
            "path": "server.py",
            "runtime": dict(spec.server_runtime),
            "source_sha256": next(
                record.sha256 for record in server_records if record.path == "server.py"
            ),
            "tree_sha256": runtime.record_tree_sha256(server_records),
        },
        "source": {"commit": source_commit},
        "support": {
            "browsers": sorted(
                (dict(item) for item in spec.browsers),
                key=runtime.canonical_json_bytes,
            ),
            "operating_systems": sorted(
                (dict(item) for item in spec.operating_systems),
                key=runtime.canonical_json_bytes,
            ),
        },
    }
    if spec.support_profile is not None:
        try:
            validate_profile(spec.support_profile)
        except SupportProfileError as error:
            raise WebShellArtifactError(str(error)) from error
        manifest["schema_id"] = "branespace.web_shell_artifact_manifest.v2"
        manifest["schema_version"] = 2
        manifest["support"]["profile_sha256"] = sha256(
            runtime.canonical_json_bytes(spec.support_profile)
        )
    manifest_bytes = runtime.canonical_json_bytes(manifest)
    try:
        runtime.load_manifest_bytes(manifest_bytes)
    except runtime.ArtifactError as exc:
        raise WebShellArtifactError("Web Shell artifact manifest is invalid") from exc

    payloads = {
        "manifest.json": manifest_bytes,
        **server_payloads,
        "provenance/package-lock.json": package_lock,
        "provenance/package.json": package_json,
        **(
            {"provenance/qualified-build-receipt.json": qualified_receipt_bytes}
            if qualified_receipt_bytes is not None
            else {}
        ),
        "provenance/dependencies.spdx.json": dependency_sbom,
        **dependency_bundle_payloads,
        **{f"dist/{path}": contents for path, contents in asset_payloads.items()},
        **legal_payloads,
        **license_text_payloads,
    }
    temporary = temporary_output(output.parent)
    try:
        write_normalized_archive(temporary, payloads)
        identity = validate_artifact(
            temporary,
            strict_public=spec.strict_public,
            dependency_npm_cache=spec.dependency_npm_cache,
            dependency_node_modules=spec.dependency_node_modules,
            _project_legal_policy=_project_legal_policy,
        )
        if capture_clean_git_source_commit(source_repository_root) != source_commit:
            raise WebShellArtifactError("Web Shell source HEAD changed during artifact build")
        os.chmod(temporary, 0o644)
        try:
            os.link(temporary, output)
        except FileExistsError as exc:
            raise WebShellArtifactError("Web Shell artifact output already exists") from exc
        return ArtifactIdentity(
            path=output,
            artifact_sha256=identity.artifact_sha256,
            manifest_sha256=identity.manifest_sha256,
            asset_tree_sha256=identity.asset_tree_sha256,
            manifest_bytes=identity.manifest_bytes,
        )
    finally:
        temporary.unlink(missing_ok=True)


def _strict_json_object(value: str, *, label: str) -> dict[str, str]:
    try:
        result = json.loads(
            value,
            object_pairs_hook=_unique_object,
            parse_constant=_reject_number,
            parse_float=_reject_number,
        )
    except (ValueError, json.JSONDecodeError) as exc:
        raise argparse.ArgumentTypeError(f"{label} must be strict JSON") from exc
    if not isinstance(result, dict) or not all(
        isinstance(key, str) and isinstance(item, str) for key, item in result.items()
    ):
        raise argparse.ArgumentTypeError(f"{label} must be a string-valued JSON object")
    return result


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_number(value: str) -> Any:
    raise ValueError(f"unsupported JSON number: {value}")


def _parse_build_command(value: str) -> tuple[str, ...]:
    try:
        result = json.loads(value)
    except json.JSONDecodeError as exc:
        raise argparse.ArgumentTypeError("build command must be a JSON string array") from exc
    if not isinstance(result, list) or not all(isinstance(item, str) for item in result):
        raise argparse.ArgumentTypeError("build command must be a JSON string array")
    return tuple(result)


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--dist-root", type=Path, required=True)
    parser.add_argument("--dependency-sbom", type=Path)
    parser.add_argument("--dependency-legal-bundle", type=Path)
    parser.add_argument("--dependency-node-modules", type=Path)
    parser.add_argument("--qualified-build-receipt", type=Path)
    parser.add_argument("--dependency-npm-cache", type=Path)
    parser.add_argument("--artifact-version", required=True)
    parser.add_argument("--build-command-json", type=_parse_build_command, required=True)
    parser.add_argument(
        "--node-json",
        type=lambda value: _strict_json_object(value, label="node"),
        required=True,
    )
    parser.add_argument(
        "--npm-json",
        type=lambda value: _strict_json_object(value, label="npm"),
        required=True,
    )
    parser.add_argument(
        "--server-runtime-json",
        type=lambda value: _strict_json_object(value, label="server runtime"),
        required=True,
    )
    parser.add_argument(
        "--operating-system-json",
        action="append",
        type=lambda value: _strict_json_object(value, label="operating system"),
        required=True,
    )
    parser.add_argument(
        "--browser-json",
        action="append",
        type=lambda value: _strict_json_object(value, label="browser"),
        required=True,
    )
    parser.add_argument("--license", type=Path)
    parser.add_argument("--copyright", type=Path)
    parser.add_argument("--licensing", type=Path)
    parser.add_argument("--notice", type=Path)
    parser.add_argument("--third-party-notices", type=Path)
    parser.add_argument("--license-texts-root", type=Path)
    parser.add_argument("--strict-public", action="store_true")
    parser.add_argument(
        "--support-profile-json",
        type=lambda value: _strict_json_object(value, label="support profile"),
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    identity = build_artifact(
        ArtifactSpec(
            output=args.output,
            dist_root=args.dist_root,
            dependency_sbom=args.dependency_sbom,
            artifact_version=args.artifact_version,
            build_command=args.build_command_json,
            node=args.node_json,
            npm=args.npm_json,
            server_runtime=args.server_runtime_json,
            operating_systems=tuple(args.operating_system_json),
            browsers=tuple(args.browser_json),
            legal_files={
                "license": args.license,
                "copyright": args.copyright,
                "licensing": args.licensing,
                "notice": args.notice,
                "third_party_notices": args.third_party_notices,
            },
            license_texts_root=args.license_texts_root,
            dependency_legal_bundle=args.dependency_legal_bundle,
            dependency_node_modules=args.dependency_node_modules,
            qualified_build_receipt=args.qualified_build_receipt,
            dependency_npm_cache=args.dependency_npm_cache,
            strict_public=args.strict_public,
            support_profile=args.support_profile_json,
        )
    )
    print(identity.artifact_sha256)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
