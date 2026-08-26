"""Owner-controlled Core project legal anchors for public evidence."""

from __future__ import annotations

import re
from dataclasses import dataclass

from tools.release_legal.model import (
    CapturedFile,
    CoreArtifact,
    CoreLegalEvidence,
    QualifiedRelease,
    ReleaseLegalError,
)

_DIGEST = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True, slots=True)
class CoreLegalAnchor:
    """One owner-approved exact Core project-legal identity."""

    license_sha256: str | None
    notice_sha256: str | None
    copyright_sha256: str | None = None
    licensing_sha256: str | None = None
    declared_license: str | None = None
    selected_license: str | None = None


APPROVED_CORE_LEGAL_ANCHOR = CoreLegalAnchor(
    license_sha256="57c8ff33c9c0cfc3ef00e650a1cc910d7ee479a8bc509f6c9209a7c2a11399d6",
    notice_sha256="666ae43416381478c1aff5835178eb6bce932b82c66285886a669add436afc91",
    copyright_sha256="c1e3e4911dd6d7218257bb156f9f54d7b0ad80103217eb83144d002a797cd579",
    licensing_sha256="b44d754120b72103cbc92d7c1e8a8b413ea58f605ff065e981bcdd968c5bfde6",
    declared_license="AGPL-3.0-only",
    selected_license="AGPL-3.0-only",
)


def validate_public_core_legal(
    *,
    qualified: QualifiedRelease,
    source_license: CapturedFile | None,
    source_notice: CapturedFile | None,
    source_copyright: CapturedFile | None,
    source_licensing: CapturedFile | None,
    wheel: CoreArtifact,
    sdist: CoreArtifact,
    strict_public: bool,
) -> CoreLegalEvidence | None:
    """Bind exact artifact legal bytes to owner-approved bytes at the qualified source pin."""

    source_documents = (
        source_license,
        source_notice,
        source_copyright,
        source_licensing,
    )
    if not strict_public:
        if any(document is not None for document in source_documents):
            raise ReleaseLegalError(
                "Core legal anchors are only accepted for strict public evidence"
            )
        return None
    anchor = APPROVED_CORE_LEGAL_ANCHOR
    if anchor is None:
        raise ReleaseLegalError("owner-approved Core legal policy is unavailable")
    anchored_documents = (
        ("LICENSE", "license", _required_digest("LICENSE", anchor.license_sha256)),
        ("NOTICE", "notice", _required_digest("NOTICE", anchor.notice_sha256)),
        (
            "COPYRIGHT",
            "copyright",
            _required_digest("COPYRIGHT", anchor.copyright_sha256),
        ),
        (
            "LICENSING.md",
            "license",
            _required_digest("LICENSING.md", anchor.licensing_sha256),
        ),
    )
    if (
        type(anchor.declared_license) is not str
        or not anchor.declared_license.strip()
        or type(anchor.selected_license) is not str
        or not anchor.selected_license.strip()
    ):
        raise ReleaseLegalError("owner-approved Core license metadata is unavailable")
    anchored_digests = tuple(digest for _, _, digest in anchored_documents)
    if len(set(anchored_digests)) != len(anchored_digests):
        raise ReleaseLegalError("owner-approved Core legal policy aliases project documents")
    if any(document is None for document in source_documents):
        raise ReleaseLegalError(
            "strict public evidence requires exact source LICENSE, NOTICE, COPYRIGHT, "
            "and LICENSING.md"
        )
    captured_documents = tuple(document for document in source_documents if document is not None)
    if any(
        source.sha256 != digest
        for source, (_, _, digest) in zip(captured_documents, anchored_documents, strict=True)
    ):
        raise ReleaseLegalError(
            "source project legal documents differ from owner-approved exact bytes"
        )
    if any(
        artifact.declared_license != anchor.declared_license
        or artifact.selected_license != anchor.selected_license
        for artifact in (wheel, sdist)
    ):
        raise ReleaseLegalError(
            "public Core artifacts do not match owner-approved license metadata"
        )
    expected = tuple(sorted((kind, digest) for _, kind, digest in anchored_documents))
    for artifact in (wheel, sdist):
        observed = tuple(
            sorted((kind, text.sha256) for text in artifact.legal_texts for kind in text.kinds)
        )
        if observed != expected:
            raise ReleaseLegalError(
                "Core artifact legal bytes differ from the approved source project documents"
            )
    return CoreLegalEvidence(
        source_commit=qualified.core_source_commit,
        license_sha256=anchored_documents[0][2],
        notice_sha256=anchored_documents[1][2],
        copyright_sha256=anchored_documents[2][2],
        licensing_sha256=anchored_documents[3][2],
    )


def _required_digest(label: str, digest: str | None) -> str:
    if digest is None:
        raise ReleaseLegalError(f"owner-approved Core {label} exact bytes are unavailable")
    if _DIGEST.fullmatch(digest) is None:
        raise ReleaseLegalError("owner-approved Core legal policy is invalid")
    return digest


__all__ = (
    "APPROVED_CORE_LEGAL_ANCHOR",
    "CoreLegalAnchor",
    "validate_public_core_legal",
)
