"""The release owner's fixed independent-observation scope for first stable 0.1.0."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import TYPE_CHECKING

from tools.compatibility.compatibility_primitives import canonical_json_bytes
from tools.release_foundation.errors import ReleaseValidationError

if TYPE_CHECKING:
    from branespace.app.runtime.web_shell.installed_core import CapturedReleaseFile

SCOPE_PATH = "docs/release/qualification/0.1.0-web-shell-review-scope.json"
INTEGRATION_PATH = "docs/release/0.1.0-web-shell-integration-v2.md"
DEFERRED_OBSERVATIONS = {
    "keyboard_focus": "deferred",
    "voiceover": "deferred",
    "reduce_motion": "deferred",
}
SCOPE_BYTES = canonical_json_bytes(
    {
        "schema_id": "branespace.web_shell_independent_review_scope.v1",
        "product": "branespace",
        "release": "0.1.0",
        "channel": "stable",
        "profile": "first_public_release_ordinary_safari",
        "independent_owner_observations": DEFERRED_OBSERVATIONS,
    }
)
SCOPE_DIGEST = "sha256:" + hashlib.sha256(SCOPE_BYTES).hexdigest()


def matches_release_contract(lock: Mapping[str, object], integration_digest: str) -> bool:
    release = lock.get("release")
    docs = lock.get("operator_documents")
    selected = docs.get("web_shell_integration") if isinstance(docs, dict) else None
    return (
        isinstance(release, dict)
        and (release.get("product"), release.get("channel"), release.get("version"))
        == ("branespace", "stable", "0.1.0")
        and selected == {"bundle_path": INTEGRATION_PATH, "sha256": integration_digest}
    )


def deferred_review(
    lock: Mapping[str, object], captures: Mapping[str, CapturedReleaseFile]
) -> bool:
    """Select only the exact policy authorized by the captured stable integration contract."""

    record = captures.get("accessibility_review")
    if "accessibility_review_signature" in captures:
        if record is not None and record.contents == SCOPE_BYTES:
            raise ReleaseValidationError("a deferred review cannot include a reviewer signature")
        return False
    document = captures.get("integration_contract")
    if (
        record is None
        or record.contents != SCOPE_BYTES
        or record.sha256 != SCOPE_DIGEST
        or document is None
        or not matches_release_contract(lock, document.sha256)
        or document.sha256 != "sha256:" + hashlib.sha256(document.contents).hexdigest()
        or f"has digest `{SCOPE_DIGEST}`.".encode("ascii") not in document.contents
    ):
        raise ReleaseValidationError("first stable accessibility review scope is not authorized")
    return True


def review_input_digests(
    lock: Mapping[str, object], captures: Mapping[str, CapturedReleaseFile]
) -> dict[str, str]:
    if deferred_review(lock, captures):
        return {"independent_accessibility_review_scope_sha256": SCOPE_DIGEST}
    return {
        "accessibility_owner_review_sha256": captures["accessibility_review"].sha256,
        "accessibility_owner_review_signature_sha256": captures[
            "accessibility_review_signature"
        ].sha256,
    }
