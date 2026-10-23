"""Build and independently revalidate the normalized seven-repository archive."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath

from tools.compatibility.compatibility_lock import validate_compatibility_lock_bytes
from tools.compatibility.compatibility_primitives import (
    CompatibilityLockError,
    canonical_json_bytes,
    parse_json_object,
)
from tools.plugin_source_release.archive_io import (
    MAX_ARCHIVE_FILES,
    ArchiveFile,
    publish_file_no_replace,
    read_archive_file,
    read_normalized_archive,
    render_archive,
    rollback_published_file,
)
from tools.plugin_source_release.capture import (
    capture_repositories,
    catalog_tree_sha256_from_files,
    derive_catalog_from_source,
    git_tree_sha1,
    source_tree_sha256,
)
from tools.plugin_source_release.documents import (
    derive_public_compatibility_projection,
    derive_spdx_document_namespace,
    digest_addressed_text_path,
    render_manifest,
    render_spdx,
    render_third_party_notices,
    repository_manifest_records,
    runtime_dependency_record,
    sha256,
)
from tools.plugin_source_release.model import (
    AGPL_3_ONLY_LICENSE_SHA256,
    ARCHIVE_PROFILE,
    CATALOG_TREE_DIGEST_PROTOCOL,
    MANIFEST_PATH,
    PROJECTION_PATH,
    PROJECTION_SCHEMA_ID,
    PROJECTION_SCHEMA_VERSION,
    ROLE_CONTRACTS,
    ROLE_NAMES,
    SCHEMA_ID,
    SCHEMA_VERSION,
    SOURCE_DATE_EPOCH,
    SOURCE_TREE_DIGEST_PROTOCOL,
    SPDX_PATH,
    THIRD_PARTY_NOTICES_PATH,
    CapturedFile,
    PluginSourceArtifactIdentity,
    PluginSourceReleaseError,
    PluginSourceReleasePolicy,
    PluginSourceReleaseSpec,
)
from tools.release_foundation.bundle_io import canonical_absent_output, read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.repository import verify_exact_pinned_worktree

_SHA1_PATTERN = re.compile(r"[0-9a-f]{40}")
_SHA256_PATTERN = re.compile(r"sha256:[0-9a-f]{64}")
_SAFE_PATH_PATTERN = re.compile(r"[A-Za-z0-9._+@/-]+")


def build_plugin_source_artifact(
    spec: PluginSourceReleaseSpec,
) -> PluginSourceArtifactIdentity:
    """Construct and transactionally replay one deterministic candidate archive.

    The returned digest is candidate identity for later public-manifest binding. This
    construction replay is not independent authentication or release qualification.
    """

    try:
        output = canonical_absent_output(
            spec.output,
            forbidden_roots=tuple(repository.root for repository in spec.repositories),
        )
    except ReleaseValidationError as exc:
        raise PluginSourceReleaseError(
            "plugin source release output already exists or is invalid"
        ) from exc
    if not output.name.endswith(".tar.gz"):
        raise PluginSourceReleaseError("plugin source release output must end in .tar.gz")
    input_paths = (spec.compatibility_lock, spec.shared_license, spec.shared_notice)
    _reject_output_input_alias(output, input_paths)
    compatibility_lock_bytes = _read_input(
        spec.compatibility_lock,
        label="compatibility lock",
    )
    license_bytes = _read_input(spec.shared_license, label="shared AGPL-3.0-only license")
    notice_bytes = _read_input(spec.shared_notice, label="owner NOTICE")
    lock = _validate_lock(compatibility_lock_bytes)
    _validate_legal_inputs(license_bytes, notice_bytes, policy=spec.policy)

    captures = capture_repositories(
        spec.repositories,
        compatibility_lock=lock,
    )
    full_lock_sha256 = sha256(compatibility_lock_bytes)
    projection = derive_public_compatibility_projection(
        lock,
        full_lock_sha256=full_lock_sha256,
    )
    projection_bytes = canonical_json_bytes(projection)
    core_wheel = _mapping(_mapping(lock["artifacts"], "artifacts")["core_wheel"], "core wheel")
    records = repository_manifest_records(
        captures,
        full_lock_sha256=full_lock_sha256,
        core_wheel=core_wheel,
    )
    document_namespace = derive_spdx_document_namespace(
        _mapping(projection["release"], "release"),
        full_lock_sha256=full_lock_sha256,
    )
    spdx_bytes = render_spdx(
        records,
        release=_mapping(projection["release"], "release"),
        document_namespace=document_namespace,
    )
    third_party_notices_bytes = render_third_party_notices(
        records,
        license_sha256=sha256(license_bytes),
        notice_sha256=sha256(notice_bytes),
    )
    license_path = digest_addressed_text_path(license_bytes)
    notice_path = digest_addressed_text_path(notice_bytes)
    if license_path == notice_path:
        raise PluginSourceReleaseError("shared license and NOTICE texts must be distinct")
    manifest_bytes = render_manifest(
        repository_records=records,
        full_lock_sha256=full_lock_sha256,
        projection_sha256=sha256(projection_bytes),
        document_namespace=document_namespace,
        license_path=license_path,
        license_sha256=sha256(license_bytes),
        notice_path=notice_path,
        notice_sha256=sha256(notice_bytes),
        spdx_sha256=sha256(spdx_bytes),
        third_party_notices_sha256=sha256(third_party_notices_bytes),
    )
    archive_files: dict[str, ArchiveFile] = {
        MANIFEST_PATH: ArchiveFile(0o644, manifest_bytes),
        PROJECTION_PATH: ArchiveFile(0o644, projection_bytes),
        SPDX_PATH: ArchiveFile(0o644, spdx_bytes),
        THIRD_PARTY_NOTICES_PATH: ArchiveFile(0o644, third_party_notices_bytes),
        license_path: ArchiveFile(0o644, license_bytes),
        notice_path: ArchiveFile(0o644, notice_bytes),
    }
    for capture in captures:
        for file in capture.source_files:
            _add_archive_file(
                archive_files,
                f"sources/{capture.contract.role}/{file.relative}",
                file,
            )
        for file in capture.catalog_files:
            _add_archive_file(
                archive_files,
                f"{capture.catalog_path}/{file.relative}",
                file,
            )
    archive_bytes = render_archive(archive_files)
    expected_archive_sha256 = sha256(archive_bytes)
    identity = _validate_archive_bytes(
        archive_bytes,
        path=output,
        compatibility_lock_bytes=compatibility_lock_bytes,
        policy=spec.policy,
        expected_archive_sha256=expected_archive_sha256,
    )

    _validate_build_inputs_current(
        spec,
        snapshots=(compatibility_lock_bytes, license_bytes, notice_bytes),
        phase="before candidate publication",
    )
    publication = publish_file_no_replace(output, archive_bytes)
    try:
        published = validate_plugin_source_artifact(
            output,
            expected_archive_sha256=expected_archive_sha256,
            compatibility_lock=spec.compatibility_lock,
            policy=spec.policy,
        )
        _validate_build_inputs_current(
            spec,
            snapshots=(compatibility_lock_bytes, license_bytes, notice_bytes),
            phase="during published candidate replay",
        )
        if published != identity:
            raise PluginSourceReleaseError("published plugin source artifact identity changed")
        return published
    except BaseException as exc:
        if not rollback_published_file(output, publication):
            raise PluginSourceReleaseError(
                "published plugin source artifact failed replay and exact-inode rollback"
            ) from exc
        raise


def _validate_build_inputs_current(
    spec: PluginSourceReleaseSpec,
    *,
    snapshots: tuple[bytes, bytes, bytes],
    phase: str,
) -> None:
    for root, commit in dict.fromkeys((r.root, r.commit) for r in spec.repositories):
        try:
            verify_exact_pinned_worktree(root, commit, "plugin source")
        except Exception as exc:
            raise PluginSourceReleaseError(f"plugin source repository changed {phase}") from exc
    input_paths = (spec.compatibility_lock, spec.shared_license, spec.shared_notice)
    for path, expected, label in zip(
        input_paths,
        snapshots,
        ("compatibility lock", "shared AGPL-3.0-only license", "owner NOTICE"),
        strict=True,
    ):
        if _read_input(path, label=label) != expected:
            raise PluginSourceReleaseError(f"{label} changed {phase}")


def validate_plugin_source_artifact(
    path: Path,
    *,
    expected_archive_sha256: str,
    compatibility_lock: Path,
    policy: PluginSourceReleasePolicy,
) -> PluginSourceArtifactIdentity:
    """Validate authenticated bytes structurally against a held private full lock.

    The caller must obtain ``expected_archive_sha256`` from a separately authenticated
    public-manifest authority. The held lock proves structural/correlation facts only;
    neither the lock nor metadata inside this archive authenticates the outer bytes.
    """

    archive_bytes = read_archive_file(path)
    _validate_outer_digest(archive_bytes, expected_archive_sha256)
    lock_bytes = _read_input(compatibility_lock, label="compatibility lock")
    identity = _validate_archive_bytes(
        archive_bytes,
        path=path.expanduser().absolute(),
        compatibility_lock_bytes=lock_bytes,
        policy=policy,
        expected_archive_sha256=expected_archive_sha256,
    )
    if _read_input(compatibility_lock, label="compatibility lock") != lock_bytes:
        raise PluginSourceReleaseError("compatibility lock changed during artifact validation")
    if read_archive_file(path) != archive_bytes:
        raise PluginSourceReleaseError("plugin source artifact changed during validation")
    return identity


def _validate_archive_bytes(
    archive_bytes: bytes,
    *,
    path: Path,
    compatibility_lock_bytes: bytes,
    policy: PluginSourceReleasePolicy,
    expected_archive_sha256: str,
) -> PluginSourceArtifactIdentity:
    _validate_outer_digest(archive_bytes, expected_archive_sha256)
    lock = _validate_lock(compatibility_lock_bytes)
    members = read_normalized_archive(archive_bytes)
    manifest_member = _required_file(members, MANIFEST_PATH)
    if manifest_member.mode != 0o644:
        raise PluginSourceReleaseError("plugin source manifest mode is invalid")
    manifest_bytes = manifest_member.contents
    manifest = _parse_canonical_object(manifest_bytes, label="plugin source manifest")
    _require_keys(
        manifest,
        {
            "schema_id",
            "schema_version",
            "distribution_kind",
            "archive_profile",
            "source_tree_digest_protocol",
            "catalog_tree_digest_protocol",
            "source_date_epoch",
            "compatibility",
            "repositories",
            "legal",
        },
        "plugin source manifest",
    )
    if (
        manifest["schema_id"] != SCHEMA_ID
        or _integer(manifest["schema_version"], "schema_version") != SCHEMA_VERSION
        or manifest["distribution_kind"] != "first_party_source_and_installable_catalog_transport"
        or manifest["archive_profile"] != ARCHIVE_PROFILE
        or manifest["source_tree_digest_protocol"] != SOURCE_TREE_DIGEST_PROTOCOL
        or manifest["catalog_tree_digest_protocol"] != CATALOG_TREE_DIGEST_PROTOCOL
        or "plugin_id" in manifest
        or "plugin_version" in manifest
    ):
        raise PluginSourceReleaseError("plugin source manifest contract is invalid")
    epoch = _integer(manifest["source_date_epoch"], "source_date_epoch")
    if epoch != SOURCE_DATE_EPOCH:
        raise PluginSourceReleaseError("plugin source manifest does not use the release epoch")

    full_lock_sha256 = sha256(compatibility_lock_bytes)
    compatibility = _mapping(manifest["compatibility"], "compatibility")
    _require_keys(
        compatibility,
        {"full_lock_sha256", "projection_path", "projection_sha256"},
        "compatibility",
    )
    if (
        compatibility["full_lock_sha256"] != full_lock_sha256
        or compatibility["projection_path"] != PROJECTION_PATH
    ):
        raise PluginSourceReleaseError("compatibility projection coordinate is invalid")
    projection_member = _required_file(members, PROJECTION_PATH)
    if projection_member.mode != 0o644:
        raise PluginSourceReleaseError("compatibility projection mode is invalid")
    projection_bytes = projection_member.contents
    if compatibility["projection_sha256"] != sha256(projection_bytes):
        raise PluginSourceReleaseError("compatibility projection digest is invalid")
    projection = _parse_canonical_object(
        projection_bytes,
        label="public compatibility projection",
    )
    expected_projection = derive_public_compatibility_projection(
        lock,
        full_lock_sha256=full_lock_sha256,
    )
    if projection_bytes != canonical_json_bytes(expected_projection):
        raise PluginSourceReleaseError("public compatibility projection differs from the held lock")
    _validate_projection_shape(projection)

    records = _sequence(manifest["repositories"], "repositories")
    if len(records) != len(ROLE_CONTRACTS):
        raise PluginSourceReleaseError("plugin source manifest must contain seven repositories")
    allowed_paths = {MANIFEST_PATH, PROJECTION_PATH}
    validated_records: list[Mapping[str, object]] = []
    core_wheel = _mapping(_mapping(lock["artifacts"], "artifacts")["core_wheel"], "core wheel")
    for contract, value in zip(ROLE_CONTRACTS, records, strict=True):
        record = _mapping(value, "repository record")
        _validate_repository_record(
            record,
            contract=contract,
            members=members,
            projection=projection,
            full_lock_sha256=full_lock_sha256,
            core_wheel=core_wheel,
            allowed_paths=allowed_paths,
        )
        validated_records.append(record)

    legal = _mapping(manifest["legal"], "legal")
    _require_keys(
        legal,
        {
            "license_expression",
            "shared_license",
            "shared_notice",
            "spdx",
            "third_party_notices",
            "spdx_document_namespace",
        },
        "legal",
    )
    if legal["license_expression"] != "AGPL-3.0-only":
        raise PluginSourceReleaseError("plugin source legal expression is invalid")
    license_bytes = _validate_legal_coordinate(
        legal["shared_license"],
        label="shared license",
        members=members,
        allowed_paths=allowed_paths,
    )
    notice_bytes = _validate_legal_coordinate(
        legal["shared_notice"],
        label="shared NOTICE",
        members=members,
        allowed_paths=allowed_paths,
    )
    _validate_legal_inputs(license_bytes, notice_bytes, policy=policy)
    if _mapping(legal["shared_license"], "shared license")["path"] != digest_addressed_text_path(
        license_bytes
    ) or _mapping(legal["shared_notice"], "shared NOTICE")["path"] != digest_addressed_text_path(
        notice_bytes
    ):
        raise PluginSourceReleaseError("legal text is not stored at its digest address")
    namespace = _text(legal["spdx_document_namespace"], "SPDX document namespace")
    expected_namespace = derive_spdx_document_namespace(
        _mapping(projection["release"], "release"),
        full_lock_sha256=full_lock_sha256,
    )
    if namespace != expected_namespace:
        raise PluginSourceReleaseError("SPDX document namespace is not release-derived")
    expected_spdx = render_spdx(
        validated_records,
        release=_mapping(projection["release"], "release"),
        document_namespace=namespace,
    )
    _validate_generated_coordinate(
        legal["spdx"],
        expected_path=SPDX_PATH,
        expected_bytes=expected_spdx,
        members=members,
        allowed_paths=allowed_paths,
        label="SPDX document",
    )
    expected_notices = render_third_party_notices(
        validated_records,
        license_sha256=sha256(license_bytes),
        notice_sha256=sha256(notice_bytes),
    )
    _validate_generated_coordinate(
        legal["third_party_notices"],
        expected_path=THIRD_PARTY_NOTICES_PATH,
        expected_bytes=expected_notices,
        members=members,
        allowed_paths=allowed_paths,
        label="third-party notices",
    )
    if set(members) != allowed_paths:
        raise PluginSourceReleaseError("plugin source archive contains undeclared material")
    normalized = render_archive(members)
    if normalized != archive_bytes:
        raise PluginSourceReleaseError(
            "plugin source archive is not normalized deterministic bytes"
        )
    return PluginSourceArtifactIdentity(
        path=path,
        archive_sha256=sha256(archive_bytes),
        manifest_sha256=sha256(manifest_bytes),
        compatibility_projection_sha256=sha256(projection_bytes),
        full_compatibility_lock_sha256=full_lock_sha256,
    )


def _validate_repository_record(
    record: Mapping[str, object],
    *,
    contract: object,
    members: Mapping[str, ArchiveFile],
    projection: Mapping[str, object],
    full_lock_sha256: str,
    core_wheel: Mapping[str, object],
    allowed_paths: set[str],
) -> None:
    from tools.plugin_source_release.model import RoleContract

    if type(contract) is not RoleContract:
        raise PluginSourceReleaseError("repository role contract is invalid")
    source_pins = _mapping(projection["source_pins"], "source_pins")
    pin = _mapping(source_pins[contract.role], "source pin")
    _require_keys(
        record,
        {
            *({"source_subpath"} if "source_subpath" in pin else set()),
            "role",
            "repository_id",
            "commit",
            "git_tree_sha1",
            "plugin_key",
            "plugin_id",
            "plugin_version",
            "source_root",
            "source_tree_sha256",
            "source_files_count",
            "source_total_size",
            "source_files",
            "catalog_root",
            "catalog_tree_sha256",
            "catalog_files",
            "runtime_dependencies",
            "external_prerequisites",
        },
        "repository record",
    )
    plugins = _mapping(projection["plugins"], "plugins")
    locked_plugin = _mapping(plugins[contract.plugin_key], "plugin")
    catalogs = _mapping(projection["catalogs"], "catalogs")
    locked_catalog = _mapping(catalogs[contract.role], "catalog")
    if (
        record["role"] != contract.role
        or pin
        != {
            "repository_id": record["repository_id"],
            "commit": record["commit"],
            **({"source_subpath": record["source_subpath"]} if "source_subpath" in record else {}),
        }
        or _SHA1_PATTERN.fullmatch(_text(record["commit"], "repository commit")) is None
        or _SHA1_PATTERN.fullmatch(_text(record["git_tree_sha1"], "Git tree")) is None
        or record["plugin_key"] != contract.plugin_key
        or record["plugin_id"] != contract.plugin_id
        or record["plugin_id"] != locked_plugin["plugin_id"]
        or record["plugin_version"] != locked_plugin["plugin_version"]
        or record["source_root"] != f"sources/{contract.role}"
        or record["catalog_root"] != locked_catalog["bundle_path"]
        or record["catalog_tree_sha256"] != locked_catalog["tree_sha256"]
        or record["external_prerequisites"]
        != [dict(item) for item in contract.external_prerequisites]
    ):
        raise PluginSourceReleaseError(
            "repository manifest record differs from its frozen contract"
        )

    source_files = _capture_record_files(
        record["source_files"],
        archive_root=f"sources/{contract.role}",
        members=members,
        allowed_paths=allowed_paths,
        label="source files",
    )
    if (
        _integer(record["source_files_count"], "source_files_count") != len(source_files)
        or _integer(record["source_total_size"], "source_total_size")
        != sum(len(file.contents) for file in source_files)
        or record["source_tree_sha256"] != source_tree_sha256(source_files)
        or record["git_tree_sha1"] != git_tree_sha1(source_files)
    ):
        raise PluginSourceReleaseError("source tree inventory digest is invalid")
    derived_catalog, plugin_record, corroboration = derive_catalog_from_source(
        contract,
        source_files,
    )
    if plugin_record != locked_plugin:
        raise PluginSourceReleaseError("source plugin projection differs from the held lock")
    expected_runtime_dependencies = runtime_dependency_record(
        contract,
        corroboration=corroboration,
        full_lock_sha256=full_lock_sha256,
        core_wheel=core_wheel,
        repository_commit=_text(record["commit"], "repository commit"),
        source_pin=pin,
        git_tree_sha1=_text(record["git_tree_sha1"], "Git tree"),
        source_tree_sha256=_text(record["source_tree_sha256"], "source tree digest"),
        runtime_artifact_revision=_text(
            plugin_record.get("runtime_artifact_revision"),
            "runtime artifact revision",
        ),
    )
    if record["runtime_dependencies"] != expected_runtime_dependencies:
        raise PluginSourceReleaseError(
            "runtime dependency declaration or qualification binding is invalid"
        )
    catalog_files = _capture_record_files(
        record["catalog_files"],
        archive_root=_safe_relative(record["catalog_root"]),
        members=members,
        allowed_paths=allowed_paths,
        label="catalog files",
    )
    if catalog_files != derived_catalog:
        raise PluginSourceReleaseError("installable catalog is not the source manifest whitelist")
    if record["catalog_tree_sha256"] != catalog_tree_sha256_from_files(catalog_files):
        raise PluginSourceReleaseError("installable catalog tree digest is invalid")


def _capture_record_files(
    value: object,
    *,
    archive_root: str,
    members: Mapping[str, ArchiveFile],
    allowed_paths: set[str],
    label: str,
) -> tuple[CapturedFile, ...]:
    records = _sequence(value, label)
    if not records or len(records) > MAX_ARCHIVE_FILES:
        raise PluginSourceReleaseError(f"{label} inventory is invalid")
    files: list[CapturedFile] = []
    for value_record in records:
        record = _mapping(value_record, label)
        _require_keys(record, {"path", "git_mode", "size", "sha256"}, label)
        relative = _safe_relative(record["path"])
        mode_text = record["git_mode"]
        if mode_text not in {"100644", "100755"}:
            raise PluginSourceReleaseError(f"{label} contains an invalid Git mode")
        archive_path = _safe_relative(f"{archive_root}/{relative}")
        member = _required_file(members, archive_path)
        expected_mode = 0o755 if mode_text == "100755" else 0o644
        if (
            member.mode != expected_mode
            or _integer(record["size"], f"{label} size") != len(member.contents)
            or record["sha256"] != sha256(member.contents)
        ):
            raise PluginSourceReleaseError(f"{label} record differs from archived bytes")
        if archive_path in allowed_paths:
            raise PluginSourceReleaseError("plugin source archive repeats a declared path")
        allowed_paths.add(archive_path)
        files.append(CapturedFile(relative=relative, mode=expected_mode, contents=member.contents))
    ordered = tuple(sorted(files, key=lambda file: file.relative))
    if tuple(files) != ordered or len({file.relative for file in files}) != len(files):
        raise PluginSourceReleaseError(f"{label} is not one sorted unique inventory")
    return ordered


def _validate_projection_shape(projection: Mapping[str, object]) -> None:
    _require_keys(
        projection,
        {
            "schema_id",
            "schema_version",
            "full_compatibility_lock_sha256",
            "release",
            "source_pins",
            "catalogs",
            "plugins",
            "provider_sidecars",
        },
        "public compatibility projection",
    )
    if (
        projection["schema_id"] != PROJECTION_SCHEMA_ID
        or _integer(projection["schema_version"], "projection schema_version")
        != PROJECTION_SCHEMA_VERSION
        or set(_mapping(projection["source_pins"], "source_pins")) != set(ROLE_NAMES)
        or set(_mapping(projection["plugins"], "plugins"))
        != {contract.plugin_key for contract in ROLE_CONTRACTS}
        or set(_mapping(projection["catalogs"], "catalogs")) != {"digest_protocol", *ROLE_NAMES}
    ):
        raise PluginSourceReleaseError("public compatibility projection inventory is invalid")


def _validate_legal_coordinate(
    value: object,
    *,
    label: str,
    members: Mapping[str, ArchiveFile],
    allowed_paths: set[str],
) -> bytes:
    coordinate = _mapping(value, label)
    _require_keys(coordinate, {"path", "sha256"}, label)
    path = _safe_relative(coordinate["path"])
    member = _required_file(members, path)
    contents = member.contents
    if member.mode != 0o644 or coordinate["sha256"] != sha256(contents) or path in allowed_paths:
        raise PluginSourceReleaseError(f"{label} coordinate is invalid")
    allowed_paths.add(path)
    return contents


def _validate_generated_coordinate(
    value: object,
    *,
    expected_path: str,
    expected_bytes: bytes,
    members: Mapping[str, ArchiveFile],
    allowed_paths: set[str],
    label: str,
) -> None:
    coordinate = _mapping(value, label)
    _require_keys(coordinate, {"path", "sha256"}, label)
    member = _required_file(members, expected_path)
    if (
        coordinate != {"path": expected_path, "sha256": sha256(expected_bytes)}
        or member.contents != expected_bytes
        or member.mode != 0o644
        or expected_path in allowed_paths
    ):
        raise PluginSourceReleaseError(f"{label} coordinate is invalid")
    allowed_paths.add(expected_path)


def _validate_legal_inputs(
    license_bytes: bytes,
    notice_bytes: bytes,
    *,
    policy: PluginSourceReleasePolicy,
) -> None:
    if policy.approved_license_sha256 is None or policy.approved_license_expression is None:
        raise PluginSourceReleaseError("owner-approved shared LICENSE policy is unset")
    if (
        policy.approved_license_expression != "AGPL-3.0-only"
        or policy.approved_license_sha256 != AGPL_3_ONLY_LICENSE_SHA256
    ):
        raise PluginSourceReleaseError("shared license policy is unsupported")
    if sha256(license_bytes) != policy.approved_license_sha256:
        raise PluginSourceReleaseError("shared license differs from its approved digest")
    if policy.approved_notice_sha256 is None:
        raise PluginSourceReleaseError("owner-approved shared NOTICE digest is unset")
    if sha256(notice_bytes) != policy.approved_notice_sha256:
        raise PluginSourceReleaseError("owner NOTICE differs from its approved digest")
    try:
        notice = notice_bytes.decode("utf-8")
    except UnicodeError as exc:
        raise PluginSourceReleaseError("owner NOTICE must be UTF-8 text") from exc
    if not notice.strip() or not notice.endswith("\n") or "\0" in notice:
        raise PluginSourceReleaseError("owner NOTICE is empty or non-canonical text")


def _add_archive_file(
    inventory: dict[str, ArchiveFile],
    path: str,
    file: CapturedFile,
) -> None:
    safe = _safe_relative(path)
    if safe in inventory:
        raise PluginSourceReleaseError("plugin source archive paths overlap")
    inventory[safe] = ArchiveFile(file.mode, file.contents)


def _parse_canonical_object(raw: bytes, *, label: str) -> dict[str, object]:
    try:
        value = parse_json_object(raw, label=label)
        if canonical_json_bytes(value) != raw:
            raise PluginSourceReleaseError(f"{label} is not canonical JSON")
        return value
    except CompatibilityLockError as exc:
        raise PluginSourceReleaseError(f"{label} is invalid") from exc


def _validate_lock(raw: bytes) -> dict[str, object]:
    try:
        return validate_compatibility_lock_bytes(raw)
    except CompatibilityLockError as exc:
        raise PluginSourceReleaseError("held compatibility lock is invalid") from exc


def _validate_outer_digest(contents: bytes, expected: str) -> None:
    if type(expected) is not str or _SHA256_PATTERN.fullmatch(expected) is None:
        raise PluginSourceReleaseError("authenticated plugin source archive digest is invalid")
    if sha256(contents) != expected:
        raise PluginSourceReleaseError(
            "plugin source archive differs from its authenticated outer digest"
        )


def _read_input(path: Path, *, label: str) -> bytes:
    try:
        return read_regular_input(path, label=label)
    except Exception as exc:
        raise PluginSourceReleaseError(f"{label} is unavailable or unstable") from exc


def _reject_output_input_alias(output: Path, inputs: Sequence[Path]) -> None:
    for path in inputs:
        try:
            resolved = path.expanduser().resolve(strict=True)
        except OSError as exc:
            raise PluginSourceReleaseError("plugin source release input is unavailable") from exc
        if output == resolved:
            raise PluginSourceReleaseError("plugin source release output aliases an input")


def _required_file(members: Mapping[str, ArchiveFile], path: str) -> ArchiveFile:
    try:
        return members[path]
    except KeyError as exc:
        raise PluginSourceReleaseError(
            "plugin source archive is missing declared material"
        ) from exc


def _safe_relative(value: object) -> str:
    if type(value) is not str or _SAFE_PATH_PATTERN.fullmatch(value) is None:
        raise PluginSourceReleaseError("plugin source archive path is not canonical ASCII")
    path = PurePosixPath(value)
    if (
        not value
        or value != value.strip()
        or path.is_absolute()
        or value != path.as_posix()
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        raise PluginSourceReleaseError("plugin source archive path is unsafe")
    return value


def _mapping(value: object, label: str) -> Mapping[str, object]:
    if type(value) is not dict:
        raise PluginSourceReleaseError(f"{label} is not an exact object")
    return value


def _sequence(value: object, label: str) -> Sequence[object]:
    if type(value) is not list:
        raise PluginSourceReleaseError(f"{label} is not an exact list")
    return value


def _text(value: object, label: str) -> str:
    if type(value) is not str or not value:
        raise PluginSourceReleaseError(f"{label} is not exact text")
    return value


def _integer(value: object, label: str) -> int:
    if type(value) is not int:
        raise PluginSourceReleaseError(f"{label} is not an exact integer")
    return value


def _require_keys(value: Mapping[str, object], expected: set[str], label: str) -> None:
    if set(value) != expected:
        raise PluginSourceReleaseError(f"{label} has missing or unknown fields")


__all__ = ("build_plugin_source_artifact", "validate_plugin_source_artifact")
