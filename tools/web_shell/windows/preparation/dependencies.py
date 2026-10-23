"""Install a hash-locked desktop dependency closure using native Windows build IO.

Pip runs offline from its exact wheel with no site/configuration startup. Its
output is captured as data, verified against all selected wheel payloads and
RECORD ownership, then materialized with protected NTFS custody before imports.
"""

from __future__ import annotations

import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path

from branespace.app.runtime.desktop.tls import CA_BUNDLE, CA_DIRECTORY
from branespace.bootstrap.windows.custody import create_private_directory, private_directory
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.python_wheel import (
    QUALIFIED_PIP_VERSION,
    QUALIFIED_PIP_WHEEL_FILENAME,
    QUALIFIED_PIP_WHEEL_SHA256,
)
from tools.web_shell.distribution import desktop_dependencies as shared
from tools.web_shell.windows.preparation import commands, tree
from tools.web_shell.windows.preparation.wheels import verify_installation, wheel_payloads


def install_dependencies(
    runtime: Path, *, workspace: Path, wheels, starter_inventory: dict
) -> dict:
    if sys.platform != "win32":
        raise ReleaseValidationError("Windows dependencies require a native Windows builder")
    # Inspect pure wheel metadata before changing the Python base or running pip.
    wheel_payloads(wheels)
    pip = wheels.get("pip")
    if pip is None or (pip.filename, pip.version, pip.sha256) != (
        QUALIFIED_PIP_WHEEL_FILENAME,
        QUALIFIED_PIP_VERSION,
        QUALIFIED_PIP_WHEEL_SHA256,
    ):
        raise ReleaseValidationError(
            "Windows dependency installation requires the pinned pip wheel"
        )
    plan = shared.dependency_plan(wheels, starter_inventory)
    wheel_files = {"wheelhouse/" + wheel.filename: wheel.contents for wheel in wheels.values()}
    wheel_files["dependency-plan.json"] = (json.dumps(plan, sort_keys=True) + "\n").encode()
    wheel_files["requirements.txt"] = "".join(
        f"{name}=={wheel.version} --hash=sha256:{wheel.sha256}\n"
        for name, wheel in sorted(wheels.items())
    ).encode()
    tree.write_tree(workspace, wheel_files)
    stage = workspace / "wheelhouse"
    command = ["\\\\?\\" + str(runtime / "python.exe"), "-I", "-S", "-B", "-c"]
    commands.run_step(
        [
            *command,
            shared._VALIDATE,
            str(stage / pip.filename),
            str(workspace / "dependency-plan.json"),
        ],
        workspace=workspace,
        label="dependency-closure",
    )
    target = workspace / "pip-output"
    tree.write_tree(target, {})
    # Python file APIs need verbatim paths even for pip's internal temporary
    # install tree on hosts where LongPathsEnabled is off. This changes only
    # this installer process; no host setting or inherited environment is used.
    install = r'import os,tempfile;tempfile.tempdir="\\\\?\\"+os.environ["TEMP"];' + shared._INSTALL
    # --target avoids changing the interpreter or its upstream pip. Verification
    # happens before this target can be placed on an import path.
    commands.run_step(
        [
            *command,
            install,
            str(stage / pip.filename),
            "--isolated",
            "--disable-pip-version-check",
            "install",
            "--no-index",
            "--no-cache-dir",
            "--no-compile",
            "--no-deps",
            "--only-binary=:all:",
            "--require-hashes",
            "--find-links",
            str(stage),
            "--requirement",
            str(workspace / "requirements.txt"),
            "--target",
            "\\\\?\\" + str(target),
        ],
        workspace=workspace,
        label="dependency-install",
    )
    installed = verify_installation(tree.read_tree(target, private_children=False), wheels)
    site = runtime / "Lib/site-packages"
    # Preserve the exact upstream pip as diagnostic input, outside the runtime.
    tree.read_tree(site)
    site.rename(workspace / "upstream-site-packages")
    tree.write_tree(site, installed)
    if tree.read_tree(site) != {**installed, **{p: None for p in tree.tree_paths(installed)}}:
        raise ReleaseValidationError("Protected Windows dependencies differ after publication")
    if tree.read_tree(stage) != {wheel.filename: wheel.contents for wheel in wheels.values()}:
        raise ReleaseValidationError("Windows dependency input changed during installation")
    return {name: {"version": w.version, "sha256": w.sha256} for name, w in sorted(wheels.items())}


def prepare_tls(runtime: Path, *, wheels) -> dict:
    wheel = wheels.get("certifi")
    if (
        wheel is None
        or wheel.version != shared.CERTIFI_VERSION
        or wheel.sha256 != shared.CERTIFI_SHA256
        or hashlib.sha256(wheel.contents).hexdigest() != shared.CERTIFI_SHA256
    ):
        raise ReleaseValidationError("Windows runtime requires the pinned public CA wheel")
    with zipfile.ZipFile(io.BytesIO(wheel.contents)) as archive:
        raw = archive.read("certifi/cacert.pem")
    with private_directory(runtime / "Lib/site-packages/certifi") as directory:
        if directory.read("cacert.pem", 4 * 1024 * 1024) != raw:
            raise ReleaseValidationError(
                "Windows installed CA bundle differs from its pinned wheel"
            )
    with private_directory(runtime) as directory:
        tree.write_file(directory.api, directory.handle, CA_BUNDLE, raw)
    create_private_directory(runtime / CA_DIRECTORY)
    return {
        "source": "certifi",
        "version": wheel.version,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "file": CA_BUNDLE,
        "directory": CA_DIRECTORY,
    }
