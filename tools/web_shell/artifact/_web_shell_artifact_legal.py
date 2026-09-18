"""Exact generated dependency-legal bundle custody for Web Shell artifacts."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from types import MappingProxyType

from tools.web_shell.legal.web_shell_legal import (
    LegalBundleIdentity,
    _ProjectLegalPolicy,
    validate_legal_bundle,
)
from tools.web_shell.legal.web_shell_legal_support import (
    FileRecord,
    LegalInputError,
    capture_tree,
    digest,
    record_tree_digest,
    strict_json,
)


class ArtifactLegalError(RuntimeError):
    """A strict-public artifact legal bundle is unavailable or inconsistent."""


@dataclass(frozen=True, slots=True)
class CapturedLegalBundle:
    identity: LegalBundleIdentity
    manifest: bytes
    sbom: bytes
    third_party_notices: bytes
    project_license: bytes
    project_copyright: bytes
    project_licensing: bytes
    project_notice: bytes
    license_texts: Mapping[str, bytes]
    manifest_value: Mapping[str, object]


def artifact_dist_tree_sha256(payloads: Mapping[str, bytes]) -> str:
    """Return the legal generator's exact record-tree digest for captured dist bytes."""

    records = tuple(
        FileRecord(path, len(contents), digest(contents))
        for path, contents in sorted(payloads.items())
    )
    return record_tree_digest(records)


def validate_receipt_legal_correlations(
    receipt: Mapping[str, object],
    bundle: CapturedLegalBundle,
) -> None:
    """Bind the qualified receipt to the authenticated legal/build inventory."""

    inputs = bundle.manifest_value["inputs"]
    npm_cache = inputs["npm_cache"]
    node_modules = inputs["node_modules"]
    target = inputs["build_target"]
    counts = bundle.manifest_value["lock_inventory"]["counts"]
    receipt_cache = receipt["offline_cache"]
    toolchain = receipt["toolchain"]
    if (
        receipt["source_date_epoch"] != bundle.identity.source_date_epoch
        or toolchain["platform"] != target["platform"]
        or toolchain["architecture"] != target["architecture"]
        or toolchain["node"]["version"] != target["node_version"]
        or toolchain["npm"]["version"] != target["npm_version"]
        or bundle.identity.platform != target["platform"]
        or bundle.identity.architecture != target["architecture"]
        or bundle.identity.node_version != target["node_version"]
        or bundle.identity.npm_version != target["npm_version"]
        or bundle.identity.authenticated_installed_package_count
        != counts["authenticated_installed"]
        or bundle.identity.lock_only_excluded_optional_package_count
        != counts["lock_only_excluded_optional"]
        or bundle.identity.redistributed_build_only_package_count
        != counts["redistributed_build_only"]
        or bundle.identity.production_package_count != counts["production"]
        or bundle.identity.build_only_package_count != counts["build_only"]
        or bundle.identity.production_and_build_package_count != counts["production_and_build"]
        or bundle.identity.full_lock_package_count != counts["full_lock"]
        or receipt_cache["protocol"] != "branespace.npm_cache_tarball_inventory.v1"
        or receipt_cache["records"] != npm_cache["tarballs"]
        or receipt_cache["tarball_count"] != npm_cache["tarball_count"]
        or receipt_cache["tarball_count"] != counts["authenticated_installed"]
        or node_modules["package_count"] != counts["authenticated_installed"]
        or node_modules["installed_package_count"] != counts["authenticated_installed"]
        or toolchain["installed_lock_closure_protocol"] != node_modules["schema_id"]
        or toolchain["installed_lock_closure_tree_sha256"] != node_modules["tree_sha256"]
    ):
        raise ArtifactLegalError(
            "Web Shell qualified-build receipt differs from authenticated legal inputs"
        )


def capture_validated_legal_bundle(
    root: Path,
    *,
    expected_package_json: bytes,
    expected_package_lock: bytes,
    expected_project_license: bytes,
    expected_project_copyright: bytes,
    expected_project_licensing: bytes,
    expected_project_notice: bytes,
    expected_source_commit: str,
    expected_npm_cache: Path,
    expected_node_modules: Path,
    expected_dist_payloads: Mapping[str, bytes],
    _project_legal_policy: _ProjectLegalPolicy | None = None,
) -> CapturedLegalBundle:
    """Descriptor-capture one bundle, then validate those exact captured bytes."""

    try:
        captured = capture_tree(
            root,
            role="Web Shell dependency legal bundle",
            retain=lambda _: True,
        )
    except LegalInputError as exc:
        raise ArtifactLegalError("Web Shell dependency legal bundle capture failed") from exc
    return validate_captured_legal_bundle(
        captured.retained,
        expected_package_json=expected_package_json,
        expected_package_lock=expected_package_lock,
        expected_project_license=expected_project_license,
        expected_project_copyright=expected_project_copyright,
        expected_project_licensing=expected_project_licensing,
        expected_project_notice=expected_project_notice,
        expected_source_commit=expected_source_commit,
        expected_npm_cache=expected_npm_cache,
        expected_node_modules=expected_node_modules,
        expected_dist_payloads=expected_dist_payloads,
        _project_legal_policy=_project_legal_policy,
    )


def validate_captured_legal_bundle(
    payloads: Mapping[str, bytes],
    *,
    expected_package_json: bytes,
    expected_package_lock: bytes,
    expected_project_license: bytes,
    expected_project_copyright: bytes,
    expected_project_licensing: bytes,
    expected_project_notice: bytes,
    expected_source_commit: str,
    expected_npm_cache: Path,
    expected_node_modules: Path,
    expected_dist_payloads: Mapping[str, bytes],
    _project_legal_policy: _ProjectLegalPolicy | None = None,
) -> CapturedLegalBundle:
    """Validate exact already-captured generated bundle payloads with the closed validator."""

    captured = _validate_payload_mapping(payloads)
    dist_payloads = _validate_payload_mapping(expected_dist_payloads)
    expected_dist_tree_sha256 = artifact_dist_tree_sha256(dist_payloads)
    with tempfile.TemporaryDirectory(prefix="branespace-shell-legal-verify-") as temporary:
        temporary_root = Path(temporary).resolve()
        bundle_root = temporary_root / "bundle"
        bundle_root.mkdir(mode=0o700)
        _materialize_private_tree(bundle_root, captured)
        dist_root = temporary_root / "dist"
        dist_root.mkdir(mode=0o700)
        _materialize_private_tree(dist_root, dist_payloads)
        try:
            identity = validate_legal_bundle(
                bundle_root,
                expected_package_json=expected_package_json,
                expected_package_lock=expected_package_lock,
                expected_project_license=expected_project_license,
                expected_project_copyright=expected_project_copyright,
                expected_project_licensing=expected_project_licensing,
                expected_project_notice=expected_project_notice,
                expected_source_commit=expected_source_commit,
                expected_npm_cache=expected_npm_cache,
                expected_node_modules=expected_node_modules,
                expected_dist_root=dist_root,
                expected_package_json_sha256=digest(expected_package_json),
                expected_package_lock_sha256=digest(expected_package_lock),
                expected_dist_tree_sha256=expected_dist_tree_sha256,
                _project_legal_policy=_project_legal_policy,
            )
        except LegalInputError as exc:
            raise ArtifactLegalError("Web Shell dependency legal bundle is invalid") from exc

    manifest = captured["manifest.json"]
    sbom = captured["sbom.spdx.json"]
    notices = captured["THIRD_PARTY_NOTICES.txt"]
    project_license = captured["project/LICENSE.txt"]
    project_copyright = captured["project/COPYRIGHT.txt"]
    project_licensing = captured["project/LICENSING.md"]
    project_notice = captured["project/NOTICE.txt"]
    if (
        identity.source_inputs_validated is not True
        or identity.authenticated_cache is not True
        or identity.source_commit != expected_source_commit
        or identity.package_json_sha256 != digest(expected_package_json)
        or identity.package_lock_sha256 != digest(expected_package_lock)
        or identity.project_license_sha256 != digest(expected_project_license)
        or identity.project_copyright_sha256 != digest(expected_project_copyright)
        or identity.project_licensing_sha256 != digest(expected_project_licensing)
        or identity.project_notice_sha256 != digest(expected_project_notice)
        or identity.dist_tree_sha256 != expected_dist_tree_sha256
        or identity.manifest_sha256 != digest(manifest)
        or identity.sbom_sha256 != digest(sbom)
        or identity.third_party_notices_sha256 != digest(notices)
    ):
        raise ArtifactLegalError("Web Shell dependency legal bundle identity changed")
    licenses = {
        path.removeprefix("licenses/"): contents
        for path, contents in captured.items()
        if path.startswith("licenses/")
    }
    if not licenses:
        raise ArtifactLegalError("Web Shell dependency legal bundle has no license texts")
    return CapturedLegalBundle(
        identity=identity,
        manifest=manifest,
        sbom=sbom,
        third_party_notices=notices,
        project_license=project_license,
        project_copyright=project_copyright,
        project_licensing=project_licensing,
        project_notice=project_notice,
        license_texts=MappingProxyType(licenses),
        manifest_value=MappingProxyType(
            strict_json(manifest, role="Web Shell captured legal manifest")
        ),
    )


def _validate_payload_mapping(payloads: Mapping[str, bytes]) -> dict[str, bytes]:
    if not isinstance(payloads, Mapping):
        raise ArtifactLegalError("Web Shell dependency legal payloads are invalid")
    captured: dict[str, bytes] = {}
    for path, contents in payloads.items():
        if type(path) is not str or type(contents) is not bytes:
            raise ArtifactLegalError("Web Shell dependency legal payload is invalid")
        relative = PurePosixPath(path)
        if (
            not relative.parts
            or relative.is_absolute()
            or relative.as_posix() != path
            or any(part in {"", ".", ".."} for part in relative.parts)
        ):
            raise ArtifactLegalError("Web Shell dependency legal payload path is unsafe")
        captured[path] = contents
    if not captured:
        raise ArtifactLegalError("Web Shell dependency legal payloads are empty")
    return dict(sorted(captured.items()))


def _materialize_private_tree(root: Path, payloads: Mapping[str, bytes]) -> None:
    for relative, contents in payloads.items():
        target = root.joinpath(*PurePosixPath(relative).parts)
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor = -1
        try:
            descriptor = os.open(
                target,
                os.O_WRONLY
                | os.O_CREAT
                | os.O_EXCL
                | getattr(os, "O_CLOEXEC", 0)
                | getattr(os, "O_NOFOLLOW", 0),
                0o600,
            )
            view = memoryview(contents)
            while view:
                written = os.write(descriptor, view)
                if written <= 0:
                    raise ArtifactLegalError("Web Shell dependency legal payload write failed")
                view = view[written:]
        except OSError as exc:
            raise ArtifactLegalError("Web Shell dependency legal payload write failed") from exc
        finally:
            if descriptor >= 0:
                os.close(descriptor)
