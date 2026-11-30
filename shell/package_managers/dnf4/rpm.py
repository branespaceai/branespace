"""The five fixed EL10 helper files and exact dependency on the separately signed RPM."""

import platform
from pathlib import Path

from branespace.app.runtime.inspection import linux_update_distribution
from branespace.app.runtime.inspection.application_updates import read_distribution
from branespace.app.runtime.web_shell.runtime_support import version
from shell.package_managers.dnf4 import build
from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.delivery.linux_coordinates import package_identity
from tools.web_shell.native.commands import run_step

CACHES = tuple(
    build.PLUGIN.parent / "__pycache__" / f"branespace_transaction.cpython-312{suffix}.pyc"
    for suffix in ("", ".opt-1", ".opt-2")
)
MEMBERS = (build.PLUGIN, *CACHES, build.LIBRARY)
RPM_ARCH = {"arm64": "aarch64", "x86_64": "x86_64"}
RPM_ISA = {"arm64": "aarch-64", "x86_64": "x86-64"}


def select_distribution(facts: dict) -> None:
    try:
        os_release = platform.freedesktop_os_release()
    except OSError as error:
        raise ReleaseValidationError("The native RPM distribution is unavailable") from error
    if os_release.get("ID") not in {"centos", "rhel"}:
        return
    distribution = f"{os_release.get('ID')}/{os_release.get('VERSION_ID')}"
    if not linux_update_distribution.supports("dnf", distribution, facts.get("architecture")) or (
        distribution == "rhel/10.3" and platform.machine() != "x86_64"
    ):
        raise ReleaseValidationError(
            "The DNF4 RPM build requires centos/10 or native x86_64 rhel/10.3"
        )
    if package_identity(facts).name != "branespace":
        raise ReleaseValidationError("The enterprise DNF4 helper requires the branespace package")
    if version(facts["glibc_minimum"]) > version("2.39") or facts["systemd_minimum"] > 257:
        raise ReleaseValidationError(
            f"The application's glibc or systemd requirement exceeds {distribution}"
        )
    facts["dnf_distribution"] = distribution


def selected(facts: dict) -> bool:
    return linux_update_distribution.supports(
        "dnf", facts.get("dnf_distribution"), facts.get("architecture")
    )


def require_application(app: Path, scope: str) -> None:
    distribution = read_distribution(app)
    if distribution is None or (
        distribution.channel,
        distribution.installation_owner,
        distribution.linux_distribution,
    ) != ("production", "dnf", scope):
        raise ReleaseValidationError(
            f"The DNF4 application requires its production {scope} update feed"
        )


def dependency(facts: dict) -> str:
    identity = package_identity(facts)
    return f"{build.PACKAGE}({RPM_ISA[facts['architecture']]}) = {identity.native_version}-{identity.rpm_release}"


def helper_requirements(native_requires: tuple[str, ...]) -> tuple[str, ...]:
    return (
        "dnf >= 4.20",
        "dnf < 5",
        "python3-dnf >= 4.20",
        "python(abi) = 3.12",
        "python3-rpm",
        *native_requires,
    )


def rpm_path(workspace: Path, facts: dict, name: str) -> Path:
    identity = package_identity(facts)
    arch = RPM_ARCH[facts["architecture"]]
    return (
        workspace
        / "RPMS"
        / arch
        / f"{name}-{identity.native_version}-{identity.rpm_release}.{arch}.rpm"
    )


def write_module_files(destination: Path, *, workspace: Path) -> None:
    """Derive cache bytes independently on each preparation or inspection."""
    source = destination / build.PLUGIN.name
    contents = read_regular_input(
        Path(build.__file__).with_name(build.PLUGIN.name), label="DNF4 hook source"
    )
    with source.open("xb") as stream:
        stream.write(contents)
    source.chmod(0o644)
    run_step(
        [
            "/usr/bin/python3.12",
            "-I",
            "-S",
            "-B",
            str(Path(__file__).with_name("bytecode.py")),
            str(source),
            str(build.PLUGIN),
            str(destination),
        ],
        workspace=workspace,
        label="dnf4-checked-hash-caches",
        timeout=15,
    )
