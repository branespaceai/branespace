"""Canonical release-tag receipt generation and annotated-tag verification."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from tools.compatibility.compatibility_lock import (
    ACCEPTANCE_AUDIT_BUNDLE_PATH,
    CHECKSUM_FILENAME,
    LOCK_FILENAME,
    RELEASE_TAG_NAME,
    CompatibilityLockError,
    canonical_json_bytes,
    load_compatibility_lock,
    validate_release_tag_receipt_bytes,
)
from tools.release_foundation.bundle_io import (
    canonical_existing_bundle_root as _canonical_existing_bundle_root,
)
from tools.release_foundation.bundle_io import (
    git_bytes as _git_bytes,
)
from tools.release_foundation.bundle_io import (
    git_text as _git_text,
)
from tools.release_foundation.bundle_io import (
    read_regular_input as _read_regular_input,
)
from tools.release_foundation.durable_record import publish_durable_record
from tools.release_support.bundle import BundleRepository
from tools.release_support.compatibility import verify_release_bundle
from tools.release_support.identity import REPOSITORY_ROOT, ReleaseValidationError


@dataclass(frozen=True, slots=True)
class _TagSnapshot:
    object_id: str
    raw: bytes
    message: bytes


def create_tag_receipt(
    output: Path,
    *,
    bundle_root: Path,
    runtime_pin: str,
    closeout: BundleRepository,
    ollama_provider_repository: Path,
    openai_provider_repository: Path,
    public_text_link_filter_repository: Path,
    agentic_engine_repository: Path,
    memory_repository: Path,
    macos_computer_repository: Path,
    spatial_local_lexical_repository: Path,
    tag_name: str,
    _clock: Callable[[], datetime] | None = None,
) -> Path:
    """Generate T after qualified verification without creating a Git tag."""

    if tag_name != RELEASE_TAG_NAME:
        raise ReleaseValidationError(f"release tag name must be {RELEASE_TAG_NAME}")
    _verify_qualified(
        bundle_root,
        runtime_pin=runtime_pin,
        closeout=closeout,
        ollama_provider_repository=ollama_provider_repository,
        openai_provider_repository=openai_provider_repository,
        public_text_link_filter_repository=public_text_link_filter_repository,
        agentic_engine_repository=agentic_engine_repository,
        memory_repository=memory_repository,
        macos_computer_repository=macos_computer_repository,
        spatial_local_lexical_repository=spatial_local_lexical_repository,
    )
    root, lock, lock_bytes, audit_bytes, checksums_bytes = _bundle_receipt_inputs(bundle_root)
    _verify_qualified(
        root,
        runtime_pin=runtime_pin,
        closeout=closeout,
        ollama_provider_repository=ollama_provider_repository,
        openai_provider_repository=openai_provider_repository,
        public_text_link_filter_repository=public_text_link_filter_repository,
        agentic_engine_repository=agentic_engine_repository,
        memory_repository=memory_repository,
        macos_computer_repository=macos_computer_repository,
        spatial_local_lexical_repository=spatial_local_lexical_repository,
    )
    final_inputs = _bundle_receipt_inputs(root)
    if final_inputs[2:] != (lock_bytes, audit_bytes, checksums_bytes):
        raise ReleaseValidationError("release bundle changed during tag-receipt generation")
    destination = _canonical_absent_receipt_output(
        output,
        closeout=closeout,
        forbidden_roots=(
            root,
            ollama_provider_repository,
            openai_provider_repository,
            public_text_link_filter_repository,
            agentic_engine_repository,
            memory_repository,
            macos_computer_repository,
            spatial_local_lexical_repository,
        ),
    )

    def create_receipt_bytes() -> bytes:
        now = (_clock or _utc_now)()
        if now.tzinfo != UTC:
            raise ReleaseValidationError("tag-receipt clock must return an exact UTC time")
        receipt: dict[str, object] = {
            "schema_id": "branespace.release_tag_receipt.v1",
            "schema_version": 1,
            "release": lock["release"],
            "tag_name": RELEASE_TAG_NAME,
            "closeout_commit": closeout.commit,
            "compatibility_lock_sha256": _digest(lock_bytes),
            "acceptance_audit_sha256": _digest(audit_bytes),
            "bundle_checksums_sha256": _digest(checksums_bytes),
            "bundle_verification": "passed",
            "qualified_host": lock["qualified_host"],
            "verified_at_utc": now.isoformat(timespec="microseconds").replace("+00:00", "Z"),
        }
        return canonical_json_bytes(receipt)

    def validate_receipt(raw: bytes) -> None:
        try:
            validate_release_tag_receipt_bytes(
                raw,
                lock=lock,
                audit_bytes=audit_bytes,
                checksums_bytes=checksums_bytes,
                closeout_pin=closeout.commit,
            )
        except CompatibilityLockError as exc:
            raise ReleaseValidationError(f"release tag receipt is invalid: {exc}") from exc

    publish_durable_record(
        destination,
        create_bytes=create_receipt_bytes,
        validate_bytes=validate_receipt,
    )
    try:
        _verify_qualified(
            root,
            runtime_pin=runtime_pin,
            closeout=closeout,
            ollama_provider_repository=ollama_provider_repository,
            openai_provider_repository=openai_provider_repository,
            public_text_link_filter_repository=public_text_link_filter_repository,
            agentic_engine_repository=agentic_engine_repository,
            memory_repository=memory_repository,
            macos_computer_repository=macos_computer_repository,
            spatial_local_lexical_repository=spatial_local_lexical_repository,
        )
        post_publication = _bundle_receipt_inputs(root)
        if post_publication[2:] != (lock_bytes, audit_bytes, checksums_bytes):
            raise ReleaseValidationError("release bundle changed after receipt publication")
    except ReleaseValidationError as exc:
        raise ReleaseValidationError(
            "tag receipt was published, but final bundle currentness failed; "
            "preserve it and treat it as unqualified"
        ) from exc
    return destination


def verify_tag_receipt(
    bundle_root: Path,
    *,
    runtime_pin: str,
    closeout: BundleRepository,
    ollama_provider_repository: Path,
    openai_provider_repository: Path,
    public_text_link_filter_repository: Path,
    agentic_engine_repository: Path,
    memory_repository: Path,
    macos_computer_repository: Path,
    spatial_local_lexical_repository: Path,
    tag_name: str,
) -> dict[str, object]:
    """Verify an annotated tag target/message and its still-qualified bundle."""

    if tag_name != RELEASE_TAG_NAME:
        raise ReleaseValidationError(f"release tag name must be {RELEASE_TAG_NAME}")
    _verify_qualified(
        bundle_root,
        runtime_pin=runtime_pin,
        closeout=closeout,
        ollama_provider_repository=ollama_provider_repository,
        openai_provider_repository=openai_provider_repository,
        public_text_link_filter_repository=public_text_link_filter_repository,
        agentic_engine_repository=agentic_engine_repository,
        memory_repository=memory_repository,
        macos_computer_repository=macos_computer_repository,
        spatial_local_lexical_repository=spatial_local_lexical_repository,
    )
    root, lock, lock_bytes, audit_bytes, checksums_bytes = _bundle_receipt_inputs(bundle_root)
    initial_tag = _read_annotated_tag_snapshot(closeout, tag_name=tag_name)
    try:
        receipt = validate_release_tag_receipt_bytes(
            initial_tag.message,
            lock=lock,
            audit_bytes=audit_bytes,
            checksums_bytes=checksums_bytes,
            closeout_pin=closeout.commit,
        )
    except CompatibilityLockError as exc:
        raise ReleaseValidationError(f"annotated release tag receipt is invalid: {exc}") from exc
    _verify_qualified(
        root,
        runtime_pin=runtime_pin,
        closeout=closeout,
        ollama_provider_repository=ollama_provider_repository,
        openai_provider_repository=openai_provider_repository,
        public_text_link_filter_repository=public_text_link_filter_repository,
        agentic_engine_repository=agentic_engine_repository,
        memory_repository=memory_repository,
        macos_computer_repository=macos_computer_repository,
        spatial_local_lexical_repository=spatial_local_lexical_repository,
    )
    post_verification = _bundle_receipt_inputs(root)
    if post_verification[2:] != (lock_bytes, audit_bytes, checksums_bytes):
        raise ReleaseValidationError("release bundle changed during tag verification")
    if _read_annotated_tag_snapshot(closeout, tag_name=tag_name) != initial_tag:
        raise ReleaseValidationError("annotated release tag changed during verification")
    return receipt


def _verify_qualified(
    root: Path,
    *,
    runtime_pin: str,
    closeout: BundleRepository,
    ollama_provider_repository: Path,
    openai_provider_repository: Path,
    public_text_link_filter_repository: Path,
    agentic_engine_repository: Path,
    memory_repository: Path,
    macos_computer_repository: Path,
    spatial_local_lexical_repository: Path,
) -> None:
    verify_release_bundle(
        root,
        runtime_pin=runtime_pin,
        closeout=closeout,
        ollama_provider_repository=ollama_provider_repository,
        openai_provider_repository=openai_provider_repository,
        public_text_link_filter_repository=public_text_link_filter_repository,
        agentic_engine_repository=agentic_engine_repository,
        memory_repository=memory_repository,
        macos_computer_repository=macos_computer_repository,
        spatial_local_lexical_repository=spatial_local_lexical_repository,
    )


def _bundle_receipt_inputs(
    bundle_root: Path,
) -> tuple[Path, dict[str, object], bytes, bytes, bytes]:
    root = _canonical_existing_bundle_root(bundle_root)
    lock_path = root / LOCK_FILENAME
    lock_bytes = _read_regular_input(lock_path, label="bundled compatibility lock")
    try:
        lock = load_compatibility_lock(lock_path)
    except CompatibilityLockError as exc:
        raise ReleaseValidationError(f"bundled compatibility lock is invalid: {exc}") from exc
    if lock_bytes != canonical_json_bytes(lock):
        raise ReleaseValidationError("bundled compatibility lock changed while it was read")
    audit_bytes = _read_regular_input(
        root / ACCEPTANCE_AUDIT_BUNDLE_PATH,
        label="bundled acceptance audit",
    )
    checksums_bytes = _read_regular_input(
        root / CHECKSUM_FILENAME,
        label="bundle SHA256SUMS",
    )
    return root, lock, lock_bytes, audit_bytes, checksums_bytes


def _read_annotated_tag_message(closeout: BundleRepository, *, tag_name: str) -> bytes:
    return _read_annotated_tag_snapshot(closeout, tag_name=tag_name).message


def _read_annotated_tag_snapshot(
    closeout: BundleRepository,
    *,
    tag_name: str,
) -> _TagSnapshot:
    root = closeout.root.resolve()
    reference = f"refs/tags/{tag_name}"
    tag_object = _git_text(root, "rev-parse", "--verify", f"{reference}^{{tag}}")
    raw = _git_bytes(root, "cat-file", "tag", tag_object)
    try:
        raw_headers, message = raw.split(b"\n\n", 1)
        records = tuple(line.split(b" ", 1) for line in raw_headers.splitlines())
    except ValueError as exc:
        raise ReleaseValidationError("release tag object is malformed") from exc
    if any(len(record) != 2 for record in records):
        raise ReleaseValidationError("release tag object is malformed")
    keys = tuple(record[0] for record in records)
    if len(keys) != len(set(keys)):
        raise ReleaseValidationError("release tag object repeats a header")
    headers = dict(records)
    if (
        set(headers) != {b"object", b"type", b"tag", b"tagger"}
        or headers[b"object"] != closeout.commit.encode("ascii")
        or headers[b"type"] != b"commit"
        or headers[b"tag"] != tag_name.encode("ascii")
    ):
        raise ReleaseValidationError("release tag object does not name exact K")
    if _git_text(root, "rev-parse", "--verify", f"{reference}^{{tag}}") != tag_object:
        raise ReleaseValidationError("release tag reference changed while it was read")
    return _TagSnapshot(object_id=tag_object, raw=raw, message=message)


def _canonical_absent_receipt_output(
    path: Path,
    *,
    closeout: BundleRepository,
    forbidden_roots: Sequence[Path],
) -> Path:
    expanded = path.expanduser()
    if expanded.name in {"", ".", ".."}:
        raise ReleaseValidationError("release tag receipt output has an unsafe name")
    try:
        parent = expanded.parent.resolve(strict=True)
        runtime_root = REPOSITORY_ROOT.resolve(strict=True)
        roots = (
            runtime_root,
            closeout.root.resolve(strict=True),
            *(root.expanduser().resolve(strict=True) for root in forbidden_roots),
        )
    except OSError as exc:
        raise ReleaseValidationError("release tag receipt output parent is unavailable") from exc
    output = parent / expanded.name
    if any(output == root or root in output.parents for root in roots):
        raise ReleaseValidationError("release tag receipt output must be outside release inputs")
    return output


def _digest(contents: bytes) -> str:
    return f"sha256:{hashlib.sha256(contents).hexdigest()}"


def _utc_now() -> datetime:
    return datetime.now(UTC)
