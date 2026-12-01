"""Rebind the public-only signed APT transfer before the offline Ubuntu GUI starts."""

import hashlib
import json
from pathlib import Path
import re
import sys
import tarfile


def require(test, message):
    if not test:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def unpack(archive, subject, destination):
    require(digest(archive) == subject["feedSha256"], "Unexpected APT transfer digest")
    members = subject["members"]
    require(isinstance(members, dict) and 8 <= len(members) <= 36, "Unexpected sealed APT inventory")
    for name, sha in members.items():
        path = Path(name)
        require(not path.is_absolute() and all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", part)
                for part in path.parts) and path.as_posix() == name
                and re.fullmatch(r"[0-9a-f]{64}", sha), "Non-ordinary transfer member")
    require(not (destination / "transfer").exists(), "The transfer destination must be fresh")
    seen = set()
    with tarfile.open(archive, "r|gz") as source:
        for item in source:
            name = item.name.removeprefix("transfer/")
            require(item.name == "transfer/" + name and item.isfile() and name in members
                    and name not in seen and 0 < item.size <= 768 * 1024**2,
                    "Unexpected, repeated or indirect sealed APT member")
            out = destination / item.name
            out.parent.mkdir(parents=True, exist_ok=True)
            blob = source.extractfile(item)
            got = hashlib.sha256()
            with out.open("xb") as target:
                while block := blob.read(1024**2):
                    got.update(block)
                    target.write(block)
            require(got.hexdigest() == members[name] and out.stat().st_size == item.size,
                    "Signed transfer member digest differs")
            seen.add(name)
    require(seen == set(members), "Missing public transfer member")


def verify(root, selected):
    def read(name):
        return json.loads((root / name).read_bytes())
    proof = read("independent-ubuntu-feed.json")
    family = selected["distribution"]
    cpu = selected["architecture"]
    require(family in {"ubuntu/24.04", "ubuntu/26.04"} and cpu in {"arm64", "x86_64"}, "Unsupported fixture target")
    deb_cpu = {"arm64": "arm64", "x86_64": "amd64"}[cpu]
    package = read("native-apt.json")
    require(package["distribution"] == family and package["architecture"] == cpu, "Wrong installer selection")
    repository = read("repository.json")
    launch = read("distribution.json")
    before = read("before-local-signing.json")
    require(proof["research_only"] is True and proof["qualified"] is False
            and proof["published"] is False and proof["release_admission"] is True
            and proof["apt_update"] is True and proof["archive_payload_verified"] is True
            and proof["package_installed"] is False, "Wrong independent acquisition proof")
    require(proof["source_core"] == selected["core"] and proof["source_plugins"] == selected["plugins"]
            and package["wheel_sha256"] == selected["wheelSha256"], "Wrong source or installed Core subject")
    require(package["dpkg_fields"] == ["branespace","0.1.0-1",deb_cpu]
            and launch["linux_distribution"] == family and launch["installation_owner"] == "apt"
            and launch["revision"] == 1, "Wrong native package owner or distribution")
    require(repository["input_package_sha256"] == before["expected_deb"] == package["package_sha256"]
            == proof["apt_download_sha256"] == selected["debSha256"], "Unexpected signed Debian package")
    require(proof["gpgv_valid_fingerprint"] == repository["fingerprint"] == before["fingerprint"] == selected["testFingerprint"]
            and before["disposable"] is True, "Wrong independent signing identity")
    require((root / "public/production/application-key.asc").read_bytes().startswith(b"-----BEGIN PGP PUBLIC KEY BLOCK-----\n"),
            "The public test key is absent")
    require(digest(root / "repository.json") == proof["repo_sha256"] == selected["repositorySha256"]
            and digest(root / "independent-ubuntu-feed.json") == selected["independentSha256"], "Unexpected producer receipts")
    name = f"public/production/apt/{family}/{cpu}/pool/{selected['debSha256']}.deb"
    require(selected["members"].get(name) == selected["debSha256"], "Wrong signed APT pool object")


if __name__ == "__main__":
    archive, selection, destination = map(Path, sys.argv[1:])
    selected = json.loads(selection.read_bytes())
    unpack(archive, selected, destination)
    verify(destination / "transfer", selected)
    print("Selected signed Ubuntu feed and complete public inventory verified.", flush=True)
