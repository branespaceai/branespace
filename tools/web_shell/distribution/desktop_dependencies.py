"""Install an explicit, hash-pinned desktop dependency closure without network IO."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import zipfile
from collections.abc import Mapping
from email import policy
from email.parser import BytesParser
from pathlib import Path

from branespace.app.runtime.desktop.tls import CA_BUNDLE, CA_DIRECTORY
from tools.release_dependency_install.workspace import staged_wheelhouse
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.python_environment import (
    validate_locked_pth_policy,
    validate_site_packages_inventory,
)
from tools.release_foundation.python_wheel import LockedWheel, locked_wheel_scripts
from tools.web_shell.native.commands import run_step
from tools.web_shell.native.runtime_files import private_tree

CERTIFI_VERSION = "2026.7.22"
CERTIFI_SHA256 = "62f22742b58a1a33014a2b6b706588a8d7e2a88ae7bd1a6ebe8c992928483775"
# Ship the dependencies for the existing identity and storage choices. Provider
# selection and native driver readiness still belong to their setup contracts.
DESKTOP_CORE_EXTRAS = ("identity", "mysql", "oracle", "postgres", "registry", "server", "sqlserver")

TLS_PROBE = """
import hashlib,json,ssl,sys
from pathlib import Path
from branespace.app.runtime.desktop.tls import configure_bundled_tls,bundled_tls_environment,client_ca_file
configure_bundled_tls()
environment=bundled_tls_environment()
assert environment, 'prepared trust is absent'
paths=ssl.get_default_verify_paths()
assert paths.cafile==environment['SSL_CERT_FILE']
assert paths.capath==environment['SSL_CERT_DIR']
context=ssl.create_default_context(cafile=client_ca_file())
assert context.check_hostname and context.verify_mode==ssl.CERT_REQUIRED
assert context.cert_store_stats()['x509_ca']>0
print(json.dumps({'sha256':hashlib.sha256(Path(paths.cafile).read_bytes()).hexdigest(),
                 'certificates':context.cert_store_stats()['x509_ca']}))
"""

# Run with the target interpreter and the already authenticated pip wheel. Its
# vendored requirement parser evaluates markers/tags for this runtime, not the
# build interpreter. No project build backend, wheel runtime or plugin is imported.
_VALIDATE = r"""
import json,sys
sys.path.insert(0,sys.argv[1])
from pip._vendor.packaging.requirements import Requirement
from pip._vendor.packaging.specifiers import SpecifierSet
from pip._vendor.packaging.tags import sys_tags
from pip._vendor.packaging.utils import canonicalize_name,parse_wheel_filename
from pip._vendor.packaging.markers import default_environment
with open(sys.argv[2]) as stream:
    plan=json.load(stream)
wheels=plan["wheels"]
tags=set(sys_tags())
environment=default_environment()
def requirement(text):
    value=Requirement(text)
    if value.url is not None:
        raise ValueError("direct-URL dependencies are not admitted")
    return value
for name,wheel in wheels.items():
    parsed_name,version,build,wheel_tags=parse_wheel_filename(wheel["filename"])
    if parsed_name!=name or str(version)!=wheel["version"] or not wheel_tags.intersection(tags):
        raise ValueError("wheel does not match the target interpreter")
    if environment["python_full_version"] not in SpecifierSet(wheel["python"]):
        raise ValueError("wheel requires a different Python version")
    for item in wheel["requires"]:
        requirement(item)
pending=[requirement(item) for item in plan["requirements"]]
seen=set()
while pending:
    item=pending.pop()
    if item.marker is not None and not item.marker.evaluate({**environment,"extra":""}):
        continue
    name=canonicalize_name(item.name)
    wheel=wheels.get(name)
    if wheel is None or wheel["version"] not in item.specifier:
        raise ValueError("declared requirement is absent or incompatible: "+item.name)
    extras={canonicalize_name(extra) for extra in item.extras}
    if not extras.issubset({canonicalize_name(extra) for extra in wheel["extras"]}):
        raise ValueError("required extra is not declared: "+item.name)
    key=(name,tuple(sorted(extras)))
    if key in seen:
        continue
    seen.add(key)
    for raw in wheel["requires"]:
        dependency=requirement(raw)
        if dependency.marker is None or any(
            dependency.marker.evaluate({**environment,"extra":extra}) for extra in {"",*extras}
        ):
            dependency.marker=None
            pending.append(dependency)
if {name for name,extras in seen}!=set(wheels):
    raise ValueError("wheelhouse contains packages outside the requested dependency closure")
print(json.dumps({"packages":len(wheels),"requirements":len(plan["requirements"])}))
"""

_INSTALL = (
    "import os,runpy,sys;os.environ['PIP_CONFIG_FILE']=os.devnull;"
    "wheel=sys.argv.pop(1);sys.path.insert(0,wheel);"
    "sys.argv[0]=wheel;runpy.run_module('pip',run_name='__main__',alter_sys=True)"
)


def dependency_plan(
    wheels: Mapping[str, LockedWheel], starter_inventory: dict[str, object]
) -> dict[str, object]:
    if "branespace" not in wheels or "pip" not in wheels:
        raise ReleaseValidationError("runtime requires exact Core and pip wheels")
    records = {}
    for name, wheel in sorted(wheels.items()):
        if locked_wheel_scripts(wheel):
            raise ReleaseValidationError(
                "desktop wheels must not contain standalone script payloads"
            )
        with zipfile.ZipFile(io.BytesIO(wheel.contents)) as archive:
            paths = [path for path in archive.namelist() if path.endswith(".dist-info/METADATA")]
            if len(paths) != 1:
                raise ReleaseValidationError("wheel must have one metadata record")
            metadata = BytesParser(policy=policy.default).parsebytes(archive.read(paths[0]))
        records[name] = {
            "filename": wheel.filename,
            "version": wheel.version,
            "python": str(metadata.get("Requires-Python", "")),
            "requires": [str(item) for item in metadata.get_all("Requires-Dist", [])],
            "extras": [str(item) for item in metadata.get_all("Provides-Extra", [])],
        }
    requirements = {
        f"branespace[{','.join(DESKTOP_CORE_EXTRAS)}]=={wheels['branespace'].version}",
        f"pip=={wheels['pip'].version}",
        f"certifi=={CERTIFI_VERSION}",
    }
    for plugin in starter_inventory["plugins"].values():
        project = plugin["python_project"]
        if project is not None:
            requirements.update(project["requirements"])
    return {"wheels": records, "requirements": sorted(requirements)}


def prepare_tls_bundle(
    runtime: Path, *, wheels: Mapping[str, LockedWheel], windows: bool = False
) -> dict[str, str]:
    """Use exact upstream public roots; never import certificate-provider code."""
    wheel = wheels.get("certifi")
    if (
        wheel is None
        or wheel.version != CERTIFI_VERSION
        or wheel.sha256 != CERTIFI_SHA256
        or hashlib.sha256(wheel.contents).hexdigest() != CERTIFI_SHA256
    ):
        raise ReleaseValidationError("desktop runtime requires the pinned public CA wheel")
    with zipfile.ZipFile(io.BytesIO(wheel.contents)) as archive:
        contents = archive.read("certifi/cacert.pem")
    site = runtime / ("Lib/site-packages" if windows else "lib/python3.14/site-packages")
    installed = site / "certifi/cacert.pem"
    if installed.read_bytes() != contents:
        raise ReleaseValidationError("installed CA bundle differs from its pinned wheel")
    # The unmodified certifi distribution and its license remain in site-packages.
    # This fixed runtime-relative copy is data, accessible before site imports.
    (runtime / CA_BUNDLE).write_bytes(contents)
    (runtime / CA_BUNDLE).chmod(0o600)
    (runtime / CA_DIRECTORY).mkdir(mode=0o700)
    return {
        "source": "certifi",
        "version": wheel.version,
        "sha256": hashlib.sha256(contents).hexdigest(),
        "file": CA_BUNDLE,
        "directory": CA_DIRECTORY,
    }


def remove_console_wrappers(runtime: Path, *, windows: bool = False) -> None:
    """The app runs modules; remove pip's build-path-dependent convenience scripts."""
    scripts = runtime / ("Scripts" if windows else "bin")
    removed = set()
    wrappers = []
    for path in scripts.iterdir():
        if not windows and path.name == "python3.14":
            continue
        if path.is_symlink():
            target = Path(os.readlink(path))
            if target.is_absolute() or not path.resolve(strict=True).is_relative_to(scripts):
                raise ReleaseValidationError("runtime console alias escapes its scripts directory")
        elif not path.is_file() or path.stat().st_nlink != 1:
            raise ReleaseValidationError("pip generated an unsupported console wrapper")
        removed.add(path.absolute())
        wrappers.append(path)
    # Validate aliases while their targets still exist, independent of directory order.
    for path in wrappers:
        path.unlink()
    site = runtime / ("Lib/site-packages" if windows else "lib/python3.14/site-packages")
    for record in sorted(site.glob("*.dist-info/RECORD")):
        rows = list(csv.reader(io.StringIO(record.read_text())))
        retained = []
        for row in rows:
            target = Path(os.path.abspath(site / row[0]))
            if target in removed:
                continue
            if not target.is_relative_to(site):
                raise ReleaseValidationError("wheel installed an unexpected external payload")
            retained.append(row)
        stream = io.StringIO(newline="")
        csv.writer(stream, lineterminator="\n").writerows(retained)
        record.write_text(stream.getvalue())


def install_dependencies(
    runtime: Path,
    *,
    workspace: Path,
    wheels: Mapping[str, LockedWheel],
    starter_inventory: dict[str, object],
) -> None:
    expected = {name: wheel.version for name, wheel in wheels.items()}
    allowed_pth = validate_locked_pth_policy(expected_packages=expected, locked_wheels=wheels)
    if allowed_pth:
        raise ReleaseValidationError("desktop runtime does not admit executable startup files")
    plan = workspace / "dependency-plan.json"
    plan.write_text(json.dumps(dependency_plan(wheels, starter_inventory), sort_keys=True) + "\n")
    plan.chmod(0o600)
    requirements = workspace / "requirements.txt"
    requirements.write_text(
        "".join(
            f"{name}=={wheel.version} --hash=sha256:{wheel.sha256}\n"
            for name, wheel in sorted(wheels.items())
        )
    )
    requirements.chmod(0o600)
    command = [str(runtime / "bin/python3.14"), "-I", "-S", "-B", "-c"]
    with staged_wheelhouse(workspace, wheels=wheels) as stage:
        run_step(
            [*command, _VALIDATE, str(stage.pip_wheel), str(plan)],
            workspace=workspace,
            label="dependency-closure",
        )
        run_step(
            [
                *command,
                _INSTALL,
                str(stage.pip_wheel),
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
                str(stage.root),
                "--requirement",
                str(requirements),
            ],
            workspace=workspace,
            label="dependency-install",
        )
    remove_console_wrappers(runtime)
    private_tree(runtime)
    validate_site_packages_inventory(
        runtime / "lib/python3.14/site-packages", expected_packages=expected, locked_wheels=wheels
    )
