"""Reopen the signed predecessor of one distribution's ordinary DNF 4 repository."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import re
import shutil
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.delivery.linux_coordinates import package_identity
from tools.web_shell.native.commands import run_step

REPO = "{http://linux.duke.edu/metadata/repo}"
COMMON = "{http://linux.duke.edu/metadata/common}"
RPM = "{http://linux.duke.edu/metadata/rpm}"
HELPER = "branespace-dnf4-transaction"
SHA = r"[0-9a-f]{64}"
METADATA = rf"repodata/({SHA})-(primary|filelists|other)\.xml\.(gz|zst)"


def _require(condition):
    if not condition:
        raise ReleaseValidationError("The selected DNF 4 predecessor or its signed contents differ")


def _xml(data):
    _require(b"<!DOCTYPE" not in data and b"<!ENTITY" not in data)
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise ReleaseValidationError("Invalid signed DNF 4 repository XML") from exc


def _one(parent, name):
    found = parent.findall(name)
    _require(len(found) == 1)
    return found[0]


def primary_index(repomd: bytes, metadata: dict[str, bytes]):
    root = _xml(repomd)
    _require(root.tag == REPO + "repomd")
    types = set()
    for node in root.findall(REPO + "data"):
        kind = node.get("type")
        href = _one(node, REPO + "location").get("href", "")
        match = re.fullmatch(METADATA, href)
        _require(match and match[2] == kind and kind not in types and href in metadata)
        types.add(kind)
        packed = metadata[href]
        digest = _one(node, REPO + "checksum")
        _require(digest.attrib == {"type": "sha256"} and digest.text == match[1])
        _require(hashlib.sha256(packed).hexdigest() == match[1])
        _require(_one(node, REPO + "size").text == str(len(packed)))
        if kind == "primary":
            size = int(_one(node, REPO + "open-size").text)
            _require(0 < size <= 1024 * 1024)
            if href.endswith(".gz"):
                stream = gzip.GzipFile(fileobj=io.BytesIO(packed))
            else:
                from compression import zstd

                stream = zstd.ZstdFile(io.BytesIO(packed))
            with stream:
                raw = stream.read(size + 1)
            opened = _one(node, REPO + "open-checksum")
            _require(len(raw) == size and opened.attrib == {"type": "sha256"})
            _require(hashlib.sha256(raw).hexdigest() == opened.text)
            primary = _xml(raw)
    _require(types == {"primary", "filelists", "other"})
    return primary


def signed_pairs(primary, version, max_revision, arch):
    listed = {}
    packages = primary.findall(COMMON + "package")
    _require(primary.tag == COMMON + "metadata" and primary.get("packages") == str(len(packages)))
    _require(2 <= len(packages) <= 2 * 64)
    for node in packages:
        name = _one(node, COMMON + "name").text
        _require(node.attrib == {"type": "rpm"} and name in {"branespace", HELPER})
        evr = _one(node, COMMON + "version").attrib
        revision = evr.get("rel", "")
        _require(re.fullmatch(r"[1-9][0-9]{0,3}", revision) and int(revision) <= max_revision)
        _require(evr == {"epoch": "0", "ver": version, "rel": revision})
        _require(_one(node, COMMON + "arch").text == arch and (revision, name) not in listed)
        field = _one(node, COMMON + "checksum")
        sha = field.text
        _require(field.attrib == {"type": "sha256", "pkgid": "YES"} and re.fullmatch(SHA, sha))
        _require(_one(node, COMMON + "location").attrib == {"href": "packages/" + sha + ".rpm"})
        size = int(_one(node, COMMON + "size").get("package"))
        _require(0 < size <= 2 * 1024**3)
        if name == "branespace":
            isa = {"aarch64": "aarch-64", "x86_64": "x86-64"}[arch]
            helper = f"{HELPER}({isa})"
            reqs = _one(_one(node, COMMON + "format"), RPM + "requires")
            matching = [e.attrib for e in reqs.findall(RPM + "entry") if e.get("name") == helper]
            _require(matching == [{"name": helper, "flags": "EQ", **evr}])
        listed[revision, name] = (sha, size)
    _require(len({v[0] for v in listed.values()}) == len(listed))
    _require(
        all((revision, name) in listed for revision, _ in listed for name in ("branespace", HELPER))
    )
    _require((str(max_revision), HELPER) in listed)
    return listed


@dataclass
class DnfPredecessor:
    record: dict
    packages: tuple[Path, ...]
    metadata: dict[str, bytes]

    def retain_metadata(self, root):
        for name, body in self.metadata.items():
            dest = root / name
            if dest.exists():
                _require(dest.read_bytes() == body)
            else:
                with dest.open("xb") as stream:
                    stream.write(body)

    def retain_packages(self, root):
        for src in self.packages:
            with src.open("rb") as incoming, (root / src.name).open("xb") as out:
                shutil.copyfileobj(incoming, out)


def load_predecessor(report, digest, *, facts, fingerprint, work, verify_rpm, verify_key):
    from tools.web_shell.delivery.linux_package_inspection import _capture

    _require(report.is_absolute() and report.resolve(strict=True) == report)
    raw = read_regular_input(report, label="previous DNF 4 repository")
    _require(len(raw) <= 128 * 1024 and hashlib.sha256(raw).hexdigest() == digest)
    old = json.loads(raw, object_pairs_hook=json_object_without_duplicate_keys)
    prior, current = package_identity(old), package_identity(facts)
    distro, arch = facts["dnf_distribution"], facts["architecture"]
    _require(prior.name == current.name == old["package"] == "branespace")
    _require(prior.release_version == current.release_version and prior.revision < current.revision)
    _require(
        (
            old["channel"],
            old["package_format"],
            old["dnf_distribution"],
            old["architecture"],
            old["fingerprint"],
        )
        == ("production", "rpm", distro, arch, fingerprint)
    )
    _require(old["archive_payload_verified"] is True and old["release_admission_executed"] is True)
    prefix = f"production/dnf/{distro}/{arch}/"
    public = report.parent / "public"
    rows = {r["path"]: r for r in old["objects"]}
    _require(len(rows) == len(old["objects"]) <= 256)
    work.mkdir(mode=0o700)

    def small(name, role):
        row = rows[name]
        path = public / name
        _require(path.resolve(strict=True) == path and row["role"] == role)
        _require(0 < row["size"] == path.stat().st_size <= 4 * 1024**2)
        data = read_regular_input(path, label="previous DNF 4 metadata")
        _require(len(data) == row["size"] and hashlib.sha256(data).hexdigest() == row["sha256"])
        return data

    key = work / "public.asc"
    key.write_bytes(small("production/application-key.asc", "immutable"))
    listing = run_step(
        [
            "/usr/bin/gpg",
            "--no-options",
            "--batch",
            "--homedir",
            str(work),
            "--with-colons",
            "--show-keys",
            str(key),
        ],
        workspace=work,
        label="old-dnf-key-identity",
    )
    verify_key(listing, fingerprint)
    keyring = work / "public.gpg"
    run_step(
        [
            "/usr/bin/gpg",
            "--no-options",
            "--batch",
            "--homedir",
            str(work),
            "--dearmor",
            "--output",
            str(keyring),
            str(key),
        ],
        workspace=work,
        label="old-dnf-key",
    )
    repomd, signature = work / "repomd.xml", work / "repomd.xml.asc"
    repomd.write_bytes(small(prefix + "repodata/repomd.xml", "catalog"))
    signature.write_bytes(small(prefix + "repodata/repomd.xml.asc", "catalog"))
    result = run_step(
        [
            "/usr/bin/gpgv",
            "--homedir",
            str(work),
            "--keyring",
            str(keyring),
            "--status-fd",
            "1",
            str(signature),
            str(repomd),
        ],
        workspace=work,
        label="old-dnf-catalog",
    )
    signers = [
        row.split()[-1].decode("ascii")
        for row in result.splitlines()
        if row.startswith(b"[GNUPG:] VALIDSIG ")
    ]
    _require(signers == [fingerprint])
    metadata = {}
    inventory = {keyname for keyname in rows if keyname.startswith(prefix + "packages/")}
    expected = {
        "production/application-key.asc",
        prefix + "repodata/repomd.xml",
        prefix + "repodata/repomd.xml.asc",
    }
    for path in rows.keys() - expected - inventory:
        relative = path.removeprefix(prefix)
        match = re.fullmatch(METADATA, relative)
        _require(path.startswith(prefix) and match and match[1] == rows[path]["sha256"])
        metadata[relative] = small(path, "immutable")
    rpm_arch = {"arm64": "aarch64", "x86_64": "x86_64"}[arch]
    listed = signed_pairs(
        primary_index(repomd.read_bytes(), metadata), prior.native_version, prior.revision, rpm_arch
    )
    _require(inventory == {prefix + "packages/" + sha + ".rpm" for sha, _ in listed.values()})
    current_helper = old["transaction_helper"]
    _require(
        listed[prior.rpm_release, HELPER]
        == (current_helper["signed_package_sha256"], current_helper["signed_bytes"])
    )
    if len(listed) > 2:
        _require(old["signed_application_sha256"] == listed[prior.rpm_release, "branespace"][0])
    captured = []
    for (revision, name), (sha, size) in sorted(listed.items()):
        path = prefix + "packages/" + sha + ".rpm"
        _require(rows[path] == {"path": path, "role": "immutable", "sha256": sha, "size": size})
        package = work / (sha + ".rpm")
        _capture(public / path, package, sha)
        _require(package.stat().st_size == size)
        verify_rpm(package, key, work)
        identity = run_step(
            ["/usr/bin/rpm", "-qp", "--qf", "%{NAME}|%{VERSION}|%{RELEASE}|%{ARCH}", str(package)],
            workspace=work,
            label=f"old-dnf-identity-{name}-{revision}",
        )
        _require(identity.decode() == f"{name}|{prior.native_version}|{revision}|{rpm_arch}")
        captured.append(package)
    return DnfPredecessor(
        {"revision": prior.revision, "repomd": repomd.read_bytes().decode("utf-8")},
        tuple(captured),
        metadata,
    )
