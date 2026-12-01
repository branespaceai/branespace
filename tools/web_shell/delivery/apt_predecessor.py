"""Authenticate the prior APT index, its package controls and immutable by-hash history."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import re
from dataclasses import dataclass
from pathlib import Path

from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.delivery.linux_coordinates import package_identity
from tools.web_shell.delivery.linux_package_inspection import _capture
from tools.web_shell.native.commands import run_step


@dataclass(frozen=True)
class HistoricalPackage:
    package: Path
    version: str
    sha256: str

    def record(self) -> dict:
        return {"version": self.version, "sha256": self.sha256, "size": self.package.stat().st_size}


@dataclass(frozen=True)
class AptPredecessor:
    artifacts: tuple[HistoricalPackage, ...]
    packages: bytes
    by_hash: dict[str, bytes]

    def record(self) -> dict:
        return self.artifacts[0].record()


def require(value: bool) -> None:
    if not value:
        raise ReleaseValidationError("The authenticated predecessor APT package or index differs")


def _uncompressed(data: bytes, limit: int) -> bytes:
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
            decoded = stream.read(limit + 1)
    except (OSError, EOFError) as error:
        raise ReleaseValidationError("The previous compressed APT index is invalid") from error
    require(len(decoded) <= limit)
    return decoded


def _stanza_field(stanza: bytes, name: str) -> str:
    prefix = name.encode() + b": "
    values = [line[len(prefix) :] for line in stanza.splitlines() if line.startswith(prefix)]
    require(len(values) == 1)
    return values[0].decode("ascii")


def load_predecessor(
    report: Path, expected_digest: str, *, facts: dict, channel: str, fingerprint: str, work: Path
) -> AptPredecessor:
    require(report.is_absolute() and report.resolve(strict=True) == report)
    raw = read_regular_input(report, label="previous APT repository")
    require(len(raw) <= 64 * 1024 and hashlib.sha256(raw).hexdigest() == expected_digest)
    old = json.loads(raw, object_pairs_hook=json_object_without_duplicate_keys)
    previous, current = package_identity(old), package_identity(facts)
    require(current.name == previous.name == old["package"] == "branespace")
    require(
        current.release_version == previous.release_version and previous.revision < current.revision
    )
    distro, arch = facts["apt_distribution"], facts["architecture"]
    require(old["apt_distribution"] == distro and old["architecture"] == arch)
    require(
        old["channel"] == channel
        and old["fingerprint"] == fingerprint
        and old["package_format"] == "deb"
    )
    require(old["archive_payload_verified"] is True and old["release_admission_executed"] is True)
    deb_arch = {"arm64": "arm64", "x86_64": "amd64"}[arch]
    root = f"{channel}/apt/{distro}/{arch}"
    dist = f"{root}/dists/{channel}"
    index_dir = f"{dist}/main/binary-{deb_arch}"
    public = report.parent / "public"
    rows = {r["path"]: r for r in old["objects"]}
    require(len(rows) == len(old["objects"]) and len(rows) <= 5 + 3 * 64)

    def member(name: str) -> bytes:
        path = public / name
        require(name in rows and path.resolve(strict=True) == path)
        require(0 < rows[name]["size"] <= 64 * 1024 and path.stat().st_size == rows[name]["size"])
        content = read_regular_input(path, label="previous APT repository member")
        require(len(content) == rows[name]["size"])
        require(hashlib.sha256(content).hexdigest() == rows[name]["sha256"])
        return content

    work.mkdir(mode=0o700)
    key = work / "key.asc"
    key.write_bytes(member(f"{channel}/application-key.asc"))
    signature = work / "InRelease"
    signature.write_bytes(member(f"{dist}/InRelease"))
    # gpgv reads only the captured public key. The selected issuer's key home is untouched.
    keyring = work / "key.gpg"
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
        label="old-apt-key",
    )
    decoded = work / "Release"
    status = run_step(
        [
            "/usr/bin/gpgv",
            "--homedir",
            str(work),
            "--keyring",
            str(keyring),
            "--status-fd",
            "1",
            "--output",
            str(decoded),
            str(signature),
        ],
        workspace=work,
        label="old-apt-inrelease",
    )
    signers = [
        line.split()[-1].decode("ascii")
        for line in status.splitlines()
        if line.startswith(b"[GNUPG:] VALIDSIG ")
    ]
    require(signers == [fingerprint] and decoded.read_bytes() == member(f"{dist}/Release"))
    release = decoded.read_text().splitlines()
    require(
        release.count(f"Suite: {channel}") == 1 and release.count(f"Architectures: {deb_arch}") == 1
    )
    require(release.count(f"X-Branespace-APT-Distribution: {distro}") == 1)
    indexes = []
    for name in ("Packages", "Packages.gz"):
        data = member(f"{index_dir}/{name}")
        digest = hashlib.sha256(data).hexdigest()
        require(release.count(f" {digest} {len(data)} main/binary-{deb_arch}/{name}") == 1)
        require(member(f"{index_dir}/by-hash/SHA256/{digest}") == data)
        indexes.append(data)
    index, compressed = indexes
    require(_uncompressed(compressed, len(index)) == index and index.endswith(b"\n\n"))
    stanzas = index[:-2].split(b"\n\n")
    # Leave space for the new package in the bounded public updates index.
    require(1 <= len(stanzas) < 64)
    packages = []
    suffixes = set()
    remaining = index
    last_revision = current.revision
    for stanza in stanzas:
        suffixes.add(remaining)
        remaining = remaining[len(stanza) + 2 :]
        version = _stanza_field(stanza, "Version")
        match = re.fullmatch(re.escape(current.native_version) + r"-([1-9][0-9]{0,3})", version)
        require(match is not None and int(match[1]) < last_revision)
        last_revision = int(match[1])
        require(_stanza_field(stanza, "Package") == current.name)
        require(_stanza_field(stanza, "Architecture") == deb_arch)
        require(_stanza_field(stanza, "X-Branespace-APT-Distribution") == distro)
        digest = _stanza_field(stanza, "SHA256")
        require(re.fullmatch(r"[a-f0-9]{64}", digest) is not None)
        relative = f"pool/{digest}.deb"
        pool = f"{root}/{relative}"
        require(pool in rows and rows[pool]["sha256"] == digest)
        require(_stanza_field(stanza, "Filename") == relative)
        captured = work / (digest + ".deb")
        _capture(public / pool, captured, digest)
        size = captured.stat().st_size
        require(size == rows[pool]["size"])
        control = run_step(
            ["/usr/bin/dpkg-deb", "--field", str(captured)],
            workspace=work,
            label=f"old-apt-control-{last_revision}",
        )
        trailer = f"Filename: {relative}\nSize: {size}\nSHA256: {digest}\n\n".encode()
        require(stanza + b"\n\n" == control + trailer)
        packages.append(HistoricalPackage(captured, version, digest))
    require(
        packages[0].version == previous.deb_version
        and packages[0].sha256 == old["input_package_sha256"]
    )
    require(old.get("apt_predecessor") == (packages[1].record() if len(packages) > 1 else None))
    # Existing bootstrap versions depend on retaining each earlier catalog's
    # immutable indexes, including the original gzip bytes from that issuer.
    by_hash = {}
    seen = set()
    prefix = f"{index_dir}/by-hash/SHA256/"
    for path in rows:
        if not path.startswith(prefix):
            continue
        digest = path.removeprefix(prefix)
        require(
            re.fullmatch(r"[0-9a-f]{64}", digest) is not None and digest == rows[path]["sha256"]
        )
        content = member(path)
        compressed_index = content.startswith(b"\x1f\x8b")
        original = _uncompressed(content, len(index)) if compressed_index else content
        require(original in suffixes and (original, compressed_index) not in seen)
        seen.add((original, compressed_index))
        by_hash[digest] = content
    require(len(seen) == 2 * len(packages))
    return AptPredecessor(tuple(packages), index, by_hash)
