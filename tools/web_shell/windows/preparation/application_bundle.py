"""Assemble a private Windows application from prepared runtime and release inputs.

The bundled Core verifies the exact installed release before and after relocation.
This offline build stage does not sign, install, create an instance or qualify a
release. The caller selects the prepared runtime and authenticated release digest.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from contextlib import suppress
from pathlib import Path

from branespace.app.runtime.desktop.application import APP_SCHEMA, RELEASE_FILES
from branespace.app.runtime.desktop.files import json_bytes, write_bytes
from branespace.app.runtime.web_shell.installed_core import (
    capture_release_file,
    sha256,
    strict_canonical_object,
    validate_desktop_runtime_binding,
)
from branespace.bootstrap.windows.custody import create_private_directory
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.chocolatey import verifier
from tools.web_shell.windows.delivery.render import render_updater
from tools.web_shell.windows.preparation import (
    commands,
    python_input,
    python_runtime,
    starter,
    tree,
)
from tools.web_shell.windows.preparation.application_runtime import _fresh_paths
from tools.web_shell.windows.preparation.distribution import write_distribution


def validate_prepared_contents(
    contents: dict[str, bytes | None], *, architecture: str = "x86_64"
) -> None:
    """Bind the copied runtime, launchers and desktop to their preparation record."""
    tree.tree_paths(contents)
    fixed_files = {
        "starter-plugins.json",
        "application-preparation.json",  # Inert preparation diagnostics.
        "bin/Branespace.exe",
        "bin/BranespaceService.exe",
        "desktop/desktop_ui.py",
        "desktop/desktop_text.json",
        "desktop/branespace.png",
        "desktop/preparation.json",
    }
    for name, raw in contents.items():
        if (
            (name in fixed_files and raw is not None)
            or name.startswith(("runtime/", "plugins/", "plugin-licenses/"))
            or (raw is None and name in {"runtime", "plugins", "plugin-licenses", "bin", "desktop"})
        ):
            continue
        raise ReleaseValidationError("Prepared Windows application contains an unexpected path")
    try:
        record = json.loads(
            contents["runtime/desktop-runtime.json"],
            object_pairs_hook=json_object_without_duplicate_keys,
        )
        starter_bytes = contents["starter-plugins.json"]
        runtime = {
            name.removeprefix("runtime/"): raw
            for name, raw in contents.items()
            if name.startswith("runtime/") and name != "runtime/desktop-runtime.json"
        }
        launchers = {name: contents["bin/" + name] for name in record["launchers"]}
        desktop = record["desktop"]
        if (
            record["schema"] != "branespace.desktop_runtime_preparation.v1"
            or record["release_qualified"] is not False
            or record["publication_eligible"] is not False
            or record["architecture"] != architecture
            or record["files"] != tree.inventory(runtime)
            or record["starter_inventory_sha256"] != hashlib.sha256(starter_bytes).hexdigest()
            or set(launchers) != {"Branespace.exe", "BranespaceService.exe"}
            or record["launchers"] != tree.inventory(launchers)
            or desktop["desktop_source_sha256"]
            != hashlib.sha256(contents["desktop/desktop_ui.py"]).hexdigest()
            or desktop["desktop_text_sha256"]
            != hashlib.sha256(contents["desktop/desktop_text.json"]).hexdigest()
            or desktop["desktop_icon_sha256"]
            != hashlib.sha256(contents["desktop/branespace.png"]).hexdigest()
            or json.loads(contents["desktop/preparation.json"]) != desktop
            or any(
                name in {"desktop.json", "distribution.json", "application-assembly.json"}
                or name == "desktop/update.ps1"
                or name == "release"
                or name.startswith("release/")
                for name in contents
            )
        ):
            raise ValueError
        machine = python_input.python_target(architecture).machine
        for name in (
            "bin/Branespace.exe",
            "bin/BranespaceService.exe",
            "runtime/python.exe",
            "runtime/pythonw.exe",
        ):
            python_input.require_pe_image(contents[name], machine=machine, executable=True)
        # Verify source bytes as well as the inventory document. Discovery alone
        # checks manifest identities, not every plugin implementation file.
        starter._validate(
            {
                starter.INVENTORY: starter_bytes,
                **{
                    name: raw
                    for name, raw in contents.items()
                    if raw is not None and name.startswith(("plugins/", "plugin-licenses/"))
                },
            }
        )
    except KeyError, TypeError, ValueError:
        raise ReleaseValidationError("Prepared Windows application inputs differ") from None


def capture_release_inputs(release: Path, expected_digest: str) -> dict[str, bytes]:
    if re.fullmatch(r"sha256:[0-9a-f]{64}", expected_digest) is None:
        raise ReleaseValidationError("An explicit compatibility SHA-256 is required")
    inputs = {
        name: capture_release_file(release / name, role="Windows application release")
        for name in RELEASE_FILES.values()
    }
    if inputs["shell-compatibility.json"].sha256 != expected_digest:
        raise ReleaseValidationError("Release input differs from the selected compatibility digest")
    return {name: captured.contents for name, captured in inputs.items()}


def validate_prepared_release(
    contents: dict[str, bytes | None],
    release_inputs: dict[str, bytes],
    *,
    architecture: str = "x86_64",
) -> None:
    """Prove the selected runtime binding before executing its interpreter."""
    validate_prepared_contents(contents, architecture=architecture)
    try:
        record = strict_canonical_object(
            release_inputs["shell-compatibility.json"], label="Windows application release"
        )
        core = strict_canonical_object(
            release_inputs["compatibility-lock.json"], label="Prepared Windows Core inputs"
        )
        if (
            record["schema_id"] != "branespace.web_shell_compatibility.v2"
            or record["core"]["compatibility_lock_sha256"]
            != sha256(release_inputs["compatibility-lock.json"])
            or record["shell"]["artifact"]["archive_sha256"]
            != sha256(release_inputs["shell.tar.gz"])
            or record["integration_contract"]["sha256"]
            != sha256(release_inputs["integration-contract.md"])
            or core["artifacts"]["core_wheel"]["sha256"] != sha256(release_inputs["core.whl"])
        ):
            raise ValueError
        validate_desktop_runtime_binding(
            core,
            preparation_bytes=contents["runtime/desktop-runtime.json"],
            starter_bytes=contents["starter-plugins.json"],
        )
    except (KeyError, TypeError, ValueError, RuntimeError) as error:
        raise ReleaseValidationError(
            "Prepared Windows runtime differs from the selected release inputs"
        ) from error


# Build hosts may be elevated. Verify inert application inputs with the bundled
# Core directly; the desktop command also enforces an ordinary interactive owner.
# Never relax that account restriction or initialize an instance for a build.
_VERIFY_APPLICATION = """\
import json, sys
from pathlib import Path
from branespace.app.runtime.desktop.application import RELEASE_FILES, app_spec
from branespace.app.runtime.web_shell.release_custody import verify_web_shell_release
spec = app_spec(Path(sys.argv[1]), Path(sys.argv[2]))
verify_web_shell_release(
    **{key: getattr(spec, key) for key in RELEASE_FILES},
    expected_compatibility_record_sha256=spec.expected_compatibility_record_sha256,
)
print(json.dumps({"state": "verified"}))
"""


def verify_application(application: Path, workspace: Path, label: str) -> None:
    unused_home = workspace / (label + "-unused-instance")
    if unused_home.exists() or unused_home.is_symlink():
        raise ReleaseValidationError("Application verification requires an unused instance path")
    result = commands.run_step(
        [
            "\\\\?\\" + str(application / "runtime/python.exe"),
            "-I",
            "-B",
            "-c",
            _VERIFY_APPLICATION,
            str(application),
            str(unused_home),
        ],
        workspace=workspace,
        label=label,
        timeout=90,
    )
    if (
        json.loads(result) != {"state": "verified"}
        or unused_home.exists()
        or unused_home.is_symlink()
    ):
        raise ReleaseValidationError("The bundled Core did not verify without creating an instance")


def assemble_application(
    *,
    prepared: Path,
    release: Path,
    expected_digest: str,
    workspace: Path,
    output: Path,
    distribution: dict | None = None,
    nuget_package: Path | None = None,
    architecture: str = "x86_64",
) -> dict:
    python_runtime.require_native_target(architecture)
    _fresh_paths(workspace, output, (prepared, release))
    manager_inputs = {}
    if distribution is not None and distribution.get("installation_owner") == "chocolatey":
        if architecture != "x86_64" or nuget_package is None:
            raise ReleaseValidationError("Chocolatey assembly requires the fixed NuGet package")
        manager_inputs = verifier.capture(nuget_package)
    elif nuget_package is not None:
        raise ReleaseValidationError("NuGet belongs only to Chocolatey application assembly")
    contents = tree.read_tree(prepared)
    release_inputs = capture_release_inputs(release, expected_digest)
    validate_prepared_release(contents, release_inputs, architecture=architecture)
    contents.update(manager_inputs)
    contents.update({"release/" + name: raw for name, raw in release_inputs.items()})
    contents["desktop.json"] = json_bytes(
        {"schema": APP_SCHEMA, "compatibility_sha256": expected_digest}
    )
    tree.tree_paths(contents)
    create_private_directory(workspace)
    try:
        application = workspace / "application"
        tree.write_tree(application, contents)
        if distribution is not None:
            write_distribution(application, distribution)
            updater = render_updater(application).encode()
            write_bytes(application / "desktop/update.ps1", updater)
        before = tree.inventory(tree.read_tree(application))
        verify_application(application, workspace, "assembled-release")
        application.rename(output)  # Existing outputs are never replaced on Windows.
        verify_application(output, workspace, "relocated-release")
        if tree.inventory(tree.read_tree(output)) != before:
            raise ReleaseValidationError("Application changed during release verification")
        report = {
            "qualified": False,
            "publication_eligible": False,
            "release_inputs_attached": True,
            "compatibility_sha256": expected_digest,
            "relocation_verified": True,
            "instance_created": False,
            "update_configuration_prepared": distribution is not None,
        }
        write_bytes(output / "application-assembly.json", json_bytes(report))
        return report
    except BaseException as error:
        with suppress(Exception):
            write_bytes(
                workspace / "failure.json",
                json_bytes(
                    {"qualified": False, "error_type": type(error).__name__, "files_retained": True}
                ),
            )
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--architecture", choices=("x86_64", "arm64"), default="x86_64")
    for name in ("prepared", "release", "workspace", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--expected-compatibility-sha256", required=True)
    parser.add_argument("--distribution", type=Path)
    parser.add_argument("--nuget-package", type=Path)
    args = parser.parse_args()
    try:
        distribution = None
        if args.distribution is not None:
            raw = read_regular_input(args.distribution, label="Windows update configuration")
            if len(raw) > 8192:
                raise ReleaseValidationError("Update configuration exceeds its bound")
            distribution = json.loads(raw)
        report = assemble_application(
            prepared=args.prepared,
            release=args.release,
            expected_digest=args.expected_compatibility_sha256,
            workspace=args.workspace,
            output=args.output,
            distribution=distribution,
            nuget_package=args.nuget_package,
            architecture=args.architecture,
        )
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"Windows application assembly failed: {error}\n")
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
