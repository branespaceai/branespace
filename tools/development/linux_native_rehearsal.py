"""Run explicit Linux R&D tests in an existing disposable Docker image.

No image is pulled or built. Only source directories are mounted, read-only;
the container has no network, host credentials, or persistent writable home.
This is native Linux-kernel evidence, not desktop or release qualification.
Example: python tools/development/linux_native_rehearsal.py --image IMAGE_ID
  --plugin-root /tmp/candidate --plugin-import-root plugins/provider.computer.local_linux
  --test-root tests/linux test_resources test_execution
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath
from uuid import uuid4

_IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}\Z")
_TEST_NAME = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*\Z")
_BOOTSTRAP = """
import importlib.util, json, os, pathlib, platform, sys, unittest
os.umask(0o077)
if sys.platform != 'linux' or sys.version_info[:2] != (3, 14) or os.getuid() != 65534:
    raise SystemExit('The rehearsal requires Linux, CPython 3.14 and uid 65534.')
pathlib.Path('/tmp/home').mkdir(exist_ok=True)
pathlib.Path('/tmp/work').mkdir(exist_ok=True)
os.chdir('/tmp/work')
config = json.loads(sys.argv[1])
sys.path[:0] = config['paths']
print(json.dumps({'scope': 'unqualified Linux R&D', 'image_id': config['image_id'],
    'python': sys.version, 'kernel': platform.release(), 'architecture': platform.machine(),
    'uid': os.getuid(), 'dependencies': {name: importlib.util.find_spec(name) is not None
    for name in ('pydantic', 'fastapi', 'starlette', 'httpx', 'cryptography')} }), flush=True)
if config['probe']:
    raise SystemExit(0)
suite = unittest.defaultTestLoader.loadTestsFromNames(config['tests'])
if not suite.countTestCases():
    raise SystemExit('No tests selected.')
result = unittest.TextTestRunner(verbosity=2).run(suite)
if result.skipped:
    print('Skipped tests do not establish native conformance.', file=sys.stderr)
raise SystemExit(0 if result.wasSuccessful() and not result.skipped else 1)
"""


def _relative_directory(root: Path, value: str) -> Path:
    relative = PurePosixPath(value)
    if relative.is_absolute() or ".." in relative.parts or not value:
        raise ValueError("test/import directories must be relative to the selected source root")
    resolved = (root / value).resolve(strict=True)
    if not resolved.is_relative_to(root) or not resolved.is_dir():
        raise ValueError("test/import directory is outside the selected source root")
    return resolved


def _plugin_data_file(root: Path, value: str) -> Path:
    relative = PurePosixPath(value)
    if (
        relative.is_absolute()
        or not value
        or relative.as_posix() != value
        or any(part.startswith(".") for part in relative.parts)
        or not (
            relative.suffix in {".sql", ".mjs"}
            or relative.name in {"package.json", "package-lock.json", "pyproject.toml"}
        )
    ):
        raise ValueError(
            "plugin data must be an explicit SQL/JavaScript source or package manifest"
        )
    source = root / value
    if source.resolve(strict=True) != source or not source.is_file():
        raise ValueError("plugin data source cannot traverse links or leave its selected root")
    return source


def container_command(args, *, docker: str, image_id: str, purelib: str, name: str) -> list[str]:
    if not _IMAGE_ID.fullmatch(image_id):
        raise ValueError("Docker did not return an exact local image ID")
    if purelib != "/usr/local/lib/python3.14/site-packages":
        raise ValueError("the existing image has an unexpected Python source-mount location")
    if not 1 <= args.timeout_seconds <= 300:
        raise ValueError("rehearsal timeout must be between 1 and 300 seconds")
    if args.probe == bool(args.tests) or any(not _TEST_NAME.fullmatch(t) for t in args.tests):
        raise ValueError("choose --probe or one or more explicit unittest names")
    data_files = getattr(args, "plugin_data_file", ())
    if len(data_files) > 32 or len(set(data_files)) != len(data_files):
        raise ValueError("plugin data must name at most 32 unique source files")
    core = args.core_root.resolve(strict=True)
    command = [
        docker,
        "run",
        "--pull=never",
        "--rm",
        "--init",
        "--name",
        name,
        "--network=none",
        "--user=65534:65534",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=128",
        "--memory=1g",
        "--cpus=2",
        "--tmpfs=/tmp:rw,exec,nosuid,nodev,size=268435456,mode=1777",
        "--env=HOME=/tmp/home",
        "--env=TMPDIR=/tmp",
        "--env=PYTHONDONTWRITEBYTECODE=1",
        "--workdir=/tmp",
        "--interactive",
    ]

    def mount(source: Path, target: str) -> None:
        if not source.exists() or source.is_symlink() or "," in str(source):
            raise ValueError("source mount must be a real source path without commas")
        command.extend(["--mount", f"type=bind,source={source},target={target},readonly"])

    for directory in ("branespace", "tests", "plugins"):
        mount(core / directory, f"/core/{directory}")
    # Repository-owned fixtures resolve their root through this exact source
    # helper and inert markers; do not mount the entire checkout or tools tree.
    for source in (
        "tools/repository/repository_paths.py",
        "pyproject.toml",
        "docs/vision/VISION.md",
    ):
        mount(core / source, f"/core/{source}")
    # Isolated Core workers ignore parent sys.path. This is a read-only source
    # rehearsal import, not an installed artifact or qualification claim.
    mount(core / "branespace", purelib + "/branespace")
    paths = ["/core"]
    if args.plugin_root is not None:
        plugin = args.plugin_root.resolve(strict=True)
        for value in data_files:
            source = _plugin_data_file(plugin, value)
            mount(source, "/candidate/" + source.relative_to(plugin).as_posix())
        mount(plugin / "tests", "/candidate/tests")
        if args.plugin_import_root == ".":
            for source in sorted(plugin.iterdir()):
                if source.name == "tests":
                    continue
                if (
                    source.is_file() and (source.suffix == ".py" or source.name == "plugin.json")
                ) or (source.is_dir() and (source / "__init__.py").is_file()):
                    mount(source, f"/candidate/{source.name}")
        else:
            mount(plugin / "plugins", "/candidate/plugins")
        for value in (args.plugin_import_root, args.test_root):
            if value is None:
                raise ValueError("plugin runs require --plugin-import-root and --test-root")
            selected = _relative_directory(plugin, value)
            relative = selected.relative_to(plugin)
            if relative.parts and relative.parts[0] not in {"plugins", "tests"}:
                raise ValueError("only plugin and test sources may be imported")
            paths.insert(0, "/candidate/" + relative.as_posix())
    elif args.plugin_import_root is not None or args.test_root is not None or data_files:
        raise ValueError("plugin/test roots require --plugin-root")
    if args.secret_service:
        command.append("--env=BRANESPACE_TEST_LINUX_SECRET_SERVICE=1")
    command.append(image_id)
    if args.secret_service:
        command.extend(["dbus-run-session", "--"])
    command.extend(
        [
            "python",
            "-I",
            "-B",
            "-c",
            _BOOTSTRAP,
            json.dumps(
                {
                    "paths": paths,
                    "tests": args.tests,
                    "probe": args.probe,
                    "image_id": image_id,
                }
            ),
        ]
    )
    return command


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--image", required=True, help="existing local image tag or ID; never pulled"
    )
    parser.add_argument("--docker", default="docker")
    parser.add_argument("--core-root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--plugin-root", type=Path)
    parser.add_argument("--plugin-import-root")
    parser.add_argument(
        "--plugin-data-file",
        action="append",
        default=[],
        help="explicit relative .sql/.mjs, package manifest or pyproject.toml source; at most 32 files",
    )
    parser.add_argument("--test-root")
    parser.add_argument("--timeout-seconds", type=int, default=120)
    parser.add_argument(
        "--secret-service",
        action="store_true",
        help="start an isolated session bus and opt in to synthetic vault tests",
    )
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("tests", nargs="*")
    args = parser.parse_args(argv)
    docker = shutil.which(args.docker)
    if docker is None:
        parser.error("Docker executable is unavailable")
    if args.image.startswith("-"):
        parser.error("image must be an existing tag or ID")
    name = "branespace-linux-rd-" + uuid4().hex
    try:
        inspected = subprocess.run(
            [docker, "image", "inspect", "--format={{.Id}}", args.image],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        image_id = inspected.stdout.strip()
        if not _IMAGE_ID.fullmatch(image_id):
            raise ValueError("Docker did not return an exact local image ID")
        location = subprocess.run(
            [
                docker,
                "run",
                "--pull=never",
                "--rm",
                "--init",
                "--name",
                name + "-probe",
                "--network=none",
                "--user=65534:65534",
                "--read-only",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                image_id,
                "python",
                "-I",
                "-B",
                "-c",
                "import sysconfig; print(sysconfig.get_path('purelib'))",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        command = container_command(
            args, docker=docker, image_id=image_id, purelib=location.stdout.strip(), name=name
        )
        return subprocess.run(command, check=False, timeout=args.timeout_seconds).returncode
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Linux rehearsal unavailable: {type(error).__name__}", file=sys.stderr)
        return 2
    except subprocess.TimeoutExpired:
        print(
            "Linux rehearsal exceeded its bounded timeout; removing the container.", file=sys.stderr
        )
        return 124
    except KeyboardInterrupt:
        return 130
    finally:
        try:
            subprocess.run(
                [docker, "rm", "--force", name, name + "-probe"],
                capture_output=True,
                timeout=10,
            )
        except OSError, subprocess.TimeoutExpired:
            print(f"Container cleanup unconfirmed: {name}", file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
