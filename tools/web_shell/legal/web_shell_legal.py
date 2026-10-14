"""Generate deterministic authenticated Web Shell dependency legal evidence."""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.publication import publish_directory_no_replace
from tools.web_shell.legal import web_shell_legal_manifest as legal_manifest
from tools.web_shell.legal.web_shell_legal_bundle import construct_bundle
from tools.web_shell.legal.web_shell_legal_documents import build_notices, build_spdx
from tools.web_shell.legal.web_shell_legal_git import (
    PACKAGE_JSON_PATH,
    PACKAGE_LOCK_PATH,
    PROJECT_COPYRIGHT_PATH,
    PROJECT_LICENSE_PATH,
    PROJECT_LICENSING_PATH,
    PROJECT_NOTICE_PATH,
    GitLegalSource,
    capture_clean_git_legal_source,
)
from tools.web_shell.legal.web_shell_legal_inventory import (
    OFL_LICENSE_PATH,
    OFL_LICENSE_SHA256,
    SHA256_PATTERN,
    capture_packages,
    load_lock,
    validate_katex_dist,
)
from tools.web_shell.legal.web_shell_legal_redistribution import (
    capture_dist,
    validate_scan_record,
)
from tools.web_shell.legal.web_shell_legal_scope import (
    BUILD_TARGET_V2_SCHEMA_ID,
    LOCK_COORDINATE_V2_SCHEMA_ID,
    classify_materialization,
    validate_coordinate_records,
    validate_excluded_dist,
    validate_materialization_graph,
)
from tools.web_shell.legal.web_shell_legal_support import (
    MAX_INPUT_FILE_BYTES,
    LegalInputError,
    canonical_existing_path,
    canonical_json_bytes,
    capture_regular_file,
    capture_tree,
    digest,
    exact_keys,
    mapping,
    record_tree_digest,
    safe_string,
    strict_json,
)
from tools.web_shell.legal.web_shell_legal_validation import validate_package_records

PROJECT_LICENSE_SHA256 = "sha256:57c8ff33c9c0cfc3ef00e650a1cc910d7ee479a8bc509f6c9209a7c2a11399d6"
PROJECT_COPYRIGHT_SHA256 = "sha256:c1e3e4911dd6d7218257bb156f9f54d7b0ad80103217eb83144d002a797cd579"
PROJECT_LICENSING_SHA256 = "sha256:b44d754120b72103cbc92d7c1e8a8b413ea58f605ff065e981bcdd968c5bfde6"
PROJECT_NOTICE_SHA256 = "sha256:666ae43416381478c1aff5835178eb6bce932b82c66285886a669add436afc91"
_COMMIT_PATTERN = __import__("re").compile(r"[0-9a-f]{40}\Z")


@dataclass(frozen=True, slots=True)
class _ProjectLegalPolicy:
    license_sha256: str | None
    copyright_sha256: str | None
    licensing_sha256: str | None
    notice_sha256: str | None
    fixture: bool = False


_PRODUCTION_PROJECT_LEGAL_POLICY = _ProjectLegalPolicy(
    PROJECT_LICENSE_SHA256,
    PROJECT_COPYRIGHT_SHA256,
    PROJECT_LICENSING_SHA256,
    PROJECT_NOTICE_SHA256,
)


def _fixture_project_legal_policy(
    *,
    license_bytes: bytes,
    copyright_bytes: bytes,
    licensing_bytes: bytes,
    notice_bytes: bytes,
) -> _ProjectLegalPolicy:
    """Private explicit test seam; production callers must not supply this policy."""

    if any(
        type(value) is not bytes
        for value in (license_bytes, copyright_bytes, licensing_bytes, notice_bytes)
    ):
        raise TypeError("fixture project legal policy requires exact bytes")
    return _ProjectLegalPolicy(
        digest(license_bytes),
        digest(copyright_bytes),
        digest(licensing_bytes),
        digest(notice_bytes),
        fixture=True,
    )


@dataclass(frozen=True, slots=True)
class LegalBundleSpec:
    output: Path
    source_root: Path
    npm_cache: Path
    node_modules: Path
    dist_root: Path
    source_date_epoch: int
    document_namespace: str
    build_target: dict[str, object] | None = None


@dataclass(frozen=True, slots=True)
class LegalBundleIdentity:
    path: Path
    manifest_sha256: str
    sbom_sha256: str
    third_party_notices_sha256: str
    license_text_tree_sha256: str
    source_commit: str
    package_json_sha256: str
    package_lock_sha256: str
    project_license_sha256: str
    project_copyright_sha256: str
    project_licensing_sha256: str
    project_notice_sha256: str
    dist_tree_sha256: str
    npm_cache_tree_sha256: str
    node_modules_tree_sha256: str
    node_version: str
    npm_version: str
    platform: str
    architecture: str
    authenticated_installed_package_count: int
    lock_only_excluded_optional_package_count: int
    redistributed_build_only_package_count: int
    production_package_count: int
    build_only_package_count: int
    production_and_build_package_count: int
    full_lock_package_count: int
    source_date_epoch: int
    document_namespace: str
    authenticated_cache: bool
    source_inputs_validated: bool


def build_legal_bundle(
    spec: LegalBundleSpec,
    *,
    _project_legal_policy: _ProjectLegalPolicy | None = None,
) -> LegalBundleIdentity:
    """Capture exact inputs and atomically publish one absent legal-evidence directory."""

    policy = _resolve_project_policy(_project_legal_policy)
    output = _validate_spec(spec)
    source = capture_clean_git_legal_source(spec.source_root)
    _validate_project_legal(
        source.project_license,
        source.project_copyright,
        source.project_licensing,
        source.project_notice,
        policy,
    )
    lock = load_lock(source.package_lock, source.package_json)
    ofl_bytes = capture_regular_file(
        OFL_LICENSE_PATH,
        role="release-owned OFL-1.1 license",
        maximum=MAX_INPUT_FILE_BYTES,
    )
    if digest(ofl_bytes) != OFL_LICENSE_SHA256:
        raise LegalInputError("release-owned OFL-1.1 license digest differs from policy")
    dist = capture_dist(spec.dist_root)
    if not dist.files or "index.html" not in {record.path for record in dist.files}:
        raise LegalInputError("Web Shell dist must contain a regular index.html")
    materialization = classify_materialization(
        lock, spec.node_modules, build_target=spec.build_target
    )
    validate_excluded_dist(materialization, dist)
    captured = capture_packages(
        spec.npm_cache,
        spec.node_modules,
        lock,
        authenticated_paths=materialization.authenticated_paths,
        dist=dist,
        ofl_bytes=ofl_bytes,
    )
    if (
        classify_materialization(lock, spec.node_modules, build_target=spec.build_target)
        != materialization
    ):
        raise LegalInputError("Web Shell node_modules materialization changed during capture")
    validate_katex_dist(dist, captured.font_records, captured.packages)
    payloads, manifest_bytes = construct_bundle(
        source,
        lock,
        captured,
        materialization=materialization,
        dist=dist,
        source_date_epoch=spec.source_date_epoch,
        document_namespace=spec.document_namespace,
        project_license_sha256=policy.license_sha256,
        project_copyright_sha256=policy.copyright_sha256,
        project_licensing_sha256=policy.licensing_sha256,
        project_notice_sha256=policy.notice_sha256,
        created=_created(spec.source_date_epoch),
    )
    if capture_clean_git_legal_source(spec.source_root) != source:
        raise LegalInputError("Web Shell legal source changed before publication")
    identity = _publish_bundle(
        output,
        payloads,
        expected_source=source,
        expected_npm_cache=spec.npm_cache,
        expected_node_modules=spec.node_modules,
        expected_dist_root=spec.dist_root,
        project_policy=policy,
    )
    if identity.manifest_sha256 != digest(manifest_bytes):
        raise LegalInputError("published Web Shell legal manifest identity changed")
    return identity


def validate_legal_bundle(
    path: Path,
    *,
    expected_package_json: bytes | None = None,
    expected_package_lock: bytes | None = None,
    expected_project_license: bytes | None = None,
    expected_project_copyright: bytes | None = None,
    expected_project_licensing: bytes | None = None,
    expected_project_notice: bytes | None = None,
    expected_source_commit: str | None = None,
    expected_npm_cache: Path | None = None,
    expected_node_modules: Path | None = None,
    expected_dist_root: Path | None = None,
    expected_package_json_sha256: str | None = None,
    expected_package_lock_sha256: str | None = None,
    expected_dist_tree_sha256: str | None = None,
    _project_legal_policy: _ProjectLegalPolicy | None = None,
) -> LegalBundleIdentity:
    """Validate one closed bundle and optionally correlate every exact source input."""

    project_policy = _resolve_project_policy(_project_legal_policy)
    captured = capture_tree(path, role="Web Shell legal bundle", retain=lambda _: True)
    try:
        manifest_bytes = captured.retained["manifest.json"]
    except KeyError as exc:
        raise LegalInputError("Web Shell legal bundle manifest is missing") from exc
    manifest = strict_json(manifest_bytes, role="Web Shell legal manifest")
    if canonical_json_bytes(manifest) != manifest_bytes:
        raise LegalInputError("Web Shell legal manifest is not canonical JSON")
    validated = _validate_manifest(manifest, project_policy=project_policy)
    packages, source, inputs, lock_inventory, outputs = validated
    license_output = mapping(outputs["license_texts"], role="license-text output")
    expected_paths = {
        "manifest.json",
        "sbom.spdx.json",
        "THIRD_PARTY_NOTICES.txt",
        "project/LICENSE.txt",
        "project/COPYRIGHT.txt",
        "project/LICENSING.md",
        "project/NOTICE.txt",
    }
    expected_paths.update(
        legal_manifest.record_paths(license_output["files"], role="license-text output")
    )
    if set(captured.retained) != expected_paths:
        raise LegalInputError("Web Shell legal bundle inventory is not closed")
    for slot in (
        "sbom",
        "third_party_notices",
        "project_license",
        "project_copyright",
        "project_licensing",
        "project_notice",
    ):
        legal_manifest.validate_output_payload(mapping(outputs[slot], role=slot), captured.retained)
    license_records = legal_manifest.validate_license_payloads(license_output, captured.retained)
    if record_tree_digest(license_records) != license_output["tree_sha256"]:
        raise LegalInputError("Web Shell license-text tree digest differs")
    legal_paths = {record.path for record in license_records}
    referenced_paths = {
        reference
        for package in packages
        for field in ("license_texts", "notice_texts", "attribution_texts")
        for reference in package[field]
    }
    if legal_paths != referenced_paths:
        raise LegalInputError("Web Shell legal texts and package references are not closed")
    root = mapping(lock_inventory["root"], role="lock root")
    authenticated_paths = {package["lock_path"] for package in packages}
    sbom = build_spdx(
        packages,
        created=_created(manifest["source_date_epoch"]),
        document_namespace=manifest["document_namespace"],
        root_name=root["name"],
        root_version=root["version"],
        root_license=root["license"],
        root_production_dependencies=[
            path for path in root["production_dependencies"] if path in authenticated_paths
        ],
        root_build_dependencies=[
            path for path in root["build_dependencies"] if path in authenticated_paths
        ],
    )
    counts = mapping(lock_inventory["counts"], role="lock counts")
    notices = build_notices(
        packages,
        created=_created(manifest["source_date_epoch"]),
        full_lock_count=counts["full_lock"],
        excluded_optional_count=counts["lock_only_excluded_optional"],
    )
    if captured.retained["sbom.spdx.json"] != sbom:
        raise LegalInputError("Web Shell SPDX SBOM is not canonical for its manifest")
    if captured.retained["THIRD_PARTY_NOTICES.txt"] != notices:
        raise LegalInputError("Web Shell notices are not canonical for their manifest")
    legal_manifest.require_expected_digest(
        expected_package_json_sha256,
        mapping(source["package_json"], role="source package.json")["sha256"],
        role="package.json",
    )
    legal_manifest.require_expected_digest(
        expected_package_lock_sha256,
        mapping(source["package_lock"], role="source package lock")["sha256"],
        role="package-lock",
    )
    legal_manifest.require_expected_digest(
        expected_dist_tree_sha256,
        mapping(inputs["dist"], role="manifest dist")["tree_sha256"],
        role="dist tree",
    )
    exact_inputs = (
        expected_package_json,
        expected_package_lock,
        expected_project_license,
        expected_project_copyright,
        expected_project_licensing,
        expected_project_notice,
        expected_source_commit,
        expected_npm_cache,
        expected_node_modules,
        expected_dist_root,
    )
    if any(value is not None for value in exact_inputs) and not all(
        value is not None for value in exact_inputs
    ):
        raise LegalInputError("full legal correlation requires every exact source and build input")
    source_inputs_validated = expected_package_json is not None
    if source_inputs_validated:
        _validate_exact_sources(
            manifest,
            captured.retained,
            package_json=expected_package_json,
            package_lock=expected_package_lock,
            project_license=expected_project_license,
            project_copyright=expected_project_copyright,
            project_licensing=expected_project_licensing,
            project_notice=expected_project_notice,
            source_commit=expected_source_commit,
            npm_cache=expected_npm_cache,
            node_modules=expected_node_modules,
            dist_root=expected_dist_root,
            project_policy=project_policy,
        )
    cache = mapping(inputs["npm_cache"], role="manifest npm cache")
    installed = mapping(inputs["node_modules"], role="manifest node_modules")
    target = mapping(inputs["build_target"], role="manifest build target")
    return LegalBundleIdentity(
        path=path,
        manifest_sha256=digest(manifest_bytes),
        sbom_sha256=digest(sbom),
        third_party_notices_sha256=digest(notices),
        license_text_tree_sha256=license_output["tree_sha256"],
        source_commit=source["commit"],
        package_json_sha256=source["package_json"]["sha256"],
        package_lock_sha256=source["package_lock"]["sha256"],
        project_license_sha256=source["project_license"]["sha256"],
        project_copyright_sha256=source["project_copyright"]["sha256"],
        project_licensing_sha256=source["project_licensing"]["sha256"],
        project_notice_sha256=source["project_notice"]["sha256"],
        dist_tree_sha256=inputs["dist"]["tree_sha256"],
        npm_cache_tree_sha256=cache["tree_sha256"],
        node_modules_tree_sha256=installed["tree_sha256"],
        node_version=target["node_version"],
        npm_version=target["npm_version"],
        platform=target["platform"],
        architecture=target["architecture"],
        authenticated_installed_package_count=counts["authenticated_installed"],
        lock_only_excluded_optional_package_count=counts["lock_only_excluded_optional"],
        redistributed_build_only_package_count=counts["redistributed_build_only"],
        production_package_count=counts["production"],
        build_only_package_count=counts["build_only"],
        production_and_build_package_count=counts["production_and_build"],
        full_lock_package_count=counts["full_lock"],
        source_date_epoch=manifest["source_date_epoch"],
        document_namespace=manifest["document_namespace"],
        authenticated_cache=source_inputs_validated,
        source_inputs_validated=source_inputs_validated,
    )


def _validate_exact_sources(
    manifest: Mapping[str, object],
    payloads: Mapping[str, bytes],
    *,
    package_json: object,
    package_lock: object,
    project_license: object,
    project_copyright: object,
    project_licensing: object,
    project_notice: object,
    source_commit: object,
    npm_cache: object,
    node_modules: object,
    dist_root: object,
    project_policy: _ProjectLegalPolicy,
) -> None:
    exact_bytes = (
        package_json,
        package_lock,
        project_license,
        project_copyright,
        project_licensing,
        project_notice,
    )
    if any(type(value) is not bytes or not value for value in exact_bytes):
        raise LegalInputError("expected Web Shell source bytes are invalid")
    if type(source_commit) is not str or _COMMIT_PATTERN.fullmatch(source_commit) is None:
        raise LegalInputError("expected Web Shell source commit is invalid")
    if not isinstance(npm_cache, Path):
        raise LegalInputError("expected Web Shell npm cache role is invalid")
    if not isinstance(node_modules, Path) or node_modules.name != "node_modules":
        raise LegalInputError("expected Web Shell node_modules role is invalid")
    if not isinstance(dist_root, Path) or dist_root.name != "dist":
        raise LegalInputError("expected Web Shell dist role is invalid")
    npm_cache = canonical_existing_path(npm_cache, role="expected Web Shell npm cache")
    node_modules = canonical_existing_path(node_modules, role="expected Web Shell node_modules")
    dist_root = canonical_existing_path(dist_root, role="expected Web Shell dist")
    _validate_project_legal(
        project_license,
        project_copyright,
        project_licensing,
        project_notice,
        project_policy,
    )
    lock = load_lock(package_lock, package_json)
    ofl_bytes = capture_regular_file(
        OFL_LICENSE_PATH,
        role="release-owned OFL-1.1 license",
        maximum=MAX_INPUT_FILE_BYTES,
    )
    if digest(ofl_bytes) != OFL_LICENSE_SHA256:
        raise LegalInputError("release-owned OFL-1.1 license digest differs from policy")
    dist = capture_dist(dist_root)
    target = manifest["inputs"]["build_target"]
    materialization = classify_materialization(lock, node_modules, build_target=target)
    validate_excluded_dist(materialization, dist)
    captured = capture_packages(
        npm_cache,
        node_modules,
        lock,
        authenticated_paths=materialization.authenticated_paths,
        dist=dist,
        ofl_bytes=ofl_bytes,
    )
    if classify_materialization(lock, node_modules, build_target=target) != materialization:
        raise LegalInputError("expected Web Shell node_modules changed during capture")
    validate_katex_dist(dist, captured.font_records, captured.packages)
    source = GitLegalSource(
        Path("."),
        source_commit,
        package_json,
        package_lock,
        project_license,
        project_copyright,
        project_licensing,
        project_notice,
    )
    expected_payloads, expected_manifest = construct_bundle(
        source,
        lock,
        captured,
        materialization=materialization,
        dist=dist,
        source_date_epoch=manifest["source_date_epoch"],
        document_namespace=manifest["document_namespace"],
        project_license_sha256=project_policy.license_sha256,
        project_copyright_sha256=project_policy.copyright_sha256,
        project_licensing_sha256=project_policy.licensing_sha256,
        project_notice_sha256=project_policy.notice_sha256,
        created=_created(manifest["source_date_epoch"]),
    )
    if strict_json(expected_manifest, role="reconstructed legal manifest") != manifest:
        raise LegalInputError("Web Shell legal bundle does not bind its exact source inputs")
    if dict(payloads) != expected_payloads:
        raise LegalInputError(
            "Web Shell legal bundle payloads differ from exact authenticated inputs"
        )


def _validate_manifest(
    manifest: Mapping[str, object],
    *,
    project_policy: _ProjectLegalPolicy,
) -> tuple[
    tuple[dict[str, object], ...],
    dict[str, object],
    dict[str, object],
    dict[str, object],
    dict[str, object],
]:
    exact_keys(
        manifest,
        {
            "document_namespace",
            "inputs",
            "lock_inventory",
            "outputs",
            "policy",
            "schema_id",
            "schema_version",
            "scope",
            "source",
            "source_date_epoch",
        },
        role="legal manifest",
    )
    if manifest["schema_id"] != legal_manifest.SCHEMA_ID or manifest["schema_version"] != 2:
        raise LegalInputError("Web Shell legal manifest schema identity differs")
    epoch = manifest["source_date_epoch"]
    if type(epoch) is not int or not 0 <= epoch <= 253402300799:
        raise LegalInputError("Web Shell legal manifest epoch is invalid")
    _created(epoch)
    _validate_namespace(manifest["document_namespace"])
    source = legal_manifest.validate_source(
        manifest["source"],
        package_json_path=PACKAGE_JSON_PATH,
        package_lock_path=PACKAGE_LOCK_PATH,
        project_license_path=PROJECT_LICENSE_PATH,
        project_copyright_path=PROJECT_COPYRIGHT_PATH,
        project_licensing_path=PROJECT_LICENSING_PATH,
        project_notice_path=PROJECT_NOTICE_PATH,
        project_license_sha256=project_policy.license_sha256,
        project_copyright_sha256=project_policy.copyright_sha256,
        project_licensing_sha256=project_policy.licensing_sha256,
        project_notice_sha256=project_policy.notice_sha256,
    )
    inputs = legal_manifest.validate_inputs(manifest["inputs"])
    portable = inputs["build_target"]["schema_id"] == BUILD_TARGET_V2_SCHEMA_ID
    coordinate_schema = (
        LOCK_COORDINATE_V2_SCHEMA_ID if portable else legal_manifest.LOCK_INVENTORY_SCHEMA_ID
    )
    lock_inventory = mapping(manifest["lock_inventory"], role="lock inventory")
    exact_keys(
        lock_inventory,
        {
            "coordinates",
            "coordinates_tree_sha256",
            "counts",
            "packages",
            "packages_tree_sha256",
            "root",
            "schema_id",
        },
        role="lock inventory",
    )
    if lock_inventory["schema_id"] != coordinate_schema:
        raise LegalInputError("lock inventory schema identity differs")
    coordinates = validate_coordinate_records(
        lock_inventory["coordinates"], build_target=inputs["build_target"]
    )
    if lock_inventory["coordinates_tree_sha256"] != legal_manifest.record_set_digest(
        coordinate_schema, coordinates
    ):
        raise LegalInputError("lock coordinate inventory digest differs")
    packages = validate_package_records(lock_inventory["packages"])
    if lock_inventory["packages_tree_sha256"] != legal_manifest.record_set_digest(
        legal_manifest.AUTHENTICATED_LEGAL_SCHEMA_ID, packages
    ):
        raise LegalInputError("authenticated legal inventory digest differs")
    legal_manifest.validate_lock_counts(lock_inventory["counts"], coordinates, packages)
    legal_manifest.validate_lock_root(lock_inventory["root"], coordinates, required_edges=portable)
    lock_root = mapping(lock_inventory["root"], role="lock root")
    validate_materialization_graph(
        coordinates,
        root_production_dependencies=lock_root["production_dependencies"],
        root_build_dependencies=lock_root["build_dependencies"],
        root_required_dependencies=lock_root["required_dependencies"] if portable else None,
    )
    legal_manifest.correlate_lock_packages(coordinates, packages)
    legal_manifest.correlate_cache_packages(inputs["npm_cache"], packages)
    legal_manifest.correlate_installed_packages(inputs["node_modules"], packages)
    validate_scan_record(
        inputs["redistribution_scan"],
        packages,
        dist_tree_sha256=mapping(inputs["dist"], role="manifest dist")["tree_sha256"],
    )
    legal_manifest.validate_policy(
        manifest["policy"],
        project_license_sha256=project_policy.license_sha256,
        project_copyright_sha256=project_policy.copyright_sha256,
        project_licensing_sha256=project_policy.licensing_sha256,
        project_notice_sha256=project_policy.notice_sha256,
    )
    if manifest["scope"] != {
        "component": "Web Shell browser distribution and exact installed build closure",
        "dependency_closure": (
            "all lock coordinates recorded; only target-installed packages authenticated"
        ),
        "excludes": [
            "Branespace Core and Python dependencies",
            "Node.js or npm runtime redistribution",
        ],
    }:
        raise LegalInputError("legal manifest scope differs from closed policy")
    outputs = mapping(manifest["outputs"], role="legal outputs")
    exact_keys(
        outputs,
        {
            "license_texts",
            "project_license",
            "project_copyright",
            "project_licensing",
            "project_notice",
            "sbom",
            "third_party_notices",
        },
        role="legal outputs",
    )
    legal_manifest.correlate_project_output(source["project_license"], outputs["project_license"])
    legal_manifest.correlate_project_output(
        source["project_copyright"], outputs["project_copyright"]
    )
    legal_manifest.correlate_project_output(
        source["project_licensing"], outputs["project_licensing"]
    )
    legal_manifest.correlate_project_output(source["project_notice"], outputs["project_notice"])
    return packages, source, inputs, lock_inventory, outputs


def _validate_spec(spec: LegalBundleSpec) -> Path:
    if not isinstance(spec, LegalBundleSpec):
        raise LegalInputError("Web Shell legal bundle spec has the wrong type")
    source_root = canonical_existing_path(spec.source_root, role="Web Shell source repository")
    npm_cache = canonical_existing_path(spec.npm_cache, role="Web Shell npm cache")
    node_modules = canonical_existing_path(spec.node_modules, role="Web Shell node_modules")
    dist_root = canonical_existing_path(spec.dist_root, role="Web Shell dist")
    if spec.node_modules.name != "node_modules" or spec.dist_root.name != "dist":
        raise LegalInputError("Web Shell legal build directory roles are not exact")
    inputs = (source_root, npm_cache, node_modules, dist_root)
    if any(
        left == right or _is_within(left, right) or _is_within(right, left)
        for index, left in enumerate(inputs)
        for right in inputs[index + 1 :]
    ):
        raise LegalInputError("Web Shell legal input directory roles overlap")
    if type(spec.source_date_epoch) is not int or not 0 <= spec.source_date_epoch <= 253402300799:
        raise LegalInputError("SOURCE_DATE_EPOCH is invalid")
    _created(spec.source_date_epoch)
    _validate_namespace(spec.document_namespace)
    output = spec.output
    if not isinstance(output, Path) or not output.is_absolute():
        raise LegalInputError("Web Shell legal output path must be absolute")
    if os.fspath(output) != os.path.normpath(output) or not _safe_basename(output.name):
        raise LegalInputError("Web Shell legal output path is ambiguous")
    parent = canonical_existing_path(output.parent, role="Web Shell legal output parent")
    output = parent / output.name
    if os.path.lexists(output):
        raise LegalInputError("Web Shell legal output directory must be absent")
    if any(_is_within(output, root) for root in inputs):
        raise LegalInputError("Web Shell legal output cannot be inside an input tree")
    return output


def _resolve_project_policy(value: _ProjectLegalPolicy | None) -> _ProjectLegalPolicy:
    policy = _PRODUCTION_PROJECT_LEGAL_POLICY if value is None else value
    if not isinstance(policy, _ProjectLegalPolicy):
        raise LegalInputError("project legal policy has the wrong type")
    anchors = {
        "LICENSE": policy.license_sha256,
        "COPYRIGHT": policy.copyright_sha256,
        "LICENSING.md": policy.licensing_sha256,
        "NOTICE": policy.notice_sha256,
    }
    for name, anchor in anchors.items():
        if anchor is None or not SHA256_PATTERN.fullmatch(anchor):
            raise LegalInputError(
                f"project {name} digest anchor is not configured for public release"
            )
    if not policy.fixture and policy != _PRODUCTION_PROJECT_LEGAL_POLICY:
        raise LegalInputError("project legal policy is not the canonical production policy")
    return policy


def _validate_project_legal(
    license_bytes: object,
    copyright_bytes: object,
    licensing_bytes: object,
    notice_bytes: object,
    policy: _ProjectLegalPolicy,
) -> None:
    inputs = {
        "LICENSE": (license_bytes, policy.license_sha256),
        "COPYRIGHT": (copyright_bytes, policy.copyright_sha256),
        "LICENSING.md": (licensing_bytes, policy.licensing_sha256),
        "NOTICE": (notice_bytes, policy.notice_sha256),
    }
    if any(
        type(contents) is not bytes or not contents or digest(contents) != expected
        for contents, expected in inputs.values()
    ):
        raise LegalInputError("project legal bytes differ from the canonical policy")


def _publish_bundle(
    output: Path,
    payloads: Mapping[str, bytes],
    *,
    expected_source: GitLegalSource,
    expected_npm_cache: Path,
    expected_node_modules: Path,
    expected_dist_root: Path,
    project_policy: _ProjectLegalPolicy,
) -> LegalBundleIdentity:
    stage = Path(tempfile.mkdtemp(prefix=f".{output.name}-legal-", dir=output.parent))
    os.chmod(stage, 0o700)
    try:
        for relative, contents in sorted(payloads.items()):
            destination = stage / PurePosixPath(relative)
            destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            try:
                with destination.open("xb") as stream:
                    stream.write(contents)
                    stream.flush()
                    os.fsync(stream.fileno())
            except OSError as exc:
                raise LegalInputError("Web Shell legal stage could not be written") from exc
            os.chmod(destination, 0o644)
        for directory in sorted(
            (path for path in stage.rglob("*") if path.is_dir()),
            key=lambda item: len(item.parts),
            reverse=True,
        ):
            os.chmod(directory, 0o755)
        identity = validate_legal_bundle(
            stage,
            expected_package_json=expected_source.package_json,
            expected_package_lock=expected_source.package_lock,
            expected_project_license=expected_source.project_license,
            expected_project_copyright=expected_source.project_copyright,
            expected_project_licensing=expected_source.project_licensing,
            expected_project_notice=expected_source.project_notice,
            expected_source_commit=expected_source.commit,
            expected_npm_cache=expected_npm_cache,
            expected_node_modules=expected_node_modules,
            expected_dist_root=expected_dist_root,
            _project_legal_policy=project_policy,
        )
        try:
            publish_directory_no_replace(stage, output)
        except ReleaseValidationError as exc:
            raise LegalInputError(
                "Web Shell legal output could not be durably published without replacement"
            ) from exc
        return replace(identity, path=output)
    finally:
        if (
            stage.exists()
            and stage.parent == output.parent
            and stage.name.startswith(f".{output.name}-legal-")
        ):
            shutil.rmtree(stage)


def _validate_namespace(value: object) -> str:
    text = safe_string(value, role="SPDX document namespace")
    try:
        text.encode("ascii")
    except UnicodeEncodeError as exc:
        raise LegalInputError("SPDX document namespace must be ASCII") from exc
    parsed = urlsplit(text)
    if (
        len(text) > 512
        or parsed.scheme not in {"https", "urn"}
        or parsed.fragment
        or (parsed.scheme == "https" and (not parsed.hostname or parsed.username is not None))
    ):
        raise LegalInputError("SPDX document namespace is not an absolute release URI")
    return text


def _created(epoch: int) -> str:
    try:
        return datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError) as exc:
        raise LegalInputError("SOURCE_DATE_EPOCH cannot be represented as UTC") from exc


def _safe_basename(name: str) -> bool:
    try:
        encoded = name.encode("ascii")
    except UnicodeEncodeError:
        return False
    return bool(
        name not in {"", ".", ".."}
        and name == name.strip()
        and len(encoded) <= 128
        and "/" not in name
        and "\\" not in name
        and all(byte >= 0x20 and byte != 0x7F for byte in encoded)
    )


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def main(argv=None) -> int:
    from tools.web_shell.legal.web_shell_legal_cli import run

    return run(argv)


if __name__ == "__main__":
    raise SystemExit(main())
