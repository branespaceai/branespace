"""Exercise an explicitly supplied, disposable, signed two-revision EL10 repository.

Run as root in the sealed CentOS test instance only. The product hook, DNF,
RPM, first-install registration, native coordinator and removal guard are real.
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path("/var/lib/branespace-dnf4-rehearsal")
APP = Path("/opt/branespace")
PENDING = Path("/opt/.branespace.branespace-update-pending")
HELPER = "branespace-dnf4-transaction"
KEY = Path("/etc/pki/rpm-gpg/branespace-application.asc")


def run(command, *, ok=True):
    result = subprocess.run(command, text=True, capture_output=True, timeout=180)
    if (result.returncode == 0) != ok:
        raise RuntimeError(
            f"{command} returned {result.returncode}\n{result.stdout}\n{result.stderr}"
        )
    return (result.stdout + result.stderr).strip()


def dnf(*args, ok=True):
    return run(
        (
            "/usr/bin/dnf-3",
            "-y",
            "--refresh",
            "--setopt=install_weak_deps=0",
            f"--setopt=reposdir={ROOT}/repos",
            f"--setopt=cachedir={ROOT}/cache",
            *args,
        ),
        ok=ok,
    )


def version(name):
    return run(("/usr/bin/rpm", "-q", "--qf", "%{VERSION}-%{RELEASE}", name))


def receipts():
    return {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in Path("/opt").glob(".branespace.branespace-update-completed-*")
    }


def change_registration(before, after):
    uid = 65534
    registration = "ai.branespace.desktop." + "a" * 24

    def record(state):
        if not state:
            return b""
        return (
            f"branespace.package_consumer.v1\n{uid}\n{registration}\n"
            f"00000000-0000-0000-0000-000000000001\n{'b' * 64}\n{'c' * 64}\n{state}\n"
        ).encode()

    previous, new = record(before), record(after)
    result = subprocess.run(
        (
            str(APP / "bin/branespace"),
            "--branespace-package-consumers",
            "change",
            str(len(previous)),
            str(len(new)),
        ),
        input=previous + new,
        capture_output=True,
        check=True,
        timeout=10,
        user=uid,
        group=uid,
        extra_groups=(),
    )
    assert result.stdout == b"1\n"


def select_repo(revision):
    (ROOT / "repos/branespace.repo").write_text(
        "[branespace-production]\nname=Disposable signed coordination fixture\n"
        f"baseurl=file://{ROOT}/r{revision}\n"
        f"gpgkey={KEY.as_uri()}\ngpgcheck=1\nrepo_gpgcheck=1\nsslverify=1\nskip_if_unavailable=0\n"
        "metadata_expire=0\nincludepkgs=branespace,branespace-dnf4-transaction\n"
    )
    if (ROOT / "vendor/repodata/repomd.xml").exists():
        (ROOT / "repos/centos-offline.repo").write_text(
            "[centos-offline]\nname=Disposable cache of CentOS vendor dependencies\n"
            f"baseurl=file://{ROOT}/vendor\ngpgcheck=1\nrepo_gpgcheck=0\n"
            "gpgkey=file:///etc/pki/rpm-gpg/RPM-GPG-KEY-centosofficial-SHA256\n"
            "excludepkgs=branespace*\nmetadata_expire=0\n"
        )


def rehearse(variant):
    if (
        os.getuid()
        or not (ROOT / "disposable-fixture").is_file()
        or APP.exists()
        or KEY.exists()
        or PENDING.exists()
    ):
        raise RuntimeError("A new root-owned disposable CentOS fixture is required")
    manifest = json.loads((ROOT / "manifest.json").read_text())
    for entry, digest in manifest["signed_file_sha256"].items():
        path = (ROOT / entry).resolve(strict=True)
        assert path.is_relative_to(ROOT) and hashlib.sha256(path.read_bytes()).hexdigest() == digest
    (ROOT / "repos").mkdir()
    shutil.copyfile(ROOT / "branespace-application.asc", KEY)
    select_repo(1)
    dnf("install", "branespace")
    assert version("branespace") == version(HELPER) == "0.1.0-1"
    files = {Path(p) for p in run(("/usr/bin/rpm", "-ql", HELPER)).splitlines()}
    assert len(files) == 5 and sum(p.suffix == ".pyc" for p in files) == 3
    print("Installed exact application/helper from the first signed repository", flush=True)
    change_registration(None, "preparing")
    pending_owner = next(Path("/opt/.branespace.branespace-consumers").iterdir())
    original_owner = pending_owner.read_bytes()
    dnf("remove", "branespace", ok=False)
    assert pending_owner.read_bytes() == original_owner and version("branespace") == "0.1.0-1"
    assert not PENDING.exists()
    change_registration("preparing", "retiring")
    change_registration("retiring", None)
    print(
        "Unsettled ordinary UID prevented native removal before RPM; the owner cleared its own registration",
        flush=True,
    )
    select_repo(2)
    before = receipts()
    denied = dnf(
        "--setopt=branespace-production.repo_gpgcheck=0", "upgrade", "branespace", ok=False
    )
    assert "signed repository" in denied and receipts() == before and not PENDING.exists()
    assert version("branespace") == version(HELPER) == "0.1.0-1"
    print(
        "Disabling repository signature checks refused update before owner settlement", flush=True
    )
    if variant == "reviewed":
        target = next((ROOT / "r2").glob("branespace-0.1.0-2.*.rpm"))
        offered = ROOT / "r2-compatibility.json"
        selection = APP / "distribution.json"
        original_selection = selection.read_bytes()

        def reviewed(ok):
            return run(
                (
                    str(APP / "bin/branespace"),
                    "--branespace-reviewed-update",
                    "dnf",
                    "0.1.0-2",
                    hashlib.sha256(target.read_bytes()).hexdigest(),
                    hashlib.sha256(offered.read_bytes()).hexdigest(),
                    hashlib.sha256(selection.read_bytes()).hexdigest(),
                    "2147483647",
                    "1",
                    "v1",
                ),
                ok=ok,
            )

        config = Path("/etc/dnf/dnf.conf")
        original = config.read_bytes()
        try:
            config.write_text(
                f"[main]\nreposdir={ROOT}/repos\ncachedir={ROOT}/cache\ninstall_weak_deps=0\n"
            )
            for invalid in (
                original_selection.replace(b"centos/10", b"rhel/10"),
                b'{"linux_distribution":"centos/10",' + original_selection.lstrip()[1:],
            ):
                selection.write_bytes(invalid)
                assert "Unsupported Branespace package distribution" in reviewed(False)
                assert version("branespace") == "0.1.0-1" and receipts() == before
            selection.write_bytes(original_selection)
            output = reviewed(True)
        finally:
            config.write_bytes(original)
            if version("branespace") == "0.1.0-1":
                selection.write_bytes(original_selection)
        assert "selected Branespace release is installed" in output
    else:
        dnf("upgrade", "branespace")
    assert (
        version("branespace") == version(HELPER) == "0.1.0-2" and len(receipts()) == len(before) + 1
    )
    assert not PENDING.exists()
    print("Normal update completed the bound native transaction", flush=True)
    dnf("reinstall", "branespace")
    assert len(receipts()) == len(before) + 2 and not PENDING.exists()
    cache_before = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    dnf("history", "list")
    assert {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files} == cache_before
    print(
        "Signed helper SHA-256 after ordinary DNF: " + json.dumps(cache_before, sort_keys=True),
        flush=True,
    )
    print(
        "Healthy reinstall obtained one new receipt; ordinary DNF preserved all five helper files",
        flush=True,
    )
    if variant == "remaining-file":
        retained = APP / "test-owned-leftover"
        retained.write_text("owned by this disposable test\n")
        before_remove = receipts()
        dnf("remove", "branespace", ok=False)
        assert PENDING.is_file() and retained.exists()
        assert version(HELPER) == "0.1.0-2"
        run(("/usr/bin/rpm", "-q", "branespace"), ok=False)
        old = PENDING.read_bytes()
        dnf("remove", HELPER, ok=False)
        dnf("history", "list")
        assert PENDING.read_bytes() == old and receipts() == before_remove and retained.exists()
        retained.unlink()
        APP.rmdir()
        repair = "/var/lib/branespace/package-removal-recovery/BranespacePackageGuard"
        run((repair, "--branespace-finish-package-removal"))
        assert len(receipts()) == len(before_remove) + 1 and not PENDING.exists()
        print(
            "Incomplete removal retained the hook and hold until explicit native repair", flush=True
        )
    else:
        dnf("remove", "branespace")
    assert not APP.exists() and not PENDING.exists() and version(HELPER) == "0.1.0-2"
    run(("/usr/bin/rpm", "-q", "branespace"), ok=False)
    dnf("remove", HELPER)
    run(("/usr/bin/rpm", "-q", HELPER), ok=False)
    assert all(not p.exists() for p in files)
    print(
        "Application settled; optional helper removal erased every signed hook, cache and native file",
        flush=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", choices=("normal", "remaining-file", "reviewed"))
    rehearse(parser.parse_args().variant)
