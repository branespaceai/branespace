#!/usr/bin/env python3
"""Assemble a disposable unsigned Mac app from a prepared exact release.

This is packaging, not a release qualifier, downloader or updater. The caller
supplies an installed portable runtime and authenticated release inputs. The
normal installed-release verifier must pass before an app is published.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import plistlib
import shutil
import stat
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from branespace.app.runtime.desktop.application import APP_SCHEMA, RELEASE_FILES  # noqa: E402
from branespace.app.runtime.desktop.files import (  # noqa: E402
    DesktopServiceError,
    directory,
    json_bytes,
)
from branespace.app.runtime.inspection.application_updates import read_distribution  # noqa: E402
from branespace.app.runtime.web_shell.installed_core import capture_release_file  # noqa: E402
from tools.release_foundation.errors import ReleaseValidationError  # noqa: E402
from tools.web_shell.delivery.macos_installer import package_root_template  # noqa: E402
from tools.web_shell.delivery.macos_release import MacOSRelease, release_coordinates  # noqa: E402
from tools.web_shell.distribution.desktop_dependencies import TLS_PROBE  # noqa: E402
from tools.web_shell.distribution.desktop_runtime import (  # noqa: E402
    inspect_runtime_inventory,
    installed_inventory,
)
from tools.web_shell.distribution.starter_plugins import (  # noqa: E402
    PluginSource,
    capture_starter_plugins,
)


class AppBuildError(ValueError):
    """An app input or build step did not satisfy the packaging contract."""


def check_prepared_starter_inventory(
    runtime: Path, resources: Path, *, shared: bool = False
) -> None:
    """Keep an R&D prepared runtime paired with its exact starter requirements."""
    marker = runtime / "desktop-runtime.json"
    if not marker.exists() and not marker.is_symlink():
        return  # Explicit caller-prepared runtimes remain supported.
    record = json.loads(capture_release_file(marker, role="prepared runtime inventory").contents)
    inventory = capture_release_file(resources / "starter-plugins.json", role="starter inventory")
    if (
        type(record) is not dict
        or record.get("schema") != "branespace.desktop_runtime_preparation.v1"
        or record.get("release_qualified") is not False
        or record.get("starter_inventory_sha256") != hashlib.sha256(inventory.contents).hexdigest()
    ):
        raise AppBuildError("Prepared runtime and starter-plugin inputs differ.")
    expected = record.get("files")
    if shared and isinstance(expected, dict):
        expected = installed_inventory(expected)
    if expected != inspect_runtime_inventory(runtime):
        raise AppBuildError("Prepared runtime differs from its recorded file inventory.")


def check_runtime_tree(root: Path) -> None:
    directory(root)
    for path in root.rglob("*"):
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            target = Path(os.readlink(path))
            if target.is_absolute() or not path.resolve(strict=True).is_relative_to(root):
                raise AppBuildError("Runtime symlinks must stay inside the portable runtime.")
        elif not stat.S_ISDIR(info.st_mode) and not stat.S_ISREG(info.st_mode):
            raise AppBuildError("Runtime contains a nonregular entry.")
        if info.st_uid != os.getuid() or (not path.is_symlink() and info.st_mode & 0o022):
            raise AppBuildError("Runtime entries must be owned and not writable by other users.")
        if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
            raise AppBuildError("Runtime contains a hard-linked file.")


def _run(command: list[str], *, cwd: Path, environment: dict[str, str], timeout: int) -> bytes:
    result = subprocess.run(
        command,
        cwd=cwd,
        env=environment,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    if result.returncode or len(result.stdout) > 8192:
        phase = (
            "Native launcher compilation"
            if command[0] == "/usr/bin/xcrun"
            else "Exact installed release verification"
        )
        raise AppBuildError(f"{phase} failed (exit {result.returncode}).")
    return result.stdout


def verify_app(
    app: Path, *, environment: dict[str, str], workspace: Path, shared: bool = False
) -> None:
    resources = app / "Contents/Resources"
    check_prepared_starter_inventory(resources / "runtime", resources, shared=shared)
    interpreter = str(resources / "runtime/bin/python3.14")
    architecture = _run(
        [interpreter, "-I", "-B", "-c", "import platform; print(platform.machine())"],
        cwd=workspace,
        environment=environment,
        timeout=15,
    )
    if architecture.strip() != platform.machine().encode("ascii"):
        raise AppBuildError("Bundled Python and native launcher architectures differ.")
    _run(
        [interpreter, "-I", "-B", "-c", TLS_PROBE],
        cwd=workspace,
        environment=environment,
        timeout=15,
    )
    # Build workspaces can exceed the Unix socket path limit. Verification needs
    # a valid, unused instance path independently of the output bundle location.
    with tempfile.TemporaryDirectory(prefix="bs-verify-", dir="/tmp") as temporary:
        unused_home = Path(temporary).resolve() / "instance"
        result = _run(
            [
                str(app / "Contents/MacOS/BranespaceCLI"),
                "shell",
                "desktop",
                "verify",
                "--resources",
                str(resources),
                "--home",
                str(unused_home),
            ],
            cwd=workspace,
            environment=environment,
            timeout=90,
        )
        if json.loads(result) != {"state": "verified"}:
            raise AppBuildError("The bundled runtime did not verify the exact installed release.")
        if unused_home.exists():
            raise AppBuildError("Verification unexpectedly initialized an instance.")


def write_distribution(
    resources: Path, coordinates: MacOSRelease, configuration: dict[str, str] | None
) -> None:
    """Install explicit operational inputs before the application is sealed."""
    if configuration is None:
        return
    if set(configuration) != {"origin", "channel", "track", "installation_owner"}:
        raise AppBuildError(
            "Choose an explicit update origin, channel, track and installation owner."
        )
    value = {
        "schema": "branespace.application_distribution.v1",
        **configuration,
        "platform": "macos",
        "architecture": coordinates.architecture,
        "version": coordinates.version,
        "revision": coordinates.bundle_build,
        "compatibility_sha256": coordinates.compatibility_sha256,
    }
    path = resources / "distribution.json"
    with path.open("xb") as output:
        output.write(json_bytes(value))
    path.chmod(0o600)
    try:
        read_distribution(resources)
    except ValueError, OSError, DesktopServiceError:
        raise AppBuildError("Update distribution differs from the exact app inputs.") from None


def compile_native_objects(
    workspace: Path, environment: dict[str, str], *, timeout: int = 60
) -> dict[Path, Path]:
    """Build independent objects in parallel, preserving link order for both launchers."""
    native = Path(__file__).resolve().parent.parent / "native"
    sources = (
        native / "application_lease.c",
        native / "update_custody.c",
        native / "application_guard.c",
        native.parent / "package_linux/consumer_registry.c",
        native.parent / "package_linux/consumer_command.c",
        native.parent / "package_linux/owner_inspection.c",
        native.parent / "package_linux/owner_update.c",
        native.parent / "package_linux/transaction.c",
        native.parent / "package_retirement/owners.c",
        native.parent / "package_retirement/guard.c",
        native.parent / "package_retirement/recovery_files.c",
        native.parent / "package_retirement/macos.c",
        native.parent / "linux/fingerprint.c",
        native.parent / "package_linux/manager_session.cpp",
        native.parent / "homebrew/native/files.cpp",
        native.parent / "homebrew/native/authentication.cpp",
        native.parent / "homebrew/native/replacement.cpp",
        native.parent / "homebrew/native/handoff_store.cpp",
        native.parent / "homebrew/native/handoff_ticket.cpp",
        native.parent / "homebrew/native/handoff.cpp",
    )

    def compile_one(source: Path) -> tuple[Path, Path]:
        output = workspace / (source.stem + ".o")
        compiler = ["clang++", "-std=c++20"] if source.suffix == ".cpp" else ["clang"]
        flags = ["-Wall", "-Wextra", "-Werror", "-O2"]
        _run(
            ["/usr/bin/xcrun", *compiler, *flags, "-c", str(source), "-o", str(output)],
            cwd=workspace,
            environment=environment,
            timeout=timeout,
        )
        return source, output

    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(pool.map(compile_one, sources, buffersize=4))


def build_app(
    *,
    runtime: Path,
    release: Path,
    expected_digest: str,
    bundle_build: int,
    output: Path,
    plugin_sources: tuple[PluginSource, ...],
    distribution: dict[str, str] | None = None,
) -> None:
    if sys.platform != "darwin" or platform.machine() not in {"arm64", "x86_64"}:
        raise AppBuildError("Build each macOS architecture on its matching native host.")
    if (
        not output.is_absolute()
        or output.suffix != ".app"
        or output.exists()
        or output.is_symlink()
    ):
        raise AppBuildError("Output must be a new absolute .app path.")
    directory(output.parent)
    check_runtime_tree(runtime)
    if output.is_relative_to(runtime) or output.is_relative_to(release):
        raise AppBuildError("Output must be outside its inputs.")
    inputs = {
        name: capture_release_file(release / name, role="desktop release input")
        for name in RELEASE_FILES.values()
    }
    if inputs["shell-compatibility.json"].sha256 != expected_digest:
        raise AppBuildError("Compatibility record differs from the authenticated digest.")
    coordinates = release_coordinates(
        inputs["shell-compatibility.json"].contents,
        inputs["compatibility-lock.json"].contents,
        expected_digest=expected_digest,
        bundle_build=bundle_build,
    )
    if coordinates.architecture != platform.machine():
        raise AppBuildError("Release coordinates and native build architecture differ.")
    with tempfile.TemporaryDirectory(prefix=".desktop-build-", dir=output.parent) as temporary:
        workspace = Path(temporary).resolve()
        app = workspace / output.name
        resources = app / "Contents/Resources"
        executable = app / "Contents/MacOS/Branespace"
        executable.parent.mkdir(parents=True, mode=0o700)
        resources.mkdir(mode=0o700)
        (resources / "release").mkdir(mode=0o700)
        capture_starter_plugins(plugin_sources, resources)
        check_prepared_starter_inventory(runtime, resources)
        shutil.copytree(runtime, resources / "runtime", symlinks=True)
        for name, captured in inputs.items():
            path = resources / "release" / name
            path.write_bytes(captured.contents)
            path.chmod(0o600)
        manifest = resources / "desktop.json"
        manifest.write_bytes(
            json_bytes({"schema": APP_SCHEMA, "compatibility_sha256": expected_digest})
        )
        manifest.chmod(0o600)
        write_distribution(resources, coordinates, distribution)
        # Sealed source for the same authenticated shared-installation owner.
        # No downloaded script supplies the privileged update program.
        package_bootstrap = resources / "package-bootstrap.txt"
        package_bootstrap.write_text(package_root_template())
        package_bootstrap.chmod(0o600)
        # Licenses and notices supplied inside the runtime/release stay intact.
        environment = {
            "HOME": str(workspace),
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            "TMPDIR": str(workspace),
            "CLANG_MODULE_CACHE_PATH": str(workspace / "clang-cache"),
            "SWIFT_MODULECACHE_PATH": str(workspace / "swift-cache"),
        }
        native = Path(__file__).resolve().parent.parent / "native"
        native_objects = compile_native_objects(workspace, environment)
        for source, destination, framework in (
            ("DesktopApp.swift", executable, "AppKit"),
            # Distinct beyond case: default macOS volumes equate Branespace/branespace.
            ("DesktopCLI.swift", executable.with_name("BranespaceCLI"), "Foundation"),
        ):
            _run(
                [
                    "/usr/bin/xcrun",
                    "swiftc",
                    "-swift-version",
                    "5",
                    "-O",
                    "-framework",
                    framework,
                    "-lc++",
                    "-import-objc-header",
                    str(native / "application_lease.h"),
                    *map(str, native_objects.values()),
                    *(
                        ["-parse-as-library", str(native.parent / "delivery/MacOSUpdate.swift")]
                        if source == "DesktopApp.swift"
                        else []
                    ),
                    str(Path(__file__).with_name(source)),
                    "-o",
                    str(destination),
                ],
                cwd=workspace,
                environment=environment,
                timeout=120,
            )
        (resources / "Branespace.icns").write_bytes(
            (ROOT / "shell/desktop/icons/Branespace.icns").read_bytes()
        )
        (app / "Contents/Info.plist").write_bytes(
            plistlib.dumps(
                {
                    "CFBundleIdentifier": "ai.branespace.desktop",
                    "CFBundleName": "Branespace",
                    "CFBundleDisplayName": "Branespace",
                    "CFBundleIconFile": "Branespace.icns",
                    "CFBundleExecutable": "Branespace",
                    "CFBundlePackageType": "APPL",
                    **coordinates.plist_values(),
                    "NSHighResolutionCapable": True,
                    "NSPrincipalClass": "NSApplication",
                }
            )
        )
        verify_app(app, environment=environment, workspace=workspace)
        # Relocation must not retain a virtualenv or build-directory dependency.
        relocated = workspace / "relocated"
        relocated.mkdir(mode=0o700)
        moved = relocated / app.name
        app.rename(moved)
        verify_app(moved, environment=environment, workspace=workspace)
        output.mkdir(mode=0o700)  # Exclusive reservation; never replace an app.
        try:
            (moved / "Contents").rename(output / "Contents")
        except BaseException:
            output.rmdir()
            raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--expected-compatibility-sha256", required=True)
    parser.add_argument("--bundle-build", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--plugin-source",
        nargs=3,
        action="append",
        required=True,
        metavar=("REPOSITORY", "COMMIT", "CATALOG"),
        help="Exact clean Git repository and repository-relative catalog (repeatable).",
    )
    parser.add_argument("--update-origin")
    parser.add_argument("--update-channel", choices=("staging", "production"))
    parser.add_argument("--update-track", choices=("stable", "preview"))
    parser.add_argument("--installation-owner", choices=("direct", "homebrew"))
    args = parser.parse_args()
    options = {
        "origin": args.update_origin,
        "channel": args.update_channel,
        "track": args.update_track,
        "installation_owner": args.installation_owner,
    }
    if any(value is not None for value in options.values()) and not all(options.values()):
        parser.error(
            "Update configuration requires origin, channel, track and installation owner together."
        )
    try:
        build_app(
            runtime=args.runtime,
            release=args.release,
            expected_digest=args.expected_compatibility_sha256,
            bundle_build=args.bundle_build,
            output=args.output,
            distribution=options if any(options.values()) else None,
            plugin_sources=tuple(
                PluginSource(Path(root), commit, catalog)
                for root, commit, catalog in args.plugin_source
            ),
        )
    except AppBuildError as error:
        print(f"App assembly failed: {error} No app was published.", file=sys.stderr)
        return 1
    except (
        DesktopServiceError,
        ReleaseValidationError,
        OSError,
        ValueError,
        subprocess.SubprocessError,
    ):
        print("App assembly failed; no verified app was published.", file=sys.stderr)
        return 1
    print(
        "App assembled and relocated successfully. Signing and release qualification remain separate."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
