"""Disposable Windows build handoffs with independently constructed records."""

import hashlib
import json
import zipfile

from tools.web_shell.windows.pipeline import inputs

COMMIT = "a" * 40


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def starter_inventory(files, plugins):
    return {
        "schema": "branespace.desktop_starter_inventory.v1",
        "release_qualified": False,
        "plugins": plugins,
        "files": {
            name: {"size": len(raw), "sha256": "sha256:" + sha(raw), "executable": False}
            for name, raw in files.items()
        },
    }


def source_archive(root, *, change=None, installation_owner="direct", revision=1):
    files = {
        "python.zip": b"python",
        "pylock.toml": b"lock",
        "windows-starter.zip": b"starter",
        "native/Branespace.exe": b"desktop",
        "native/BranespaceService.exe": b"service",
        "native/BranespaceInstaller.exe": b"installer",
        "wheels/core.whl": b"core",
    }
    if installation_owner == "chocolatey":
        files[inputs.NUGET_INPUT] = b"fixed verifier"
    record = {
        "qualified": False,
        "installation_owner": installation_owner,
        "revision": revision,
        "core_commit": COMMIT,
        "plugins_commit": "b" * 40,
        "starter_sha256": sha(b"starter"),
        "core_wheel": "core.whl",
        "files": {name: sha(raw) for name, raw in files.items()},
    }
    if change:
        change(files, record)
    archive = root / "inputs.zip"
    with zipfile.ZipFile(archive, "x") as bundle:
        for name, raw in files.items():
            bundle.writestr(name, raw)
        bundle.writestr("inputs.json", json.dumps(record))
    return archive, inputs.digest(archive), files, record


def desktop_inputs(**digests):
    return {
        "schema_id": "branespace.desktop_release_inputs.v1",
        "schema_version": 1,
        "release": {"product": "branespace", "version": "1.0.0"},
        "source_pins": {"core": {"repository_id": "branespace", "commit": COMMIT}},
        "artifacts": {role: {"sha256": "sha256:" + digest} for role, digest in digests.items()},
        "observed_host": {
            "architecture": "x86_64",
            "operating_system": "windows",
            "operating_system_version": "10.0.26100",
            "windows_kind": "server",
            "python_implementation": "CPython",
            "python_version": "3.14.8",
            "libc_family": "",
            "libc_version": "",
            "systemd_version": 0,
        },
    }


def release_arguments(root, *, change=None):
    source, digest, files, _ = source_archive(root, change=change)
    core = desktop_inputs(
        core_wheel=sha(files["wheels/core.whl"]),
        dependency_lock=sha(files["pylock.toml"]),
        runtime_preparation=sha(b"runtime"),
        starter_inventory=sha(b"starter"),
    )
    desktop = root / "desktop-inputs.json"
    desktop.write_text(json.dumps(core))
    build = root / "shell"
    build.mkdir()
    receipt = build / "disposable-build-receipt.json"
    receipt.write_bytes(b"receipt")
    report = {
        "qualified": False,
        "passed": True,
        "release_published": False,
        "source_commit": COMMIT,
        "receipt_sha256": inputs.digest(receipt),
    }
    (build / "result.json").write_text(json.dumps(report))
    return dict(
        shell_output=build,
        desktop_inputs=desktop,
        desktop_inputs_sha256=inputs.digest(desktop),
        source_archive=source,
        source_sha256=digest,
        core_commit=COMMIT,
    )
