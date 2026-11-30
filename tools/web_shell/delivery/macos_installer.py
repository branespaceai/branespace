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


def _release_pin_block(*, release: MacOSRelease, image: Path, image_url: str, team_id: str) -> str:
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
    return block


def render_installer(*, release: MacOSRelease, image: Path, image_url: str, team_id: str) -> str:
    block = _release_pin_block(release=release, image=image, image_url=image_url, team_id=team_id)
    return _template(
        block,
        action=(
            "        printf 'Opening the native installer. Finish or close its window "
            "before this image is removed.\\n'\n"
            "        /usr/bin/open -n -W \"$app\" || fail 'The native installer could not be opened.'\n"
            "        printf 'Installer closed. Application setup and storage review "
            "remain in the native app.\\n'"
        ),
        mode_help="Verification precedes the interactive native installer. No sudo is needed.",
    )


def _template(block: str, *, action: str, mode_help: str, verification: str = "") -> str:
    template = Path(__file__).with_name("install_macos.sh").read_text()
    for marker, value in {
        "    # RELEASE_PINS": block,
        "        # INSTALL_ACTION": action,
        "    # AFTER_APP_VERIFICATION": verification,
        "                # INSTALLER_MODE_HELP": "                printf "
        + shlex.quote(mode_help + "\\n"),
    }.items():
        if template.count(marker) != 1:
            raise DeliveryError("Installer template has an ambiguous insertion point.")
        template = template.replace(marker, value)
    return template


def package_root_template() -> str:
    """The existing privileged bootstrap body, also sealed into the native app."""
    source = (Path(__file__).parents[1] / "homebrew/delivery/bootstrap.sh").read_text()
    start = "<<'BRANESPACE_PACKAGE_ROOT' || :\n"
    end = "\nBRANESPACE_PACKAGE_ROOT\n"
    if source.count(start) != 1 or source.count(end) != 1:
        raise DeliveryError("Package bootstrap has an ambiguous privileged body.")
    body = source.split(start, 1)[1].split(end, 1)[0] + "\n"
    if body.count("# ROOT_RELEASE_PINS") != 1 or not body.startswith("set -euo pipefail\n"):
        raise DeliveryError("Package bootstrap has an invalid privileged body.")
    return body


def render_package_bootstrap(
    *, release: MacOSRelease, image: Path, image_url: str, team_id: str, helper: Path
) -> str:
    """Pin Homebrew's native vendor bootstrap, without publishing or certifying it.

    The helper is the independently signed BranespaceCLI from the exact sealed
    app. Its bytes are pinned separately so elevation never relies on a mutable
    ordinary-account verification result. Runtime verification still authenticates
    the image and the complete notarized app, then verifies the copied helper
    signature and exact digest before installer dispatch.
    """
    block = _release_pin_block(release=release, image=image, image_url=image_url, team_id=team_id)
    descriptor = os.open(helper, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(descriptor, "rb") as stream:
        before = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or not 0 < before.st_size <= 16 * 1024**2
        ):
            raise DeliveryError("The native helper must be one bounded regular file.")
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        keys = (
            "st_dev",
            "st_ino",
            "st_mode",
            "st_uid",
            "st_nlink",
            "st_size",
            "st_mtime_ns",
            "st_ctime_ns",
        )
        if any(
            getattr(current, key) != getattr(before, key)
            for current in (os.fstat(stream.fileno()), helper.lstat())
            for key in keys
        ):
            raise DeliveryError("The native helper changed during digest capture.")
    block += f"\n    readonly HELPER_SHA256={digest}\n    readonly HELPER_SIZE={before.st_size}"
    action = (Path(__file__).parents[1] / "homebrew/delivery/bootstrap.sh").read_text()
    if action.count("# ROOT_RELEASE_PINS") != 1:
        raise DeliveryError("Package bootstrap has an ambiguous insertion point.")
    action = action.replace("# ROOT_RELEASE_PINS", block)
    if action.count("# ELEVATED_ACTION\n") != 1:
        raise DeliveryError("Package bootstrap has an ambiguous elevation boundary.")
    verification, _, action = action.partition("# ELEVATED_ACTION\n")
    return _template(
        block,
        action=action,
        verification=verification,
        mode_help="Verified package installation requires macOS administrator authorization.",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--expected-compatibility-sha256", required=True)
    parser.add_argument("--bundle-build", type=int, required=True)
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--image-url", required=True)
    parser.add_argument("--team-id", required=True)
    parser.add_argument(
        "--package-helper",
        type=Path,
        help="Render shared-package installation using BranespaceCLI from the exact signed app",
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--package-record", type=Path, help="Signed package.json for the public Homebrew cask"
    )
    parser.add_argument(
        "--notarization-result",
        type=Path,
        help="Post-staple result.json for the public Homebrew cask",
    )
    parser.add_argument(
        "--distribution", type=Path, help="Exact distribution.json from the sealed Homebrew app"
    )
    parser.add_argument(
        "--homebrew-cask",
        action="store_true",
        help="Render the stock Homebrew cask; requires --package-helper",
    )
    args = parser.parse_args()
    try:
        release = release_coordinates(
            (args.release / "shell-compatibility.json").read_bytes(),
            (args.release / "compatibility-lock.json").read_bytes(),
            expected_digest=args.expected_compatibility_sha256,
            bundle_build=args.bundle_build,
        )
        inputs = {
            "release": release,
            "image": args.image,
            "image_url": args.image_url,
            "team_id": args.team_id,
        }
        if args.homebrew_cask and args.package_helper is None:
            raise DeliveryError("Homebrew cask rendering requires the exact signed package helper.")
        if not args.homebrew_cask and any(
            (args.package_record, args.notarization_result, args.distribution)
        ):
            raise DeliveryError("Cask proof inputs require the Homebrew cask operation.")
        if args.homebrew_cask:
            from tools.web_shell.homebrew.delivery.cask import render_cask

            script = render_cask(
                **inputs,
                helper=args.package_helper,
                package=args.package_record,
                notary=args.notarization_result,
                distribution=args.distribution,
            )
        elif args.package_helper is not None:
            script = render_package_bootstrap(**inputs, helper=args.package_helper)
        else:
            script = render_installer(**inputs)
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
