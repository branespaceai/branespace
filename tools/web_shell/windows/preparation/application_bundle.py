"""Assemble a private Windows application from prepared runtime and release inputs.

The bundled Core verifies the exact installed release before and after relocation.
This offline build stage does not sign, install, create an instance or qualify a
release. The caller selects the prepared runtime and authenticated release digest.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from branespace.app.runtime.desktop.application import APP_SCHEMA, RELEASE_FILES
from branespace.app.runtime.desktop.files import json_bytes, write_bytes
from branespace.app.runtime.web_shell.installed_core import (
    sha256,
    strict_canonical_object,
    validate_desktop_runtime_binding,
)
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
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


def validate_release_inputs(release: dict[str, bytes | None], expected_digest: str) -> None:
    if set(release) != set(RELEASE_FILES.values()) or not all(release.values()):
        raise ReleaseValidationError("Assembly requires the complete closed release inventory")
    if sha256(release["shell-compatibility.json"]) != expected_digest:
        raise ReleaseValidationError("Release input differs from the selected compatibility digest")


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
    prepared: dict[str, bytes | None],
    release: dict[str, bytes],
    expected_digest: str,
    workspace: Path,
    output: Path,
    distribution: dict,
    nuget_package: Path | None = None,
    architecture: str = "x86_64",
) -> dict:
    python_runtime.require_native_target(architecture)
    _fresh_paths(workspace, output, ())
    manager_inputs = {}
    if distribution.get("installation_owner") == "chocolatey":
        if architecture != "x86_64" or nuget_package is None:
            raise ReleaseValidationError("Chocolatey assembly requires the fixed NuGet package")
        manager_inputs = verifier.capture(nuget_package)
    elif nuget_package is not None:
        raise ReleaseValidationError("NuGet belongs only to Chocolatey application assembly")
    validate_release_inputs(release, expected_digest)
    validate_prepared_release(prepared, release, architecture=architecture)
    contents = prepared | manager_inputs
    contents.update({"release/" + name: raw for name, raw in release.items()})
    contents["desktop.json"] = json_bytes(
        {"schema": APP_SCHEMA, "compatibility_sha256": expected_digest}
    )
    with tree.build_workspace(workspace):
        application = workspace / "application"
        tree.write_tree(application, contents)
        write_distribution(application, distribution)
        write_bytes(application / "desktop/update.ps1", render_updater(application).encode())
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
            "update_configuration_prepared": True,
        }
        write_bytes(output / "application-assembly.json", json_bytes(report))
        return report
