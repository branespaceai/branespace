"""Prepare a signed APT or DNF repository from a verified Linux application.

This command runs the explicitly selected trusted application's release verifier,
never package-extracted code. It uses an existing external signing key, creates no
key and uploads nothing. Production signing also requires independently selected
channel pins and the matching distribution inside the verified application.

The operator supplies a JSON object with one entry for each channel, staging and
production. Each entry contains its HTTPS origin and full OpenPGP fingerprint.
Supply the SHA-256 of the approved bytes separately with --expected-channel-pins-sha256.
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
from branespace.app.runtime.inspection import linux_update_distribution
from branespace.app.runtime.inspection.application_updates import _origin, read_distribution
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from shell.package_managers.dnf4 import history as dnf_history
from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.delivery import linux_package as package
from tools.web_shell.delivery.linux_coordinates import package_identity
from tools.web_shell.delivery.linux_package_inspection import inspect_package
from tools.web_shell.delivery.linux_package_payload import inventory, inventory_digest
from tools.web_shell.native.commands import run_step
from tools.web_shell.package_apt.predecessor import AptPredecessor, load_predecessor


def channel_origin(
    channel: str, fingerprint: str, pins: Path | None, expected_sha256: str | None
) -> str | None:
    """Return the approved origin for this signer before opening its key home."""
    if channel not in {"staging", "production"}:
        raise ReleaseValidationError("Unknown Linux repository channel")
    if channel == "staging" and pins is None and expected_sha256 is None:
        return None
    if pins is None or re.fullmatch(r"[0-9a-f]{64}", expected_sha256 or "") is None:
        raise ReleaseValidationError("Select channel pins and their independently obtained SHA-256")
    data = read_regular_input(pins, label="Linux channel signing pins")
    if len(data) > 4096 or hashlib.sha256(data).hexdigest() != expected_sha256:
        raise ReleaseValidationError("Linux channel signing pins differ from the selected digest")
    try:
        channels = json.loads(data, object_pairs_hook=json_object_without_duplicate_keys)
        if type(channels) is not dict or set(channels) != {"staging", "production"}:
            raise ValueError
        for entry in channels.values():
            if type(entry) is not dict or set(entry) != {"fingerprint", "origin"}:
                raise ValueError
            if re.fullmatch(r"(?:[A-F0-9]{40}|[A-F0-9]{64})", entry["fingerprint"]) is None:
                raise ValueError
            _origin(entry["origin"])
        if channels["staging"]["fingerprint"] == channels["production"]["fingerprint"]:
            raise ValueError
        selected = channels[channel]
        if selected["fingerprint"] != fingerprint:
            raise ValueError
        return selected["origin"]
    except TypeError, ValueError, RecursionError:
        raise ReleaseValidationError(
            "Channel origin or independent signing identities differ"
        ) from None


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
    root: Path,
    artifact: Path,
    facts: dict,
    issued: datetime,
    expires: datetime,
    *,
    channel: str = "staging",
    predecessor: AptPredecessor | None = None,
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
    dist = root / "dists" / channel
    if predecessor is not None:
        for old in predecessor.artifacts:
            old_package = destination.parent / f"{old.sha256}.deb"
            shutil.copyfile(old.package, old_package)
            if _digest(old_package) != old.sha256:
                raise ReleaseValidationError(
                    "Previous Debian package changed during catalog preparation"
                )
        for digest, contents in predecessor.by_hash.items():
            _write(dist / f"main/binary-{arch}/by-hash/SHA256" / digest, contents)
        index += predecessor.packages
        if len(index) > 64 * 1024:
            raise ReleaseValidationError("The signed APT index exceeds the public catalog limit")
    release = (
        f"Origin: Branespace {channel}\nLabel: Branespace {channel}\nSuite: {channel}\n"
        f"Codename: {channel}\nArchitectures: {arch}\nComponents: main\nAcquire-By-Hash: yes\n"
        f"Date: {format_datetime(issued, usegmt=True)}\n"
        f"Valid-Until: {format_datetime(expires, usegmt=True)}\n"
    )
    if channel == "production":
        release += f"X-Branespace-APT-Distribution: {facts['apt_distribution']}\n"
    release += "SHA256:\n"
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


def _sign_rpm(
    captured: Path,
    expected_digest: str,
    *,
    packages: Path,
    workspace: Path,
    signing_home: Path,
    fingerprint: str,
    public_key: Path,
) -> Path:
    """Sign a private copy, verify its signature and name it by its final bytes."""
    workspace.mkdir(mode=0o700)
    rpm = workspace / "selected.rpm"
    shutil.copyfile(captured, rpm)
    if _digest(rpm) != expected_digest:
        raise ReleaseValidationError("Inspected RPM changed before signing")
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
    _verify_rpm(rpm, public_key, workspace)
    destination = packages / (_digest(rpm) + ".rpm")
    if destination.exists():
        raise ReleaseValidationError("Package roles must have distinct authenticated bytes")
    return rpm.rename(destination)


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
    dnf4_helper_artifact: Path | None = None,
    expected_dnf4_helper_sha256: str | None = None,
    expected_dnf4_library_sha256: str | None = None,
    package_name: str = "branespace-rd",
    package_revision: int | None = None,
    channel: str = "staging",
    channel_pins: Path | None = None,
    expected_channel_pins_sha256: str | None = None,
    apt_predecessor_repository: Path | None = None,
    expected_apt_predecessor_sha256: str | None = None,
    dnf_predecessor_repository: Path | None = None,
    expected_dnf_predecessor_sha256: str | None = None,
) -> dict:
    if sys.platform != "linux" or os.getuid() == 0:
        raise ReleaseValidationError("Prepare the repository as an unprivileged Linux user")
    if (
        package_format not in {"deb", "rpm"}
        or re.fullmatch(r"(?:[A-F0-9]{40}|[A-F0-9]{64})", fingerprint) is None
        or type(valid_until) is not int
    ):
        raise ReleaseValidationError("Select a native format, full key fingerprint and expiry")
    approved_origin = channel_origin(
        channel, fingerprint, channel_pins, expected_channel_pins_sha256
    )
    if (apt_predecessor_repository is not None or expected_apt_predecessor_sha256 is not None) and (
        package_format != "deb"
        or channel != "production"
        or package_name != "branespace"
        or apt_predecessor_repository is None
        or re.fullmatch(r"[0-9a-f]{64}", expected_apt_predecessor_sha256 or "") is None
    ):
        raise ReleaseValidationError(
            "Select the original production APT report and its digest together"
        )
    if (dnf_predecessor_repository is not None or expected_dnf_predecessor_sha256 is not None) and (
        package_format != "rpm"
        or channel != "production"
        or dnf4_helper_artifact is None
        or dnf_predecessor_repository is None
        or re.fullmatch(r"[a-f0-9]{64}", expected_dnf_predecessor_sha256 or "") is None
    ):
        raise ReleaseValidationError(
            "Select the original enterprise DNF report and its digest together"
        )
    if channel == "production" and package_name != "branespace":
        raise ReleaseValidationError(
            "Production requires the versioned branespace application package"
        )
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
        paired = any(
            value is not None
            for value in (
                dnf4_helper_artifact,
                expected_dnf4_helper_sha256,
                expected_dnf4_library_sha256,
            )
        )
        helper_inputs = {}
        if paired:
            if (
                package_format != "rpm"
                or channel != "production"
                or dnf4_helper_artifact is None
                or expected_dnf_plugin_sha256 is not None
                or not all(
                    type(digest) is str and re.fullmatch(r"[0-9a-f]{64}", digest)
                    for digest in (expected_dnf4_helper_sha256, expected_dnf4_library_sha256)
                )
            ):
                raise ReleaseValidationError(
                    "Select the enterprise helper RPM and both exact digests"
                )
            helper_inputs = dict(
                dnf4_helper_artifact=dnf4_helper_artifact,
                expected_dnf4_helper_sha256=expected_dnf4_helper_sha256,
                expected_dnf4_library_sha256=expected_dnf4_library_sha256,
            )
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
            **helper_inputs,
        )
        identity = package_identity(facts)
        manager = "apt" if package_format == "deb" else "dnf"
        apt_distribution = None
        if channel == "production" and manager == "apt":
            from tools.web_shell.package_apt.build import APT_DISTRIBUTIONS

            apt_distribution = facts.get("apt_distribution")
            if type(apt_distribution) is not str or apt_distribution not in APT_DISTRIBUTIONS:
                raise ReleaseValidationError("Inspected DEB must name a supported APT distribution")
        dnf_distribution = facts.get("dnf_distribution")
        if paired != (dnf_distribution is not None) or (
            paired
            and (
                type(dnf_distribution) is not str
                or not linux_update_distribution.supports(
                    "dnf", dnf_distribution, facts["architecture"]
                )
                or facts.get("dnf4_helper_package_sha256") != expected_dnf4_helper_sha256
                or facts.get("dnf4_library_sha256") != expected_dnf4_library_sha256
            )
        ):
            raise ReleaseValidationError("The selected enterprise distribution and helper differ")
        native_distribution = apt_distribution or dnf_distribution
        if approved_origin is not None:
            selected = read_distribution(app)
            if (
                selected is None
                or selected.channel != channel
                or selected.origin != approved_origin
                or selected.installation_owner != manager
                or selected.platform != "linux"
                or selected.architecture != facts["architecture"]
                or selected.version != identity.release_version
                or selected.revision != identity.revision
                or selected.compatibility_sha256 != "sha256:" + facts["compatibility_sha256"]
                or selected.linux_distribution != native_distribution
            ):
                raise ReleaseValidationError(
                    "Application distribution differs from the selected feed"
                )
        _verify_release(app, workspace, expected_application_sha256)
        predecessor = None
        if apt_predecessor_repository is not None:
            predecessor = load_predecessor(
                apt_predecessor_repository,
                expected_apt_predecessor_sha256,
                facts=facts,
                channel=channel,
                fingerprint=fingerprint,
                work=workspace / "apt-predecessor",
            )

        previous_rpms = None
        if dnf_predecessor_repository is not None:
            previous_rpms = dnf_history.load_predecessor(
                dnf_predecessor_repository,
                expected_dnf_predecessor_sha256,
                facts=facts,
                fingerprint=fingerprint,
                work=workspace / "dnf-predecessor",
                verify_rpm=_verify_rpm,
                verify_key=_key_identity,
            )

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
            public / channel / "application-key.asc",
            gpg(
                ["--export-options", "export-minimal", "--armor", "--export", fingerprint],
                "export-armor",
            ),
        )
        base = public / channel / manager
        if native_distribution is not None:
            base /= native_distribution
        root = base / facts["architecture"]
        root.mkdir(parents=True, mode=0o700)
        captured = workspace / "inspection" / ("application." + package_format)
        if _digest(captured) != expected_package_sha256:
            raise ReleaseValidationError("Inspected package changed before signing")
        helper_receipt = {}
        if package_format == "deb":
            catalog = _apt_catalog(
                root, captured, facts, issued, expires, channel=channel, predecessor=predecessor
            )
            signed = catalog.with_name("InRelease")
            sign_args = ["--armor", "--clearsign", "--output", str(signed), str(catalog)]
        else:
            packages = root / "packages"
            packages.mkdir(mode=0o700)
            if previous_rpms:
                previous_rpms.retain_packages(packages)
            signing = dict(
                packages=packages,
                signing_home=signing_home,
                fingerprint=fingerprint,
                public_key=public / channel / "application-key.asc",
            )
            rpm = _sign_rpm(
                captured,
                expected_package_sha256,
                workspace=workspace / "sign-application",
                **signing,
            )
            if paired:
                helper = _sign_rpm(
                    workspace / "inspection/dnf4-helper/helper.rpm",
                    expected_dnf4_helper_sha256,
                    workspace=workspace / "sign-helper",
                    **signing,
                )
                helper_inputs.update(
                    dnf4_helper_artifact=helper, expected_dnf4_helper_sha256=helper.stem
                )
                helper_receipt = {
                    "transaction_helper": {
                        "name": "branespace-dnf4-transaction",
                        "architecture": {"arm64": "aarch64", "x86_64": "x86_64"}[
                            facts["architecture"]
                        ],
                        "version": identity.native_version,
                        "release": identity.rpm_release,
                        "input_package_sha256": expected_dnf4_helper_sha256,
                        "signed_package_sha256": helper.stem,
                        "signed_bytes": helper.stat().st_size,
                    },
                    "dnf_distribution": dnf_distribution,
                    "dnf4_library_sha256": expected_dnf4_library_sha256,
                }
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
                **helper_inputs,
            )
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
            if previous_rpms:
                previous_rpms.retain_metadata(root)
                helper_receipt.update(
                    dnf_predecessor=previous_rpms.record, signed_application_sha256=rpm.stem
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
            "mode": "production-signing" if channel == "production" else "R&D",
            "channel": channel,
            **({"apt_distribution": apt_distribution} if apt_distribution is not None else {}),
            **helper_receipt,
            **({"channel_pins_sha256": expected_channel_pins_sha256} if approved_origin else {}),
            "package": identity.name,
            "package_coordinates": identity.record(),
            "package_format": package_format,
            "architecture": facts["architecture"],
            "compatibility_sha256": facts["compatibility_sha256"],
            "input_package_sha256": expected_package_sha256,
            **({"apt_predecessor": predecessor.record()} if predecessor is not None else {}),
            **(
                {"apt_hook_sha256": expected_apt_hook_sha256}
                if package_format == "deb"
                else {}
                if paired
                else {"dnf_plugin_sha256": expected_dnf_plugin_sha256}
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
    parser.add_argument(
        "--dnf4-helper-artifact", type=Path, help="The matching native enterprise helper RPM"
    )
    parser.add_argument("--expected-dnf4-helper-sha256")
    parser.add_argument("--expected-dnf4-library-sha256")
    parser.add_argument(
        "--apt-predecessor-repository",
        type=Path,
        help="Retain an earlier DEB from this independently pinned, signed repository and its sibling public tree.",
    )
    parser.add_argument("--expected-apt-predecessor-sha256")
    parser.add_argument("--dnf-predecessor-repository", type=Path)
    parser.add_argument("--expected-dnf-predecessor-sha256")
    for name in ("expected-application-sha256", "expected-package-sha256", "fingerprint"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument(
        "--valid-until", type=int, required=True, help="UTC Unix timestamp; signed APT expiry."
    )
    parser.add_argument(
        "--package-name", choices=("branespace-rd", "branespace"), default="branespace-rd"
    )
    parser.add_argument("--package-revision", type=int)
    parser.add_argument("--channel", choices=("staging", "production"), default="staging")
    parser.add_argument("--channel-pins", type=Path, help="Owner-selected public signing pins")
    parser.add_argument(
        "--expected-channel-pins-sha256", help="Independent digest of both channel pins"
    )
    result = prepare_repository(**vars(parser.parse_args()))
    print(json.dumps({key: value for key, value in result.items() if key != "objects"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
