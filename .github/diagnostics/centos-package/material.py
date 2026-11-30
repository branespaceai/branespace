"""Verify the independently selected CentOS rehearsal input and public feed."""

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tarfile


def require(result, message):
    if not result:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(Path(path).read_bytes())


def save(path, data):
    with path.open("x") as stream:
        json.dump(data, stream, sort_keys=True, indent=2)
        stream.write("\n")


def chosen(path):
    c = read(path)
    require(
        c["repository"] == "branespaceai/branespace" and c["distribution"] == "centos/10",
        "Wrong research target",
    )
    require(
        c["core"] == "c37ade4223ad5e30bd1bbbf1345feabdb13693c8"
        and c["plugins"] == "373e1df55f23d9d34179f73c5576c310e3348b6a",
        "Wrong product pair",
    )
    names = set(c["members"])
    require(
        "native-selection.json" in names
        and c["members"]["native-selection.json"]["sha256"] == c["selection_sha256"],
        "Foreign selection",
    )
    require(
        names == {
            "native-selection.json", "core.pack", "branespace-0.1.0-py3-none-any.whl",
            "native-payload.tar.gz", "guest_centos_package.py", "guest_verify_centos_feed.py",
            "compatibility-lock.json", "integration-contract.md", "shell-compatibility.json",
            "shell.tar.gz",
        },
        "Unexpected packet member",
    )
    require(
        c["producer"] == "guest_centos_package.py" and c["verifier"] == "guest_verify_centos_feed.py",
        "Unknown producer or verifier",
    )
    return c


def input_archive(path, c, destination, single=None):
    require(
        digest(path) == c["tar_sha256"] and path.stat().st_size == c["size"], "Input packet changed"
    )
    if single is None:
        destination.mkdir(mode=0o700)
    with tarfile.open(path) as archive:
        members = archive.getmembers()
        require(
            len(members) == len(c["members"]) and {m.name for m in members} == set(c["members"]),
            "Input packet member names differ",
        )
        for member in members:
            require(
                member.isfile() and member.size == c["members"][member.name]["size"],
                "Input package member type or size differs",
            )
            if single is not None and member.name != single:
                continue
            target = destination / (member.name if single is None else "verify.py")
            with archive.extractfile(member) as inp, target.open("xb") as out:
                shutil.copyfileobj(inp, out, 1024 * 1024)
            require(
                digest(target) == c["members"][member.name]["sha256"],
                "Extracted input digest differs",
            )


def feed_files(root):
    # The export crosses from the producer into a pristine guest. Export the
    # public feed and the verifier's public receipts only.
    controls = {
        "repository.json",
        "before-local-signing.json",
        "distribution.json",
        "shell-compatibility.json",
        "compatibility-lock.json",
        "install.sh",
        "test-public-channel-pins.json",
    }
    files = []
    for path in root.rglob("*"):
        rel = path.relative_to(root).as_posix()
        require(not path.is_symlink(), "Public transfer contains a symbolic link")
        if path.is_dir():
            continue
        require(stat.S_ISREG(path.stat().st_mode), "Unrecognized transfer member")
        if rel.startswith("public/"):
            allowed = rel == "public/production/application-key.asc" or re.fullmatch(
                r"public/production/dnf/centos/10/x86_64/(?:packages/[a-f0-9]{64}\.rpm|repodata/[\w.-]+)",
                rel,
            )
        else:
            allowed = rel in controls or rel == "native-centos-rehearsal.json"
        require(allowed, "Unexpected file in test transfer: " + rel)
        files.append(path)
    require(12 <= len(files) <= 25, "Incomplete native feed or unexpected additional files")
    return sorted(files)


def export(root, transport, verifier, config):
    c = chosen(config)
    require(
        digest(verifier) == c["members"][c["verifier"]]["sha256"], "Independent checker changed"
    )
    inputs = feed_files(root)
    repo = root / "repository.json"
    pre = read(root / "before-local-signing.json")
    fingerprint = pre["fingerprint"]
    require(
        pre["used_real_production_key"] is False and re.fullmatch(r"[A-F0-9]{40}", fingerprint),
        "Expected disposable signer",
    )
    payload = transport / "feed.tar"
    with tarfile.open(payload, "x") as archive:
        for path in inputs:
            archive.add(path, path.relative_to(root).as_posix(), recursive=False)
    require(30_000_000 < payload.stat().st_size < 650_000_000, "Unexpected native output size")
    record = {
        "phase": "producer",
        "core": c["core"],
        "plugins": c["plugins"],
        "selection_sha256": c["selection_sha256"],
        "feed_sha256": digest(payload),
        "size": payload.stat().st_size,
        "repository_sha256": digest(repo),
        "fingerprint": fingerprint,
        "objects": len(inputs),
        "packages": {p.name: digest(p) for p in inputs if p.suffix == ".rpm"},
    }
    require(
        len(record["packages"]) == 2
        and all(k == v + ".rpm" for k, v in record["packages"].items()),
        "Unsigned or unexpected package pair",
    )
    print("CENTOS_PACKAGE_RECORD " + json.dumps(record, sort_keys=True), flush=True)


def import_feed(transport, expected, target):
    outcome = read(expected)
    archive_path = transport / "feed.tar"
    require(
        archive_path.stat().st_size == outcome["size"]
        and digest(archive_path) == outcome["feed_sha256"],
        "Foreign producer transfer",
    )
    target.mkdir(mode=0o755)
    with tarfile.open(archive_path, "r:") as archive:
        members = archive.getmembers()
        require(
            len(members) == len({m.name for m in members}) == outcome["objects"],
            "Foreign transfer inventory",
        )
        for member in members:
            parts = PurePosixPath(member.name)
            require(
                member.isfile() and not parts.is_absolute() and ".." not in parts.parts,
                "Invalid feed path",
            )
            destination = target.joinpath(*parts.parts)
            destination.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
            with archive.extractfile(member) as inp, destination.open("xb") as out:
                shutil.copyfileobj(inp, out, 1024 * 1024)
            destination.chmod(0o644)
    require(
        digest(target / "repository.json") == outcome["repository_sha256"]
        and len(feed_files(target)) == outcome["objects"],
        "Copied producer output differs",
    )


def record(phase, logfile, result, seed):
    entries = [
        json.loads(line[len("CENTOS_PACKAGE_RECORD ") :])
        for line in logfile.read_text().splitlines()
        if line.startswith("CENTOS_PACKAGE_RECORD ")
    ]
    require(len(entries) == 1 and entries[0]["phase"] == phase, "Expected one native phase receipt")
    entry = entries[0]
    save(result / (phase + ".json"), entry)
    if phase == "producer":
        save(seed / "producer.json", entry)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=("extract", "verifier", "inputs", "selectors", "export", "import", "record"),
    )
    parser.add_argument("values", nargs="+")
    a = parser.parse_args()
    values = [Path(x) for x in a.values]
    if a.action in ("extract", "verifier"):
        packet, config, destination = values
        selected = chosen(config)
        input_archive(
            packet, selected, destination, selected["verifier"] if a.action == "verifier" else None
        )
    elif a.action == "inputs":
        c = chosen(values[0])
        print(c["selection_sha256"], c["producer"], c["verifier"])
    elif a.action == "selectors":
        outcome = read(values[0])
        print(outcome["repository_sha256"], outcome["fingerprint"])
    elif a.action == "export":
        export(*values)
    elif a.action == "import":
        import_feed(*values)
    else:
        record(a.values[0], *values[1:])
