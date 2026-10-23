"""Prepare a signed staging repository from an exact existing R&D Linux package.

This command runs the explicitly selected trusted application's release verifier,
never package-extracted code. It uses an existing external signing key, creates no
key, uploads nothing and cannot prepare a production repository. Public package
coordinates and release qualification remain separate.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import UTC, datetime
from email.utils import format_datetime
from pathlib import Path

from branespace.app.runtime.desktop.files import directory
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.delivery import linux_package as package
from tools.web_shell.delivery.linux_coordinates import package_identity
from tools.web_shell.delivery.linux_package_inspection import inspect_package
from tools.web_shell.delivery.linux_package_payload import inventory, inventory_digest
from tools.web_shell.native.commands import run_step


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _write(path: Path, contents: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.open("xb") as stream:
        stream.write(contents)
    path.chmod(0o600)


def _key_identity(listing: bytes, fingerprint: str) -> None:
    identities = []
    primary = False
    for line in listing.decode("utf-8").splitlines():
        fields = line.split(":")
        if fields[0] == "pub":
            primary = True
        elif fields[0] == "sub":
            primary = False
        elif fields[0] == "fpr" and primary:
            if len(fields) < 10:
                raise ReleaseValidationError("Signing key identity is malformed")
            identities.append(fields[9])
            primary = False
    if (
        identities != [fingerprint]
        or sum(line.startswith(b"pub:") for line in listing.splitlines()) != 1
    ):
        raise ReleaseValidationError("Signing key does not match the one selected identity")


def _verify_release(app: Path, workspace: Path, expected_digest: str) -> None:
    # The selected app is an explicitly trusted local input, as in macOS
    # packaging. It is not obtained by extracting or executing the package.
    if inventory_digest(inventory(app)) != expected_digest:
        raise ReleaseValidationError("Selected application changed before release verification")
    with tempfile.TemporaryDirectory(prefix="brane-release-") as temporary:
        unused_home = Path(temporary).resolve() / "unused"
        result = run_step(
            [
                str(app / "bin/branespace"),
                "shell",
                "desktop",
                "verify",
                "--resources",
                str(app),
                "--home",
                str(unused_home),
            ],
            workspace=workspace,
            label="release-admission",
            timeout=90,
        )
        if json.loads(result) != {"state": "verified"} or unused_home.exists():
            raise ReleaseValidationError("Selected application did not verify without an instance")
    if inventory_digest(inventory(app)) != expected_digest:
        raise ReleaseValidationError("Selected application changed during release verification")


def _apt_catalog(
    root: Path, artifact: Path, facts: dict, issued: datetime, expires: datetime
) -> Path:
    arch = {"arm64": "arm64", "x86_64": "amd64"}[facts["architecture"]]
    digest = _digest(artifact)
    relative = f"pool/{digest}.deb"
    destination = root / relative
    destination.parent.mkdir(mode=0o700)
    shutil.copyfile(artifact, destination)
    index = (
        package.deb_control(facts, tuple(facts["apt_native_requirements"]))
        + f"Filename: {relative}\nSize: {destination.stat().st_size}\nSHA256: {digest}\n\n"
    ).encode()
    dist = root / "dists/staging"
    release = (
        "Origin: Branespace staging\nLabel: Branespace staging\nSuite: staging\n"
        f"Codename: staging\nArchitectures: {arch}\nComponents: main\nAcquire-By-Hash: yes\n"
        f"Date: {format_datetime(issued, usegmt=True)}\n"
        f"Valid-Until: {format_datetime(expires, usegmt=True)}\nSHA256:\n"
    )
    for name, contents in (("Packages", index), ("Packages.gz", gzip.compress(index, mtime=0))):
        path = dist / f"main/binary-{arch}" / name
        _write(path, contents)
        checksum = hashlib.sha256(contents).hexdigest()
        _write(path.parent / "by-hash/SHA256" / checksum, contents)
        release += f" {checksum} {len(contents)} {path.relative_to(dist).as_posix()}\n"
    _write(dist / "Release", release.encode())
    return dist / "Release"


def _publication_plan(public: Path) -> list[dict]:
    """Packages and immutable indexes precede aliases and signed catalogs.

    The eventual transport must verify each digest and refuse replacement of
    immutable coordinates. This is a local upload order, not an upload receipt.
    """
    records = []
    for path in sorted(public.rglob("*")):
        if path.is_symlink():
            raise ReleaseValidationError("Repository outputs contain an indirect path")
        if path.is_dir():
            continue
        if not path.is_file():
            raise ReleaseValidationError("Repository outputs contain a special file")
        name = path.relative_to(public).as_posix()
        catalog = path.name in {"Release", "InRelease", "repomd.xml", "repomd.xml.asc"}
        alias = path.name in {"Packages", "Packages.gz"}
        role = "catalog" if catalog else "index-alias" if alias else "immutable"
        records.append(
            {
                "path": name,
                "sha256": _digest(path),
                "size": path.stat().st_size,
                "role": role,
            }
        )
    order = {"immutable": 0, "index-alias": 1, "catalog": 2}
    return sorted(records, key=lambda row: (order[row["role"]], row["path"]))


def _verify_rpm(rpm: Path, public_key: Path, workspace: Path) -> None:
    # RPM imports ASCII-armored public keys; gpgv uses the separate binary keyring.
    if not public_key.read_bytes().startswith(b"-----BEGIN PGP PUBLIC KEY BLOCK-----\n"):
        raise ReleaseValidationError("RPM requires an armored public verification key")
    database = workspace / "rpm-keys"
    for arguments, label in (
        (["--initdb"], "rpm-key-database"),
        (["--import", str(public_key)], "rpm-import-key"),
        (["--checksig", str(rpm)], "rpm-verify-signature"),
    ):
        output = run_step(
            ["/usr/bin/rpm", "--dbpath", str(database), *arguments],
            workspace=workspace,
            label=label,
        )
        # A digest-only (unsigned) RPM also exits zero: require signature evidence.
        if label == "rpm-verify-signature" and not output.rstrip().endswith(
            b": digests signatures OK"
        ):
            raise ReleaseValidationError("RPM verification did not confirm a signature")


def prepare_repository(
    *,
    app: Path,
    artifact: Path,
    workspace: Path,
    package_format: str,
    expected_application_sha256: str,
    expected_package_sha256: str,
    signing_home: Path,
    fingerprint: str,
    valid_until: int,
    expected_dnf_plugin_sha256: str | None = None,
    expected_apt_hook_sha256: str | None = None,
    package_name: str = "branespace-rd",
    package_revision: int | None = None,
) -> dict:
    if sys.platform != "linux" or os.getuid() == 0:
        raise ReleaseValidationError("Prepare the repository as an unprivileged Linux user")
    if (
        package_format not in {"deb", "rpm"}
        or re.fullmatch(r"(?:[A-F0-9]{40}|[A-F0-9]{64})", fingerprint) is None
        or type(valid_until) is not int
    ):
        raise ReleaseValidationError("Select a native format, full key fingerprint and expiry")
    issued = datetime.now(UTC).replace(microsecond=0)
    try:
        expires = datetime.fromtimestamp(valid_until, UTC)
    except (ValueError, OverflowError, OSError) as error:
        raise ReleaseValidationError("Repository expiry is invalid") from error
    if expires <= issued:
        raise ReleaseValidationError("Repository expiry must be in the future")
    for path in (workspace, signing_home):
        if (
            not path.is_absolute()
            or re.fullmatch(r"/[A-Za-z0-9_./-]+", str(path)) is None
            or ".." in path.parts
            or path.parent.resolve(strict=True) != path.parent
        ):
            raise ReleaseValidationError("Use canonical paths without native macro characters")
    if (
        workspace.exists()
        or workspace.is_symlink()
        or workspace.is_relative_to(app)
        or workspace.is_relative_to(signing_home)
        or signing_home.is_relative_to(workspace)
        or signing_home.is_relative_to(app)
    ):
        raise ReleaseValidationError("Keep new output, application and signing custody separate")
    directory(workspace.parent)
    directory(signing_home)
    if signing_home.stat().st_uid != os.getuid() or signing_home.stat().st_mode & 0o077:
        raise ReleaseValidationError("The selected key home must be private to this user")
    workspace.mkdir(mode=0o700)
    try:
        facts = inspect_package(
            app=app,
            artifact=artifact,
            workspace=workspace / "inspection",
            package_format=package_format,
            expected_application_sha256=expected_application_sha256,
            expected_package_sha256=expected_package_sha256,
            expected_dnf_plugin_sha256=expected_dnf_plugin_sha256,
            expected_apt_hook_sha256=expected_apt_hook_sha256,
            package_name=package_name,
            package_revision=package_revision,
        )
        identity = package_identity(facts)
        _verify_release(app, workspace, expected_application_sha256)

        # Key access/signing follows both archive and full installed-release admission.
        def gpg(arguments: list[str], label: str) -> bytes:
            return run_step(
                ["/usr/bin/gpg", "--homedir", str(signing_home), "--batch", *arguments],
                workspace=workspace,
                label=label,
            )

        _key_identity(
            gpg(["--with-colons", "--list-keys", fingerprint], "key-identity"), fingerprint
        )
        public_key = gpg(
            ["--export-options", "export-minimal", "--export", fingerprint], "export-key"
        )
        if not public_key:
            raise ReleaseValidationError("Selected public key is unavailable")
        _write(workspace / "verification-key.gpg", public_key)
        verify_home = workspace / "verification-home"
        verify_home.mkdir(mode=0o700)
        public = workspace / "public"
        _write(
            public / "staging/application-key.asc",
            gpg(
                ["--export-options", "export-minimal", "--armor", "--export", fingerprint],
                "export-armor",
            ),
        )
        manager = "apt" if package_format == "deb" else "dnf"
        root = public / "staging" / manager / facts["architecture"]
        root.mkdir(parents=True, mode=0o700)
        captured = workspace / "inspection" / ("application." + package_format)
        if _digest(captured) != expected_package_sha256:
            raise ReleaseValidationError("Inspected package changed before signing")
        if package_format == "deb":
            catalog = _apt_catalog(root, captured, facts, issued, expires)
            signed = catalog.with_name("InRelease")
            sign_args = ["--armor", "--clearsign", "--output", str(signed), str(catalog)]
        else:
            packages = root / "packages"
            packages.mkdir(mode=0o700)
            rpm = packages / "selected.rpm"
            shutil.copyfile(captured, rpm)
            run_step(
                [
                    "/usr/bin/rpmsign",
                    "--define",
                    f"_gpg_name {fingerprint}",
                    "--define",
                    f"_gpg_path {signing_home}",
                    "--define",
                    "_gpg_digest_algo sha256",
                    "--addsign",
                    str(rpm),
                ],
                workspace=workspace,
                label="sign-rpm",
            )
            # Validate with an isolated RPM key database, never a host-wide import.
            _verify_rpm(rpm, public / "staging/application-key.asc", workspace)
            inspect_package(
                app=app,
                artifact=rpm,
                workspace=workspace / "signed-inspection",
                package_format="rpm",
                expected_application_sha256=expected_application_sha256,
                expected_package_sha256=_digest(rpm),
                expected_dnf_plugin_sha256=expected_dnf_plugin_sha256,
                package_name=package_name,
                package_revision=package_revision,
            )
            rpm.rename(packages / (_digest(rpm) + ".rpm"))
            run_step(
                [
                    "/usr/bin/createrepo_c",
                    "--checksum",
                    "sha256",
                    "--unique-md-filenames",
                    str(root),
                ],
                workspace=workspace,
                label="dnf-index",
            )
            catalog = root / "repodata/repomd.xml"
            signed = catalog.with_name("repomd.xml.asc")
            sign_args = ["--armor", "--detach-sign", "--output", str(signed), str(catalog)]
        if package_format == "deb" and expires <= datetime.now(UTC):
            raise ReleaseValidationError("Repository expiry elapsed before signing")
        gpg(["--local-user", fingerprint, "--digest-algo", "SHA256", *sign_args], "sign-catalog")
        run_step(
            [
                "/usr/bin/gpgv",
                "--homedir",
                str(verify_home),
                "--keyring",
                str(workspace / "verification-key.gpg"),
                str(signed),
                *([str(catalog)] if package_format == "rpm" else []),
            ],
            workspace=workspace,
            label="verify-catalog",
        )
        result = {
            "mode": "R&D",
            "channel": "staging",
            "package": identity.name,
            "package_coordinates": identity.record(),
            "package_format": package_format,
            "architecture": facts["architecture"],
            "compatibility_sha256": facts["compatibility_sha256"],
            "input_package_sha256": expected_package_sha256,
            **(
                {"dnf_plugin_sha256": expected_dnf_plugin_sha256}
                if package_format == "rpm"
                else {"apt_hook_sha256": expected_apt_hook_sha256}
            ),
            "application_sha256": expected_application_sha256,
            "fingerprint": fingerprint,
            "archive_payload_verified": True,
            "release_admission_executed": True,
            "release_qualified": False,
            "publication_eligible": False,
            "uploaded": False,
            "objects": _publication_plan(public),
        }
        _write(workspace / "repository.json", (json.dumps(result, indent=2) + "\n").encode())
        return result
    except BaseException as error:
        _write(
            workspace / "failure.json",
            (
                json.dumps(
                    {
                        "error_type": type(error).__name__,
                        "detail": str(error) if isinstance(error, ReleaseValidationError) else None,
                    }
                )
                + "\n"
            ).encode(),
        )
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("app", "artifact", "workspace", "signing-home"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--package-format", choices=("deb", "rpm"), required=True)
    parser.add_argument(
        "--expected-dnf-plugin-sha256", help="Required for RPM: exact built native DNF hook"
    )
    parser.add_argument(
        "--expected-apt-hook-sha256", help="Required for DEB: exact built native APT hook"
    )
    for name in ("expected-application-sha256", "expected-package-sha256", "fingerprint"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument(
        "--valid-until", type=int, required=True, help="UTC Unix timestamp; signed APT expiry."
    )
    parser.add_argument(
        "--package-name", choices=("branespace-rd", "branespace"), default="branespace-rd"
    )
    parser.add_argument("--package-revision", type=int)
    result = prepare_repository(**vars(parser.parse_args()))
    print(json.dumps({key: value for key, value in result.items() if key != "objects"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
