"""Reproducible disposable APT/DNF service rehearsal; never release qualification.

Preparation copies only explicit dependency inputs. Execution snapshots tracked
source into a new offline container, with no host bind mounts or credentials.
The container has its own cgroup namespace; native systemd/proc checks require
SYS_ADMIN and SYS_PTRACE. Use trusted project source and a disposable Docker host.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import tarfile
import time
import tomllib
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
PYTHON = "/opt/brane-test-python/bin/python"
SOURCE_PATHS = (
    "branespace",
    "tests",
    "tools",
    "plugins",
    "shell/desktop/icons/branespace.png",
    "shell/package_managers/dnf4",
    "shell/runtime",
    "pyproject.toml",
    "docs/vision/VISION.md",
    "docs/release/0.1.0rc1-web-shell-integration-v2.md",
    "docs/release/schemas/web-shell-artifact-manifest-v1.schema.json",
)
REPORT_FILES = (
    "result.json",
    "native.log",
    "service.log",
    "core.log",
    "service-10002.log",
    "core-10002.log",
    "desktop.log",
    "desktop-display.log",
)


def prepare_context(root: Path, manager: str, destination: Path) -> None:
    """No repository metadata, arbitrary working files, keys or homes enter build context."""
    project = tomllib.loads((root / "pyproject.toml").read_text())
    lock = tomllib.loads(
        (root / "docs/release/locks/0.1.0/pylock.dev-macos-arm64-py314.toml").read_text()
    )
    recipe = (root / "tools/development" / f"linux-package-{manager}.Dockerfile").read_bytes()
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    (destination / "Dockerfile").write_bytes(recipe)
    # Reuse versions, not macOS wheels; this is a native, unqualified test image.
    (destination / "constraints.txt").write_text(
        "".join(f"{p['name']}=={p['version']}\n" for p in lock["packages"])
    )
    requirements = [*project["project"]["optional-dependencies"]["server"], "httpx"]
    (destination / "requirements.txt").write_text("\n".join(requirements) + "\n")


def source_snapshot(root: Path, destination: Path) -> str:
    names = (
        subprocess.check_output(
            ["git", "ls-files", "-z", "--", *SOURCE_PATHS], cwd=root, timeout=15
        )
        .decode()
        .split("\0")
    )
    with tarfile.open(destination, "x") as archive:
        for name in sorted(set(filter(None, names))):
            path = Path(name)
            if path.is_absolute() or any(part.startswith(".") for part in path.parts):
                raise ValueError(f"Unexpected source path: {name}")
            source = root / path
            if (
                any(
                    parent.is_symlink()
                    for parent in (source, *source.parents)
                    if parent != root and parent.is_relative_to(root)
                )
                or not source.is_file()
            ):
                raise ValueError(f"Source must be an ordinary tracked file: {name}")
            info = archive.gettarinfo(str(source), arcname=name)
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            with source.open("rb") as stream:
                archive.addfile(info, stream)
    with destination.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def container_command(image: str, name: str, *, apparmor_unconfined=False) -> list[str]:
    if re.fullmatch(r"sha256:[a-f0-9]{64}", image) is None:
        raise ValueError("Resolve the prepared image to its immutable local ID first")
    return [
        "create",
        "--pull=never",
        "--init=false",
        "--tty",
        "--log-driver=local",
        "--log-opt=max-size=2m",
        "--log-opt=max-file=2",
        "--name",
        name,
        "--network=none",
        "--user=0:0",
        "--cgroupns=private",
        "--cap-add=SYS_ADMIN",
        "--cap-add=SYS_PTRACE",
        *(["--security-opt=apparmor=unconfined"] if apparmor_unconfined else []),
        "--memory=3g",
        "--cpus=2",
        "--pids-limit=512",
        "--tmpfs",
        "/run:rw,nosuid,nodev,noexec",
        "--tmpfs",
        "/run/lock:rw,nosuid,nodev,noexec",
        "--env",
        "container=docker",
        "--env",
        "BRANESPACE_DISPOSABLE_PACKAGE_TEST=1",
        "--env",
        "BRANESPACE_DISPOSABLE_SYSTEMD_PACKAGE_TEST=1",
        "--env",
        "SYSTEMD_LOG_TARGET=console",
        image,
        "/bin/sh",
        "-c",
        "mount -o remount,rw /sys/fs/cgroup && exec /usr/lib/systemd/systemd --log-level=debug",
    ]


def wait_for_system_manager(run, identifier: str) -> None:
    """Observe a responsive container manager before submitting a start request."""
    command = ("exec", identifier, "systemctl", "show", "--property=Version", "--value")
    deadline = time.monotonic() + 15
    while True:
        result = run(*command, timeout=5, check=False)
        if result.returncode == 0 and result.stdout.strip():
            return
        if time.monotonic() >= deadline:
            raise subprocess.CalledProcessError(
                result.returncode or 1, command, output=result.stdout, stderr=result.stderr
            )
        time.sleep(0.1)


def rehearse(
    root: Path,
    manager: str,
    image: str,
    output: Path,
    *,
    two_users=False,
    desktop_update=False,
    apparmor_unconfined=False,
) -> int:
    docker = shutil.which("docker")
    if docker is None:
        raise ValueError("Docker is required")
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    name = "brane-package-rnd-" + uuid4().hex
    report = {"qualified": False, "manager": manager, "container": name, "outcome": "failed"}
    report["container_apparmor_unconfined"] = apparmor_unconfined
    report["desktop_update"] = desktop_update
    identifier = None
    start = time.monotonic()

    def run(*args, timeout=30, check=True):
        return subprocess.run(
            [docker, *args], timeout=timeout, check=check, capture_output=True, text=True
        )

    try:
        image_id = run("image", "inspect", "--format", "{{.Id}}", image).stdout.strip()
        report["image_id"] = image_id
        report["source_sha256"] = source_snapshot(root, output / "source.tar")
        command = container_command(image_id, name, apparmor_unconfined=apparmor_unconfined)
        command[1:1] = ["--cidfile", str(output / "container.id")]
        created = run(*command)
        identifier = created.stdout.strip()
        if re.fullmatch(r"[a-f0-9]{64}", identifier) is None:
            raise RuntimeError("Docker did not return an exact container identity")
        # The captured ID, never a broad name filter, owns every subsequent effect.
        print(f"Starting offline {manager} lifecycle rehearsal", flush=True)
        run("start", identifier)
        run("exec", identifier, "mkdir", "-p", "/core", "/fixture")
        run("cp", str(output / "source.tar"), identifier + ":/fixture/source.tar")
        run(
            "exec", identifier, "tar", "xf", "/fixture/source.tar", "-C", "/core", "--no-same-owner"
        )
        run(
            "exec",
            identifier,
            PYTHON,
            "-I",
            "-B",
            "-c",
            "import sys; assert sys.version_info[:2] == (3, 14), sys.version",
        )
        # Archive checks precede PAM login so they do not consume its session lifetime.
        archive_case = (
            "test_native_deb_includes_exact_hook_and_dependencies"
            if manager == "apt"
            else "test_native_rpm_includes_exact_installed_dnf_hook"
        )
        with (output / "package-archives.log").open("w") as log:
            archives = subprocess.run(
                [
                    docker,
                    "exec",
                    "--user=10001:10001",
                    "--workdir=/core",
                    "--env=BRANESPACE_DISPOSABLE_PACKAGE_TEST=1",
                    identifier,
                    PYTHON,
                    "-B",
                    "-m",
                    "unittest",
                    "-v",
                    "tests.unit.release.web_shell_delivery.linux.test_coordinates",
                    "tests.unit.release.web_shell_delivery.linux.test_package."
                    "LinuxPackagePreparationTests." + archive_case,
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=120,
            )
        run("cp", identifier + ":/var/tmp", str(output / "package-archives"), timeout=45)
        report["package_archive_checks"] = archives.returncode == 0
        if archives.returncode:
            raise RuntimeError(
                "Native package/repository preparation failed; see package-archives.log"
            )
        # Source transfer may finish before PID 1 exposes its control socket.
        # Retry only the read-only readiness probe, never a service mutation.
        wait_for_system_manager(run, identifier)
        # A fast host can reach PAM before the boot login gate is opened.
        # Wait for the native login owners rather than racing /run/nologin.
        run(
            "exec",
            identifier,
            "systemctl",
            "start",
            "systemd-user-sessions.service",
            "systemd-logind.service",
        )
        run(
            "exec",
            identifier,
            "systemd-run",
            "--unit=brane-rnd-session",
            "--property=User=10001",
            "--property=PAMName=login",
            "--property=TasksMax=450",
            "/bin/sleep",
            "480",
        )
        deadline = time.monotonic() + 15
        while run("exec", identifier, "test", "-S", "/run/user/10001/bus", check=False).returncode:
            if time.monotonic() >= deadline:
                raise RuntimeError("Native user manager did not start")
            time.sleep(0.1)
        # Two owners each exercise update, restart and another real PAM login.
        # Hosted x64 observations reach the fifth stage near 285s; keep the
        # whole workflow bounded without shortening those native checks.
        workflow_seconds = 420 if two_users else 300
        with (output / "rehearsal.log").open("w") as log:
            completed = subprocess.run(
                [
                    docker,
                    "exec",
                    identifier,
                    "/usr/bin/timeout",
                    "--kill-after=5s",
                    str(workflow_seconds),
                    PYTHON,
                    "-I",
                    "-B",
                    "/core/tests/system/package_managers/rehearse_package_service.py",
                    manager,
                    *(["--two-users"] if two_users else []),
                    *(["--desktop-update"] if desktop_update else []),
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=workflow_seconds + 15,
            )
        report["exit_code"] = completed.returncode
        run("cp", identifier + ":/fixture/result.json", str(output / "result.json"))
        result = json.loads((output / "result.json").read_text())
        report["checks"] = [item["check"] for item in result["checks"]]
        report["users"] = result["users"]
        if completed.returncode != 0 or result.get("outcome") != "passed":
            raise RuntimeError("Native lifecycle failed; see retained disposable diagnostics")
        if result.get("qualified") is not False:
            raise RuntimeError("Unexpected qualification claim from R&D fixture")
        report["outcome"] = "passed"
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        report["error"] = str(error)
        if isinstance(error, subprocess.CalledProcessError):
            (output / "command-error.log").write_text((error.stdout or "") + (error.stderr or ""))
    finally:
        if identifier is None and (output / "container.id").is_file():
            identifier = (output / "container.id").read_text().strip()
        if identifier and re.fullmatch(r"[a-f0-9]{64}", identifier):
            try:
                for filename in REPORT_FILES:
                    run(
                        "cp",
                        identifier + ":/fixture/" + filename,
                        str(output / filename),
                        check=False,
                    )
                for filename, args in (
                    ("manager.log", ("logs", identifier)),
                    (
                        "container-state.json",
                        ("inspect", "--format", "{{json .State}}", identifier),
                    ),
                    (
                        "container-host.json",
                        ("inspect", "--format", "{{json .HostConfig}}", identifier),
                    ),
                    ("session.log", ("exec", identifier, "journalctl", "--no-pager", "-n", "150")),
                ):
                    observed = run(*args, check=False)
                    (output / filename).write_text(observed.stdout + observed.stderr)
            except (OSError, subprocess.SubprocessError) as error:
                report["diagnostic_error"] = str(error)
            finally:
                try:
                    removed = run("rm", "-f", identifier, check=False)
                    report["container_removed"] = removed.returncode == 0
                except (OSError, subprocess.SubprocessError) as error:
                    report["cleanup_error"] = str(error)
                    report["container_removed"] = False
                if not report["container_removed"]:
                    report["outcome"] = "failed"
        report["elapsed_seconds"] = round(time.monotonic() - start, 3)
        (output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(report, indent=2), flush=True)
    return int(report["outcome"] != "passed")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("prepare", "run"))
    parser.add_argument("manager", choices=("apt", "dnf"))
    parser.add_argument("output", type=Path)
    parser.add_argument("--core-root", type=Path, default=ROOT)
    parser.add_argument("--image")
    parser.add_argument("--two-users", action="store_true")
    parser.add_argument("--desktop-update", action="store_true")
    parser.add_argument(
        "--apparmor-unconfined",
        action="store_true",
        help="Disable AppArmor for this test container only; use only on a disposable host",
    )
    args = parser.parse_args(argv)
    root = args.core_root.resolve(strict=True)
    if args.operation == "prepare":
        if args.image or args.two_users or args.desktop_update or args.apparmor_unconfined:
            parser.error("Build preparation does not execute a rehearsal")
        prepare_context(root, args.manager, args.output)
        return 0
    if not args.image:
        parser.error("Execution requires an explicitly prepared --image")
    return rehearse(
        root,
        args.manager,
        args.image,
        args.output,
        two_users=args.two_users,
        desktop_update=args.desktop_update,
        apparmor_unconfined=args.apparmor_unconfined,
    )


if __name__ == "__main__":
    raise SystemExit(main())
