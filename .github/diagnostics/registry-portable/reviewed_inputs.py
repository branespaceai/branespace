"""Read a release operator's pinned public documents and explicit host rows."""

import io
import json
import re
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

WHEEL = "branespace-0.1.0-py3-none-any.whl"
ROLES = ("root", "timestamp", "snapshot", "targets")
REPO = "https://github.com/branespaceai/branespace_plugins"
FIELDS = {
    "core",
    "registryCore",
    "releaseWeb",
    "plugins",
    "web",
    "publicBundleSha256",
    "hostMapSha256",
    "tufRootSha256",
    "wheelSha256",
    "verifiedInstalledWheelFiles",
}


def check(condition, detail):
    if not condition:
        raise ValueError(detail)


def digest(raw):
    return sha256(raw).hexdigest()


def document(raw):
    def unique(items):
        result = dict(items)
        check(len(result) == len(items), "Duplicate JSON field")
        return result

    def invalid(value):
        raise ValueError("Invalid JSON number " + value)

    return json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)


def read_hash(path, expected):
    check(
        type(expected) is str and re.fullmatch("[0-9a-f]{64}", expected),
        "Expected a full lowercase SHA-256",
    )
    check(path.is_file() and path.resolve(strict=True) == path, "Expected a canonical regular file")
    raw = path.read_bytes()
    check(digest(raw) == expected, "Independent digest differs for " + path.name)
    return raw


def dimensions(row):
    check(
        type(row) is dict and set(row) == {"architectures", "platforms"},
        "Explicit signed host row is required",
    )
    for k, possible in (
        ("architectures", {"x86_64", "arm64"}),
        ("platforms", {"darwin", "linux", "win32"}),
    ):
        parts = row[k]
        check(
            type(parts) is list
            and parts
            and all(type(x) is str and x in possible for x in parts)
            and len(set(parts)) == len(parts),
            "Invalid signed host dimension " + k,
        )


def allows(row, family, arch):
    return family in row["platforms"] and arch in row["architectures"]


def selection(raw):
    spec = document(raw)
    check(type(spec) is dict and set(spec) == FIELDS, "Expected complete release-owner pins")
    for key in FIELDS - {"verifiedInstalledWheelFiles"}:
        width = 40 if key in {"core", "registryCore", "plugins", "web", "releaseWeb"} else 64
        check(
            type(spec[key]) is str and re.fullmatch("[a-f0-9]{" + str(width) + "}", spec[key]),
            "Invalid release-owner pin " + key,
        )
    check(
        type(spec["verifiedInstalledWheelFiles"]) is int
        and spec["verifiedInstalledWheelFiles"] > 0,
        "Expected the source-verified Core wheel inventory size",
    )
    return spec


def load_reviewed(folder):
    spec = selection((folder / "selection.json").read_bytes())
    reviewed = document(read_hash(folder / "candidate-hosts.json", spec["hostMapSha256"]))
    raw = read_hash(folder / "public.zip", spec["publicBundleSha256"])
    wheel = read_hash(folder / WHEEL, spec["wheelSha256"])
    with ZipFile(io.BytesIO(raw)) as z:
        coordinates = document(z.read("coordinates.json"))
        for field, source in (
            ("coreTools", "registryCore"),
            ("plugins", "plugins"),
            ("webTools", "web"),
            ("hostMapSha256", "hostMapSha256"),
            ("disposableRootSha256", "tufRootSha256"),
        ):
            check(coordinates[field] == spec[source], "Export differs from selected " + source)
        check(digest(z.read("roles/root.json")) == spec["tufRootSha256"], "Root bytes differ")
        rows = coordinates["packages"]
        check(
            isinstance(reviewed, dict) and len(reviewed) == 84 and set(reviewed) == set(rows),
            "Reviewed 0.1.0 roster differs",
        )
        check(
            not set(coordinates["held"]).intersection(rows), "Held package appears in the release"
        )
        expected = {"coordinates.json", *("roles/" + role + ".json" for role in ROLES)}
        targets = document(z.read("roles/targets.json"))["signed"]["targets"]
        selected_targets = set()
        counts = {}
        for ident, row in rows.items():
            check(
                re.fullmatch(r"ai\.branespace\.[a-z0-9_.-]+", ident) and row["id"] == ident,
                "Invalid identity",
            )
            item = reviewed[ident]
            dimensions(item)
            desc_name = "releases/" + ident + ".json"
            arc_name = "packages/" + ident + ".bspkg"
            expected.update((desc_name, arc_name))
            desc = z.read(desc_name)
            package = z.read(arc_name)
            parsed = document(desc)
            check(
                row["host"] == item
                and parsed["compatibility"] == {**item, "coreVersion": "0.1.0", "python": "3.14"},
                "Reviewed and signed host declaration differ for " + ident,
            )
            release_key = "releases/" + ident + "/" + row["version"] + ".json"
            archive_key = "packages/" + row["sha256"] + ".bspkg"
            for key, body in ((release_key, desc), (archive_key, package)):
                check(
                    targets.get(key) == {"length": len(body), "hashes": {"sha256": digest(body)}},
                    "Signed target hash/length differs for " + ident,
                )
                selected_targets.add(key)
            check(
                parsed["package"]
                == {"sha256": digest(package), "sizeBytes": len(package), "target": archive_key}
                and row["sizeBytes"] == len(package)
                and row["version"] == parsed["version"]
                and ident == parsed["pluginId"]
                and parsed["registryId"] == coordinates["registryId"]
                and row["source"]
                == parsed["source"]
                == {"commit": spec["plugins"], "subpath": row["path"], "repository": REPO},
                "Package or source selection differs for " + ident,
            )
            with ZipFile(io.BytesIO(package)) as archive:
                manifest = archive.read("plugin.json")
                check(
                    digest(manifest) == row["manifestSha256"] == parsed["manifestSha256"]
                    and document(archive.read("SOURCE.json")) == row["source"],
                    "Archived identity differs for " + ident,
                )
                m = document(manifest)
                check(
                    m["id"] == ident and m["version"] == row["version"],
                    "Inconsistent plugin manifest",
                )
                counts[ident] = len(m["runtime_artifacts"])
        check(
            len(z.namelist()) == len(expected)
            and set(z.namelist()) == expected
            and set(targets) == selected_targets,
            "Unexpected public transfer member or signed target",
        )
    with ZipFile(io.BytesIO(wheel)) as distribution:
        files = [
            n
            for n in distribution.namelist()
            if n.startswith("branespace/") and not n.endswith("/")
        ]
        check(
            len(files) == len(set(files)) == spec["verifiedInstalledWheelFiles"],
            "Unexpected Core wheel file inventory",
        )
    return spec, reviewed, coordinates, counts


def validate_report(report, label, spec, reviewed, coords, counts):
    hosts = {
        "macos-apple-silicon": ("darwin", "arm64", None),
        "macos-intel": ("darwin", "x86_64", None),
        "ubuntu-x86": ("linux", "x86_64", "ubuntu"),
        "ubuntu-arm": ("linux", "arm64", "ubuntu"),
        "centos-x86": ("linux", "x86_64", "centos"),
    }
    family, arch, distro = hosts[label]
    host = report["host"]
    check(
        host["sysPlatform"] == family
        and host["architecture"] == arch
        and type(host["uid"]) is int
        and host["uid"] > 0
        and {"aarch64": "arm64"}.get(host["unameMachine"], host["unameMachine"]) == arch,
        "Different actual host",
    )
    if distro is not None:
        check(
            host["distribution"]["ID"] == distro
            and host["distribution"]["VERSION_ID"] == ("10" if distro == "centos" else "24.04"),
            "Unexpected Linux distribution",
        )
    else:
        check(bool(host["distribution"]["macOS"]), "No observed macOS version")
    check(bool(host["kernel"]) and host["python"].startswith("3.14."), "Missing native environment")
    expected = {
        **spec,
        "sourceTree": coords["pluginTree"],
        "inventorySha256": coords["inventorySha256"],
        "registryListenerStopped": True,
        "httpsAuthenticated": True,
        "usedNormalCli": True,
    }
    for key, value in expected.items():
        check(
            type(report.get(key)) is type(value) and report[key] == value,
            "Receipt binding differs for " + key,
        )
    check(
        all(type(report[k]) is int and report[k] > 0 for k in ("freshProcessPid", "acquisitionPid"))
        and report["freshProcessPid"] != report["acquisitionPid"],
        "Missing independent cold process",
    )
    check(set(report["packages"]) == set(reviewed), "Incomplete host observations")
    admitted = 0
    for ident, row in coords["packages"].items():
        allowed = allows(reviewed[ident], family, arch)
        r = report["packages"][ident]
        check(
            r["accepted"] is allowed
            and r["receipt"] is allowed
            and type(r["releaseGets"]) is int
            and r["releaseGets"] == 1
            and type(r["archiveGets"]) is int
            and r["archiveGets"] == int(allowed)
            and type(r["cliExit"]) is int
            and (r["cliExit"] == 0) == allowed
            and r["signedHostDeclaration"] == reviewed[ident]
            and r["source"] == row["source"]
            and r["version"] == row["version"]
            and r["archiveSha256"] == row["sha256"],
            "Admission or pre-archive refusal differs for " + ident,
        )
        if allowed:
            check(
                r["lifecycle"] == "installed"
                and r["activationPerformed"] is False
                and r["manifestSha256"] == row["manifestSha256"]
                and type(r["runtimeArtifacts"]) is int
                and r["runtimeArtifacts"] == counts[ident],
                "Durable installed readback differs for " + ident,
            )
            admitted += 1
        else:
            check(r["lifecycle"] is None, "Denied package unexpectedly installed")
    return admitted, len(reviewed) - admitted


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--label")
    args = parser.parse_args()
    bound = load_reviewed(args.inputs.resolve(strict=True))
    if args.report is None:
        print("Verified", len(bound[1]), "explicit package rows and their public targets")
    else:
        check(args.label, "Supply the actual observed host label")
        print(args.label, validate_report(document(args.report.read_bytes()), args.label, *bound))
