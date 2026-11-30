"""Exercise the installed Core CLI against all 84 signed releases on the actual machine."""

import argparse
import contextlib
import io
import json
import os
import platform
import re
import subprocess
import sys
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixture_mirror import TUF, mirror
from reviewed_inputs import WHEEL, load_reviewed, validate_report

from branespace.app.cli.main import main as cli
from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.bootstrap.home.paths import ensure_home


def digest(raw):
    return sha256(raw).hexdigest()


def save(path, doc):
    with path.open("x", encoding="utf8") as handle:
        json.dump(doc, handle, sort_keys=True, indent=2)
        handle.write("\n")


def normal(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = cli(["plugin-registries", *map(str, args)])
    return code, out.getvalue()


def success(*args):
    code, out = normal(*args)
    if code:
        raise ValueError(f"Normal Core CLI {args[0]} failed ({code}): {out}")
    return out


def value(text, label):
    return json.loads(re.search(rf"^{label}: (.+)$", text, re.M)[1])


def observed_wheel(package, expected):
    import branespace

    assert digest(package.read_bytes()) == expected["wheelSha256"]
    installed = Path(branespace.__file__).resolve().parent.parent
    assert (
        installed.is_relative_to(Path(sys.prefix).resolve()) and installed.name == "site-packages"
    ), installed
    with ZipFile(package) as wheel:
        files = [
            name
            for name in wheel.namelist()
            if name.startswith("branespace/") and not name.endswith("/")
        ]
        assert len(files) == expected["verifiedInstalledWheelFiles"] and all(
            (installed / name).read_bytes() == wheel.read(name) for name in files
        )
    return len(files)


def revision(home, sid):
    with (
        select_core_storage(home) as selected, selected.plugin_configuration_storage().session(readonly=True) as db,
        db.read_snapshot(),
    ):
        return db.registry_sources.get(sid).revision


def reality(expected):
    architecture = {"aarch64": "arm64", "AMD64": "x86_64", "ARM64": "arm64"}.get(
        platform.machine(), platform.machine()
    )
    assert expected == f"{sys.platform}-{architecture}", (
        expected,
        sys.platform,
        platform.machine(),
    )
    assert sys.version_info[:2] == (3, 14) and os.getuid() != 0
    dist = {}
    if sys.platform == "linux":
        dist = {
            key: v
            for key, v in platform.freedesktop_os_release().items()
            if key in ("ID", "VERSION_ID", "PRETTY_NAME")
        }
    return {
        "sysPlatform": sys.platform,
        "architecture": architecture,
        "unameMachine": platform.machine(),
        "kernel": platform.release(),
        "distribution": dist or {"macOS": platform.mac_ver()[0]},
        "python": platform.python_version(),
        "uid": os.getuid(),
    }


def verify_output(pins, z, host, home, earlier):
    from branespace.app.runtime.plugins import manifest_io
    from branespace.app.services.extensions.registry_acquisition.commands import receipt_release
    from branespace.kernel.services.extensions.registry_acquisition.facts import read_state

    sid = earlier["sourceId"]
    assert earlier["acquirePid"] != os.getpid()
    inspected = success("inspect", sid, "--home", home)
    assert value(inspected, "source_id") == sid and value(inspected, "enabled") is True
    checked = {}
    with (
        select_core_storage(home) as selected, selected.plugin_configuration_storage().session(readonly=True) as db,
        db.read_snapshot(),
    ):
        reg = db.registry_sources.get(sid)
        receipts = read_state(db, reg).receipts
        expected = {
            (i, row["version"])
            for i, row in pins["packages"].items()
            if earlier["observations"][i]["accepted"]
        }
        assert set(receipts) == expected
        for ident, row in pins["packages"].items():
            obs = earlier["observations"][ident]
            lifecycle = db.lifecycle.get(ident)
            if not obs["accepted"]:
                assert lifecycle is None and obs["archiveGets"] == 0, ident
                checked[ident] = {**obs, "receipt": False, "lifecycle": None}
                continue
            receipt = receipts[ident, row["version"]]
            release = receipt_release(home, reg, receipt)
            assert release == json.loads(z.read("releases/" + ident + ".json"))
            assert lifecycle.state.value == "installed" and lifecycle.version == row["version"]
            path = Path(lifecycle.manifest_path).resolve()
            assert path.is_relative_to(home.resolve())
            path_io = getattr(manifest_io, "source_path_for_io", Path)
            assert row["sha256"] == receipt["package_sha256"] == release["package"]["sha256"]
            assert (
                row["manifestSha256"]
                == receipt["manifest_sha256"]
                == digest(path_io(path).read_bytes())
            )
            assert (
                release["source"]
                == row["source"]
                == json.loads(path_io(path.parent / "SOURCE.json").read_bytes())
            )
            with ZipFile(io.BytesIO(z.read("packages/" + ident + ".bspkg"))) as pkg:
                manifest = json.loads(path_io(path).read_bytes())
                for member in ["plugin.json", "SOURCE.json", *manifest["runtime_artifacts"]]:
                    assert pkg.read(member) == path_io(path.parent / member).read_bytes(), (
                        member
                    )
            checked[ident] = {
                **obs,
                "receipt": True,
                "lifecycle": "installed",
                "activationPerformed": False,
                "runtimeArtifacts": len(manifest["runtime_artifacts"]),
                "manifestSha256": row["manifestSha256"],
            }
    return checked


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("acquire", "readback"))
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--platform", required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--inputs", type=Path, required=True)
    opts = parser.parse_args()
    os.umask(0o077)
    state = opts.state.resolve()
    home = state / "disposable-node"
    if sys.flags.optimize:
        raise SystemExit("Run with normal assertions enabled")
    folder = opts.inputs.resolve(strict=True)
    spec, reviewed, pins, runtime_counts = load_reviewed(folder)
    bundle = folder / "public.zip"
    wheel = folder / WHEEL
    wheel_files = observed_wheel(wheel, spec)
    host = reality(opts.platform)
    with ZipFile(bundle) as z:
        if opts.mode == "readback":

            def deny_network(event, args):
                if event in {"socket.connect", "socket.bind", "socket.getaddrinfo"}:
                    raise RuntimeError("Cold verification attempted network access")

            sys.addaudithook(deny_network)
            earlier = json.loads((state / "acquired.json").read_bytes())
            checked = verify_output(pins, z, host, home, earlier)
            report = {
                "host": host,
                "core": spec["core"],
                "registryCore": spec["registryCore"],
                "releaseWeb": spec["releaseWeb"],
                "plugins": spec["plugins"],
                "web": spec["web"],
                "tufRootSha256": spec["tufRootSha256"],
                "sourceTree": pins["pluginTree"],
                "inventorySha256": pins["inventorySha256"],
                "publicBundleSha256": spec["publicBundleSha256"],
                "hostMapSha256": spec["hostMapSha256"],
                "wheelSha256": spec["wheelSha256"],
                "verifiedInstalledWheelFiles": wheel_files,
                "freshProcessPid": os.getpid(),
                "acquisitionPid": earlier["acquirePid"],
                "registryListenerStopped": True,
                "sourceId": earlier["sourceId"],
                "offlineReadbackNetworkDenied": True,
                "httpsAuthenticated": True,
                "usedNormalCli": True,
                "checkedAt": datetime.now(UTC).isoformat(),
                "packages": checked,
            }
            validate_report(report, opts.label, spec, reviewed, pins, runtime_counts)
            save(state / "result.json", report)
            admitted = sum(r["receipt"] for r in checked.values())
            print(
                f"BRANE_READBACK {opts.platform} admitted {admitted} of {len(checked)}",
                flush=True,
            )
            return
        state.mkdir(mode=0o700)
        initialize_selected_core(ensure_home(home), engine="sqlite")
        observed = {}
        with mirror(state, z, pins) as (origin, reads):
            probed = success("probe", "--base-url", origin)
            assert value(probed, "registry_id") == pins["registryId"]
            added = success(
                "add",
                "--home",
                home,
                "--kind",
                "custom",
                "--base-url",
                origin,
                "--display-name",
                "Private native observation",
                "--priority",
                "0",
                "--expected-registry-id",
                pins["registryId"],
                "--expected-identity-digest",
                value(probed, "identity_digest"),
            )
            sid = value(added, "source_id")

            def coord():
                return ("--home", home, "--expected-revision", revision(home, sid))

            assert (
                json.loads(success("acquisition-probe", sid, *coord()))["root_sha256"]
                == spec["tufRootSha256"]
            )
            success("trust", sid, *coord(), "--expected-root-sha256", spec["tufRootSha256"])
            for ident, row in pins["packages"].items():
                allowed = (
                    host["sysPlatform"] in reviewed[ident]["platforms"]
                    and host["architecture"] in reviewed[ident]["architectures"]
                )
                start = len(reads)
                code, out = normal("install", sid, ident, "--version", row["version"], *coord())
                calls = reads[start:]
                descriptors = [
                    path
                    for path, status in calls
                    if status == 200 and path.startswith(TUF + "targets/releases/")
                ]
                packages = [
                    path
                    for path, status in calls
                    if status == 200 and path.startswith(TUF + "targets/packages/")
                ]
                release = z.read("releases/" + ident + ".json")
                assert descriptors == [
                    TUF + f"targets/releases/{ident}/{digest(release)}.{row['version']}.json"
                ], (ident, out[-300:], calls)
                if allowed:
                    assert code == 0, (ident, out[-700:])
                    response = json.loads(out)
                    assert response["state"] == "installed" and not response["activation_changed"]
                    assert response["package_sha256"] == row["sha256"] and packages == [
                        TUF + f"targets/packages/{row['sha256']}.{row['sha256']}.bspkg"
                    ]
                else:
                    assert code != 0 and "Registry acquisition rejected" in out and not packages, (
                        ident,
                        out,
                        calls,
                    )
                observed[ident] = {
                    "version": row["version"],
                    "accepted": allowed,
                    "source": row["source"],
                    "archiveSha256": row["sha256"],
                    "signedHostDeclaration": row["host"],
                    "archiveGets": len(packages),
                    "releaseGets": len(descriptors),
                    "cliExit": code,
                }
        save(
            state / "acquired.json",
            {"acquirePid": os.getpid(), "sourceId": sid, "observations": observed},
        )
    subprocess.run(
        [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "readback", *sys.argv[2:]],
        check=True,
    )


if __name__ == "__main__":
    main()
