"""Retain the publisher's MIT text for exact canvas native packages missing it.

The source license at the pinned upstream commit is byte-identical to the
authenticated parent npm package's LICENSE. This is a provenance rule for these
exact packages, not a license inference from a package name or dependency edge.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from tools.web_shell.legal.web_shell_legal_cache import (
    AuthenticatedTarball,
    capture_authenticated_tarball,
)
from tools.web_shell.legal.web_shell_legal_support import LegalInputError, digest, strict_json

PARENT_PATH = "node_modules/@napi-rs/canvas"
VERSION = "1.0.8"
PARENT_INTEGRITY = "sha512-/SaLcvlqGWdm0HSCWMgHu7cjJiQXfP8/mOY+6dUyV9flQz7sPBBZ+ed2zYtoukojPmxOaL7bm+d/G4GeWWoN7g=="
LICENSE_SHA256 = "sha256:8802fecf9da4367bc23bcf20b21cc143785fc6c92b152f3fa7fbe6ce08d344d6"
UPSTREAM_LICENSE = (
    "https://github.com/Brooooooklyn/canvas/blob/95db9ae7783b6acb9320e6c36a22abd943d3351c/LICENSE"
)
_REPOSITORY = {"type": "git", "url": "git+https://github.com/Brooooooklyn/canvas.git"}
NATIVE_INTEGRITIES = {
    "@napi-rs/canvas-android-arm64": (
        "sha512-5+nkh8i3gt6lqS/d2jTZ1xAn6tdgtB4Lf1mW6T0Qm5/rXNwBuV1sAEyLEWan5o9gJPU/GuvHR3rvSeZ+FaGrbw=="
    ),
    "@napi-rs/canvas-darwin-arm64": (
        "sha512-7jQ47gi+fZ7KJmfc/5rNyy1CYw/cu4kZ0KPIYbo9UUgSdW0bKQJpt+WihEor6s4Lyp7+xc3a+3HeyXmAEbbnPg=="
    ),
    "@napi-rs/canvas-darwin-x64": (
        "sha512-rRjDMZs9pIRKGxgijwezplKc1RnJsqUokrA9h88bbTkqQ+7ePj0ZN4ZnZDy8Vu0tXs7KRlI2tQLaK4mx9QlxHg=="
    ),
    "@napi-rs/canvas-linux-arm-gnueabihf": (
        "sha512-jGcCd+8ra6Q61xKqZeiItujTpp9a9eRLcQ0jW6qYNku+WpupqOPFPY0SrsuSnXFviJwkpKYT9p7QrB4lsf3LNQ=="
    ),
    "@napi-rs/canvas-linux-arm64-gnu": (
        "sha512-od6I2Y7kU7i1SwZYG2EKW8rWz6JiedtPpko4WEe1DDsiikrfaotVBCRaUTM5/yeZKaZ92EatoAS+5xG+6uJlYA=="
    ),
    "@napi-rs/canvas-linux-arm64-musl": (
        "sha512-yYkPbJDJiWj6N0gASA3CAvRypZmVpJnxU0DQg3aBhneLDQde9TPLKADsQkobNoJUtTT/lj46aWpzT48PDb3Qcg=="
    ),
    "@napi-rs/canvas-linux-riscv64-gnu": (
        "sha512-PB00MSKAp4VwK/xwe6duKxRKmH8UH4GIl1pqHSbxng0jnU9Dr7FwaDypDiqwNFZ774N+8G7mJLGuLtg9NTcQsg=="
    ),
    "@napi-rs/canvas-linux-x64-gnu": (
        "sha512-TWM2XWJoitLiIPCvgJh7SriC+L/T9qkYCVzC66AidsZy0QP1hkKzBzVwshCdcA3q6fIn3yE0ISbq4lMJSy8jFw=="
    ),
    "@napi-rs/canvas-linux-x64-musl": (
        "sha512-hb20MxKXXb5IB7AAwN8UHz9WRsa2HmdZfjsDCzjElwJoeV1aotVEwFU4FrFQcYQVzsJQLeaCc/2Qdt/0Q72mMg=="
    ),
    "@napi-rs/canvas-win32-arm64-msvc": (
        "sha512-WwPN08IXE4SkL+FhJyPz/iFnycMAUkbphFIT4cmKLlvbSU0Zfn1R7BGJ3Hqky1S89QUYc0Q4IOScXb/42Re9wQ=="
    ),
    "@napi-rs/canvas-win32-x64-msvc": (
        "sha512-XkrVqKb+pxyba7kjy2LJvABFVBTE0DNpEl7MrG4OYUmaWarrXH+t54z/Czj2YxCKtizYTV4mg6phNm3x24qjhQ=="
    ),
}


def canvas_license_supplement(
    name: str,
    version: str,
    native: AuthenticatedTarball,
    *,
    npm_cache: Path,
    entries: Mapping[str, Mapping[str, object]],
    authenticated_paths: set[str],
) -> tuple[bytes, bytes] | None:
    """Return exact MIT text and an independently retained provenance notice."""
    if name not in NATIVE_INTEGRITIES or version != VERSION:
        return None
    if native.integrity != NATIVE_INTEGRITIES[name]:
        raise LegalInputError("canvas native license source differs from its exact package")
    parent_entry = entries.get(PARENT_PATH, {})
    if (
        PARENT_PATH not in authenticated_paths
        or parent_entry.get("integrity") != PARENT_INTEGRITY
        or parent_entry.get("version") != VERSION
    ):
        raise LegalInputError("canvas license parent is not exact authenticated installed material")
    parent = capture_authenticated_tarball(
        npm_cache,
        integrity=PARENT_INTEGRITY,
        role="canvas MIT license parent",
        retain=lambda path: path in {"package.json", "LICENSE"},
    )
    parent_json = strict_json(parent.retained["package.json"], role="canvas parent package")
    native_json = strict_json(native.retained["package.json"], role="canvas native package")
    optional = parent_json.get("optionalDependencies")
    if (
        parent_json.get("name") != "@napi-rs/canvas"
        or native_json.get("name") != name
        or any(
            p.get("version") != VERSION
            or p.get("license") != "MIT"
            or p.get("repository") != _REPOSITORY
            for p in (parent_json, native_json)
        )
        or type(optional) is not dict
        or optional.get(name) != VERSION
    ):
        raise LegalInputError("canvas native/parent license provenance relationship differs")
    license_bytes = parent.retained.get("LICENSE", b"")
    if digest(license_bytes) != LICENSE_SHA256:
        raise LegalInputError("canvas parent MIT license differs from pinned upstream text")
    return license_bytes, _provenance(name, native.tarball_sha256, parent.tarball_sha256)


def validate_canvas_provenance(records: list[dict[str, object]]) -> None:
    """Check the retained provenance against both authenticated inventory entries."""
    by_path = {record["lock_path"]: record for record in records}
    for native in records:
        name = native["name"]
        if name not in NATIVE_INTEGRITIES or native["version"] != VERSION:
            continue
        parent = by_path.get(PARENT_PATH, {})
        if (
            native["integrity"] != NATIVE_INTEGRITIES[name]
            or parent.get("integrity") != PARENT_INTEGRITY
            or parent.get("version") != VERSION
            or native["declared_license"] != "MIT"
            or native["concluded_license"] != "MIT"
            or parent.get("declared_license") != "MIT"
            or parent.get("concluded_license") != "MIT"
        ):
            raise LegalInputError("canvas license provenance package coordinates differ")
        expected_license = f"licenses/{LICENSE_SHA256[7:]}.txt"
        expected_notice = digest(
            _provenance(name, native["tarball_sha256"], parent["tarball_sha256"])
        )
        if (
            native["license_texts"] != [expected_license]
            or expected_license not in parent["license_texts"]
            or native["attribution_texts"] != [f"licenses/{expected_notice[7:]}.txt"]
        ):
            raise LegalInputError("canvas license text or provenance notice differs")


def _provenance(name: str, native_sha256: str, parent_sha256: str) -> bytes:
    return (
        f"MIT license provenance for {name}@{VERSION}\n"
        f"Native package integrity: {NATIVE_INTEGRITIES[name]}\n"
        f"Native package tarball: {native_sha256}\n"
        f"License source: @napi-rs/canvas@{VERSION}, LICENSE\n"
        f"Parent package integrity: {PARENT_INTEGRITY}\n"
        f"Parent package tarball: {parent_sha256}\n"
        f"License text: {LICENSE_SHA256}\n"
        f"Matching upstream source: {UPSTREAM_LICENSE}\n"
        "The native npm package omits this text; it is retained from the exact parent package.\n"
    ).encode()
