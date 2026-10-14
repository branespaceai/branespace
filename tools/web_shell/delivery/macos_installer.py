"""Render a macOS bootstrap for exact operator-selected bytes; publish nothing."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shlex
import stat
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.web_shell.delivery.macos_release import (  # noqa: E402
    DeliveryError,
    MacOSRelease,
    release_coordinates,
)


def render_installer(*, release: MacOSRelease, image: Path, image_url: str, team_id: str) -> str:
    """Pin selected coordinates; this does not certify signing or release readiness."""
    url = urlsplit(image_url)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.password is not None
        or url.port is not None
        or url.query
        or url.fragment
        or not re.fullmatch(r"https://[a-z0-9.-]+/[a-zA-Z0-9_./-]+\.dmg", image_url)
        or any(part in {".", "..", ""} for part in url.path[1:].split("/"))
    ):
        raise DeliveryError(
            "Choose an exact HTTPS image URL without credentials, query or path traversal."
        )
    if not re.fullmatch(r"[A-Z0-9]{10}", team_id):
        raise DeliveryError("An explicit ten-character Apple Team ID is required.")
    # A known pathname is not a snapshot. Hash the opened regular file and reject
    # concurrent replacement/mutation rather than publishing a mixed coordinate.
    descriptor = os.open(image, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(descriptor, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or image.is_symlink() or before.st_nlink != 1:
            raise DeliveryError("The image must be one regular, unlinked input file.")
        if not 0 < before.st_size <= 2 * 1024**3:
            raise DeliveryError("The image size is outside the delivery bound.")
        digest = hashlib.file_digest(stream, "sha256").hexdigest()

        def identity(info):
            return (
                info.st_dev,
                info.st_ino,
                info.st_mode,
                info.st_nlink,
                info.st_size,
                info.st_mtime_ns,
                info.st_ctime_ns,
            )

        if identity(os.fstat(stream.fileno())) != identity(before) or identity(
            image.lstat()
        ) != identity(before):
            raise DeliveryError("The image changed during digest capture.")
    pins = {
        "RELEASE_VERSION": release.version,
        "ARCHITECTURE": release.architecture,
        "OS_VERSION": release.os_version,
        "OS_MAXIMUM_EXCLUSIVE": release.os_maximum_exclusive or "",
        "BUNDLE_BUILD": str(release.bundle_build),
        "COMPATIBILITY_SHA256": release.compatibility_sha256.removeprefix("sha256:"),
        "IMAGE_SHA256": digest,
        "IMAGE_SIZE": str(before.st_size),
        "IMAGE_URL": image_url,
        "TEAM_ID": team_id,
    }
    block = "\n".join(f"    readonly {key}={shlex.quote(value)}" for key, value in pins.items())
    template = Path(__file__).with_name("install_macos.sh").read_text()
    return template.replace("    # RELEASE_PINS", block)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--expected-compatibility-sha256", required=True)
    parser.add_argument("--bundle-build", type=int, required=True)
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--image-url", required=True)
    parser.add_argument("--team-id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        release = release_coordinates(
            (args.release / "shell-compatibility.json").read_bytes(),
            (args.release / "compatibility-lock.json").read_bytes(),
            expected_digest=args.expected_compatibility_sha256,
            bundle_build=args.bundle_build,
        )
        script = render_installer(
            release=release,
            image=args.image,
            image_url=args.image_url,
            team_id=args.team_id,
        )
        with args.output.open("x") as stream:
            stream.write(script)
    except (OSError, ValueError) as error:
        print(f"Installer preparation failed: {error}", file=sys.stderr)
        return 1
    print(
        "Installer rendered. Signing, notarization, staging and qualification are separate checks."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
