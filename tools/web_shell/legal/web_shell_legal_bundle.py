"""Deterministic document and manifest construction for Web Shell legal evidence."""

from __future__ import annotations

from tools.web_shell.legal import web_shell_legal_manifest as legal_manifest
from tools.web_shell.legal.web_shell_legal_documents import build_notices, build_spdx
from tools.web_shell.legal.web_shell_legal_git import (
    PACKAGE_JSON_PATH,
    PACKAGE_LOCK_PATH,
    PROJECT_COPYRIGHT_PATH,
    PROJECT_LICENSE_PATH,
    PROJECT_LICENSING_PATH,
    PROJECT_NOTICE_PATH,
    GitLegalSource,
)
from tools.web_shell.legal.web_shell_legal_inventory import (
    ALLOWED_LICENSES,
    OFL_LICENSE_SHA256,
    LockModel,
    PackageCapture,
    text_path_from_digest,
)
from tools.web_shell.legal.web_shell_legal_redistribution import DIST_CONTENT_MODEL_ID, scan_record
from tools.web_shell.legal.web_shell_legal_scope import (
    BUILD_TARGET_V2_SCHEMA_ID,
    LOCK_COORDINATE_V2_SCHEMA_ID,
    MaterializationScope,
)
from tools.web_shell.legal.web_shell_legal_support import (
    FileRecord,
    TreeCapture,
    canonical_json_bytes,
    digest,
    record_tree_digest,
)


def construct_bundle(
    source: GitLegalSource,
    lock: LockModel,
    captured: PackageCapture,
    *,
    materialization: MaterializationScope,
    dist: TreeCapture,
    source_date_epoch: int,
    document_namespace: str,
    project_license_sha256: str,
    project_copyright_sha256: str,
    project_licensing_sha256: str,
    project_notice_sha256: str,
    created: str,
) -> tuple[dict[str, bytes], bytes]:
    """Build every canonical output from already captured and validated inputs."""

    packages = tuple(captured.packages)
    cache_records = tuple(captured.cache_records)
    install_records = tuple(captured.install_records)
    coordinates = tuple(materialization.coordinates)
    license_payloads: dict[str, bytes] = {}
    license_records: list[FileRecord] = []
    for contents in captured.legal_texts.values():
        sha256 = digest(contents)
        path = text_path_from_digest(sha256)
        license_records.append(FileRecord(path, len(contents), sha256))
        license_payloads[path] = contents
    license_records.sort(key=lambda record: record.path)
    sbom = build_spdx(
        packages,
        created=created,
        document_namespace=document_namespace,
        root_name=lock.root_name,
        root_version=lock.root_version,
        root_license=lock.root_license,
        root_production_dependencies=tuple(
            path
            for path in lock.root_production_dependencies
            if path in materialization.authenticated_paths
        ),
        root_build_dependencies=tuple(
            path
            for path in lock.root_build_dependencies
            if path in materialization.authenticated_paths
        ),
    )
    notices = build_notices(
        packages,
        created=created,
        full_lock_count=len(coordinates),
        excluded_optional_count=len(materialization.excluded_paths),
    )
    manifest = {
        "document_namespace": document_namespace,
        "inputs": _input_records(
            dist, packages, cache_records, install_records, materialization.build_target
        ),
        "lock_inventory": _lock_inventory(lock, packages, coordinates, materialization),
        "outputs": _output_records(source, tuple(license_records), sbom, notices),
        "policy": {
            "allowed_licenses": sorted(ALLOWED_LICENSES),
            # Owner-approved on 2026-08-25; validation remains coupled to exact
            # authenticated build-only scope and bounded dist evidence.
            "build_only_missing_license_text": "authenticated-and-no-bounded-dist-evidence",
            "dist_content_model_id": DIST_CONTENT_MODEL_ID,
            "dompurify_license_selection": "Apache-2.0",
            "ofl_1_1": {
                "path": "docs/release/licenses/OFL-1.1.txt",
                "sha256": OFL_LICENSE_SHA256,
            },
            "project_license_sha256": project_license_sha256,
            "project_copyright_sha256": project_copyright_sha256,
            "project_licensing_sha256": project_licensing_sha256,
            "project_notice_sha256": project_notice_sha256,
        },
        "schema_id": legal_manifest.SCHEMA_ID,
        "schema_version": 2,
        "scope": {
            "component": "Web Shell browser distribution and exact installed build closure",
            "dependency_closure": (
                "all lock coordinates recorded; only target-installed packages authenticated"
            ),
            "excludes": [
                "Branespace Core and Python dependencies",
                "Node.js or npm runtime redistribution",
            ],
        },
        "source": _source_records(source),
        "source_date_epoch": source_date_epoch,
    }
    manifest_bytes = canonical_json_bytes(manifest)
    payloads = {
        "manifest.json": manifest_bytes,
        "sbom.spdx.json": sbom,
        "THIRD_PARTY_NOTICES.txt": notices,
        "project/LICENSE.txt": source.project_license,
        "project/COPYRIGHT.txt": source.project_copyright,
        "project/LICENSING.md": source.project_licensing,
        "project/NOTICE.txt": source.project_notice,
        **license_payloads,
    }
    return payloads, manifest_bytes


def _input_records(
    dist: TreeCapture,
    packages,
    cache_records,
    install_records,
    build_target,
) -> dict[str, object]:
    return {
        "build_target": dict(build_target),
        "dist": {
            "file_count": len(dist.files),
            "total_bytes": dist.total_bytes,
            "tree_sha256": dist.tree_sha256,
        },
        "node_modules": {
            "installed_package_count": sum(record["installed"] for record in install_records),
            "package_count": len(install_records),
            "packages": list(install_records),
            "schema_id": legal_manifest.INSTALLED_TREE_SCHEMA_ID,
            "tree_sha256": legal_manifest.record_set_digest(
                legal_manifest.INSTALLED_TREE_SCHEMA_ID, install_records
            ),
        },
        "npm_cache": {
            "schema_id": legal_manifest.CACHE_INVENTORY_SCHEMA_ID,
            "tarball_count": len(cache_records),
            "tarballs": list(cache_records),
            "tree_sha256": legal_manifest.record_set_digest(
                legal_manifest.CACHE_INVENTORY_SCHEMA_ID, cache_records
            ),
        },
        "redistribution_scan": scan_record(dist, packages),
    }


def _lock_inventory(lock, packages, coordinates, materialization) -> dict[str, object]:
    portable = materialization.build_target["schema_id"] == BUILD_TARGET_V2_SCHEMA_ID
    schema = LOCK_COORDINATE_V2_SCHEMA_ID if portable else legal_manifest.LOCK_INVENTORY_SCHEMA_ID
    return {
        "counts": {
            "authenticated_installed": len(packages),
            "build_only": sum(item["scope"] == "build_only" for item in coordinates),
            "full_lock": len(coordinates),
            "lock_only_excluded_optional": len(materialization.excluded_paths),
            "production": sum(item["scope"] != "build_only" for item in coordinates),
            "production_and_build": sum(
                item["scope"] == "production_and_build" for item in coordinates
            ),
            "redistributed_build_only": sum(
                package["scope"] == "build_only" and package["redistributed"] is True
                for package in packages
            ),
        },
        "coordinates": list(coordinates),
        "coordinates_tree_sha256": legal_manifest.record_set_digest(schema, coordinates),
        "packages": list(packages),
        "packages_tree_sha256": legal_manifest.record_set_digest(
            legal_manifest.AUTHENTICATED_LEGAL_SCHEMA_ID, packages
        ),
        "root": {
            **(
                {"required_dependencies": list(lock.root_required_dependencies)} if portable else {}
            ),
            "build_dependencies": list(lock.root_build_dependencies),
            "license": lock.root_license,
            "name": lock.root_name,
            "production_dependencies": list(lock.root_production_dependencies),
            "version": lock.root_version,
        },
        "schema_id": schema,
    }


def _output_records(source, license_records, sbom, notices) -> dict[str, object]:
    return {
        "license_texts": {
            "file_count": len(license_records),
            "files": [record.as_value() for record in license_records],
            "root": "licenses",
            "tree_sha256": record_tree_digest(license_records),
        },
        "project_license": legal_manifest.output_record(
            "project/LICENSE.txt", source.project_license
        ),
        "project_copyright": legal_manifest.output_record(
            "project/COPYRIGHT.txt", source.project_copyright
        ),
        "project_licensing": legal_manifest.output_record(
            "project/LICENSING.md", source.project_licensing
        ),
        "project_notice": legal_manifest.output_record("project/NOTICE.txt", source.project_notice),
        "sbom": legal_manifest.output_record("sbom.spdx.json", sbom),
        "third_party_notices": legal_manifest.output_record("THIRD_PARTY_NOTICES.txt", notices),
    }


def _source_records(source: GitLegalSource) -> dict[str, object]:
    return {
        "commit": source.commit,
        "package_json": legal_manifest.source_record(PACKAGE_JSON_PATH, source.package_json),
        "package_lock": legal_manifest.source_record(PACKAGE_LOCK_PATH, source.package_lock),
        "project_license": legal_manifest.source_record(
            PROJECT_LICENSE_PATH, source.project_license
        ),
        "project_copyright": legal_manifest.source_record(
            PROJECT_COPYRIGHT_PATH, source.project_copyright
        ),
        "project_licensing": legal_manifest.source_record(
            PROJECT_LICENSING_PATH, source.project_licensing
        ),
        "project_notice": legal_manifest.source_record(PROJECT_NOTICE_PATH, source.project_notice),
    }
