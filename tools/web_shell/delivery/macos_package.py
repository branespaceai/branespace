#!/usr/bin/env python3
"""Prepare a signed disposable Mac app and disk image, without submitting or publishing.

The input is an assembled app with a previously signed, inventoried runtime.
Only its copied launchers and outer seal are signed here; dependencies stay exact.
Notarization, Gatekeeper acceptance and release qualification remain separate.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import plistlib
import re
import shutil
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from branespace.app.runtime.desktop.files import (  # noqa: E402
    DesktopServiceError,
    directory,
    json_bytes,
)
from branespace.app.runtime.inspection.application_updates import read_distribution  # noqa: E402
from branespace.app.runtime.web_shell.installed_core import capture_release_file  # noqa: E402
from tools.release_foundation.errors import ReleaseValidationError  # noqa: E402
from tools.web_shell.delivery.macos_release import MacOSRelease, release_coordinates  # noqa: E402
from tools.web_shell.distribution.desktop_app import (  # noqa: E402
    APP_SCHEMA,
    check_prepared_starter_inventory,
    check_runtime_tree,
    verify_app,
)
from tools.web_shell.distribution.desktop_runtime import payload_inventory  # noqa: E402
from tools.web_shell.distribution.macos_payload_modes import distribution_modes  # noqa: E402
from tools.web_shell.distribution.macos_python import (  # noqa: E402
    DeveloperID,
    native_images,
    run_step,
)

APP_ID = "ai.branespace.desktop"
IMAGE_ID = "ai.branespace.desktop.diskimage"


def inspect_app(app: Path, *, expected_digest: str, bundle_build: int) -> MacOSRelease:
    check_runtime_tree(app)
    if {path.name for path in app.iterdir()} != {"Contents"}:
        raise ReleaseValidationError("prepared app has unexpected top-level entries")
    resources = app / "Contents/Resources"
    release = resources / "release"
    coordinates = release_coordinates(
        capture_release_file(release / "shell-compatibility.json", role="compatibility").contents,
        capture_release_file(release / "compatibility-lock.json", role="release lock").contents,
        expected_digest=expected_digest,
        bundle_build=bundle_build,
    )
    info = plistlib.loads(
        capture_release_file(app / "Contents/Info.plist", role="app info").contents
    )
    expected = {
        "CFBundleIdentifier": APP_ID,
        "CFBundleExecutable": "Branespace",
        "CFBundlePackageType": "APPL",
        **coordinates.plist_values(),
    }
    if (
        coordinates.architecture != platform.machine()
        or not isinstance(info, dict)
        or any(info.get(key) != value for key, value in expected.items())
    ):
        raise ReleaseValidationError("app identity or release coordinates differ")
    manifest = json.loads(
        capture_release_file(resources / "desktop.json", role="desktop manifest").contents
    )
    if manifest != {"schema": APP_SCHEMA, "compatibility_sha256": expected_digest}:
        raise ReleaseValidationError("app manifest does not select the expected release")
    check_prepared_starter_inventory(resources / "runtime", resources)
    return coordinates


def verify_prepared_runtime(app: Path, *, signing: DeveloperID, workspace: Path) -> None:
    runtime = app / "Contents/Resources/runtime"
    record = json.loads(
        capture_release_file(runtime / "desktop-runtime.json", role="runtime inventory").contents
    )
    identity = record.get("python_signing")
    if (
        not isinstance(identity, dict)
        or identity.get("certificate_sha1") != signing.certificate_sha1
        or identity.get("team_id") != signing.team_id
    ):
        raise ReleaseValidationError("runtime was not prepared with the selected Developer ID")
    interpreter = runtime / "Resources/Python.app"
    entrypoint = interpreter / "Contents/MacOS/Python"
    images = native_images(app)
    launchers = {app / "Contents/MacOS" / name for name in ("Branespace", "BranespaceCLI")}
    if not launchers.issubset(images) or entrypoint not in images:
        raise ReleaseValidationError("app native entrypoints are incomplete")
    for index, image in enumerate(images):
        if image in launchers:
            continue
        if not image.is_relative_to(runtime):
            raise ReleaseValidationError("native image is outside the prepared runtime")
        if image != entrypoint:
            signing.verify(image, workspace=workspace, label=f"prepared-image-{index}")
    signing.verify(
        interpreter, workspace=workspace, label="prepared-interpreter", python_interpreter=True
    )
    for name in ("Tcl", "Tk"):
        signing.verify(
            runtime / "Frameworks" / f"{name}.framework",
            workspace=workspace,
            label=f"prepared-framework-{name}",
        )


def prepare_package(
    *, app: Path, output: Path, expected_digest: str, bundle_build: int, signing: DeveloperID
) -> Path:
    if sys.platform != "darwin":
        raise ReleaseValidationError("prepare Mac disk images on macOS")
    if not output.is_absolute() or output.exists() or output.is_symlink():
        raise ReleaseValidationError("package output must be a new absolute directory")
    directory(output.parent)
    if (
        output.parent.resolve() != output.parent
        or not app.is_absolute()
        or app.suffix != ".app"
        or app.resolve() != app
        or output.is_relative_to(app)
    ):
        raise ReleaseValidationError("package paths must be canonical and separate")
    coordinates = inspect_app(app, expected_digest=expected_digest, bundle_build=bundle_build)
    source_inventory = payload_inventory(app)
    workspace = Path(tempfile.mkdtemp(prefix=".macos-package-", dir=output.parent))
    try:
        payload = workspace / "payload"
        payload.mkdir(mode=0o700)
        copied = payload / "Branespace.app"
        shutil.copytree(app, copied, symlinks=True)
        if payload_inventory(copied) != source_inventory:
            raise ReleaseValidationError("app changed while capturing packaging inputs")
        inspect_app(copied, expected_digest=expected_digest, bundle_build=bundle_build)
        resources = copied / "Contents/Resources"
        distribution_modes(copied, prepare=True)
        resources_before = payload_inventory(resources)
        verify_prepared_runtime(copied, signing=signing, workspace=workspace)
        # Local update trust comes from the selected signing owner, never from
        # downloaded metadata. The outer Developer ID seal covers this value.
        info_path = copied / "Contents/Info.plist"
        info = plistlib.loads(capture_release_file(info_path, role="app info").contents)
        info["BranespaceDeveloperTeamID"] = signing.team_id
        info_path.write_bytes(plistlib.dumps(info))
        for name in ("Branespace", "BranespaceCLI"):
            signing.sign(
                copied / "Contents/MacOS" / name, workspace=workspace, label=f"launcher-{name}"
            )
        signing.sign(copied, workspace=workspace, label="app-seal")
        # codesign creates its CodeResources file at 0600 even with a public umask.
        # Make only this newly generated seal readable before checking it as shipped.
        check_runtime_tree(copied)
        distribution_modes(copied / "Contents/_CodeSignature", prepare=True)
        signing.verify_signature(
            copied, workspace=workspace, label="sealed-app", identifier=APP_ID, deep=True
        )
        distribution_modes(copied)
        if payload_inventory(resources) != resources_before:
            raise ReleaseValidationError("app sealing changed prepared resources")
        environment = {"HOME": str(workspace), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "C"}
        verify_app(copied, environment=environment, workspace=workspace, shared=True)
        image = workspace / "Branespace.dmg"
        run_step(
            [
                "/usr/bin/hdiutil",
                "create",
                "-srcfolder",
                str(payload),
                "-volname",
                "Branespace",
                "-format",
                "UDZO",
                "-fs",
                "HFS+",
                str(image),
            ],
            workspace=workspace,
            label="create-image",
        )
        run_step(
            [
                "/usr/bin/codesign",
                "--force",
                "--sign",
                signing.certificate_sha1,
                "--timestamp",
                "--identifier",
                IMAGE_ID,
                str(image),
            ],
            workspace=workspace,
            label="sign-image",
            user_keychain=True,
        )
        signing.verify_signature(
            image, workspace=workspace, label="signed-image", identifier=IMAGE_ID
        )
        run_step(
            ["/usr/bin/codesign", "--display", "--verbose=4", str(image)],
            workspace=workspace,
            label="describe-image",
            user_keychain=True,
        )
        if (
            re.search(
                r"^Timestamp=.+$", (workspace / "describe-image.log").read_text(), re.MULTILINE
            )
            is None
        ):
            raise ReleaseValidationError("disk image lacks a secure timestamp")
        run_step(
            ["/usr/bin/hdiutil", "verify", str(image)], workspace=workspace, label="verify-image"
        )
        prepared = workspace / "prepared"
        prepared.mkdir(mode=0o700)
        copied.rename(prepared / "Branespace.app")
        image.rename(prepared / image.name)
        copied = prepared / "Branespace.app"
        image = prepared / "Branespace.dmg"
        signing.verify_signature(
            copied, workspace=workspace, label="relocated-app", identifier=APP_ID, deep=True
        )
        distribution_modes(copied)
        verify_app(copied, environment=environment, workspace=workspace, shared=True)
        if (
            payload_inventory(copied / "Contents/Resources") != resources_before
            or payload_inventory(app) != source_inventory
        ):
            raise ReleaseValidationError("packaging changed source or prepared resources")
        signed_files = payload_inventory(copied)
        distribution = read_distribution(copied / "Contents/Resources")
        report = {
            "schema": "branespace.macos_package_preparation.v1",
            "release_qualified": False,
            "publication_eligible": False,
            "notarization": "not_submitted",
            "release": asdict(coordinates),
            "signing": asdict(signing),
            "app_tree_sha256": hashlib.sha256(json_bytes(signed_files)).hexdigest(),
            **(
                {
                    "distribution_sha256": distribution.configuration_sha256,
                    "installation_owner": distribution.installation_owner,
                    "package_helper": signed_files["Contents/MacOS/BranespaceCLI"],
                }
                if distribution is not None
                else {}
            ),
            "runtime_inventory_sha256": hashlib.sha256(
                (copied / "Contents/Resources/runtime/desktop-runtime.json").read_bytes()
            ).hexdigest(),
            "image_sha256": hashlib.sha256(image.read_bytes()).hexdigest(),
            "image_size": image.stat().st_size,
        }
        (prepared / "package.json").write_bytes(json_bytes(report))
        (prepared / "package.json").chmod(0o600)
        output.mkdir(mode=0o700)
        try:
            prepared.rename(output / "prepared")
        except BaseException:
            output.rmdir()
            raise
        (workspace / "progress.json").write_text('{"phase":"complete","state":"passed"}\n')
    except BaseException as error:
        (workspace / "failure.json").write_bytes(json_bytes({"error_type": type(error).__name__}))
        (workspace / "failure.json").chmod(0o600)
        raise ReleaseValidationError(
            f"Mac packaging failed; private diagnostics: {workspace}"
        ) from error
    return output / "prepared/Branespace.dmg"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--expected-compatibility-sha256", required=True)
    parser.add_argument("--bundle-build", type=int, required=True)
    parser.add_argument("--signing-identity", required=True)
    parser.add_argument("--signing-team-id", required=True)
    args = parser.parse_args()
    try:
        image = prepare_package(
            app=args.app,
            output=args.output,
            expected_digest=args.expected_compatibility_sha256,
            bundle_build=args.bundle_build,
            signing=DeveloperID(args.signing_identity, args.signing_team_id),
        )
    except (OSError, ValueError, DesktopServiceError, ReleaseValidationError) as error:
        print(f"Mac package preparation failed: {error}", file=sys.stderr)
        return 1
    print(f"Signed R&D image prepared: {image}")
    print("Notarization, Gatekeeper acceptance and release qualification remain separate.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
