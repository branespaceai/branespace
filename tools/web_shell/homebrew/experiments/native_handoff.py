"""Disposable native handoff rehearsal, never a real application/service install.

--prepare-only builds an unsigned R&D helper and retains reviewable inputs.
--run prompts through sudo in the user's terminal and uses a unique /private/tmp
root-owned fixture, with zero private consumers. Signing, real multi-user service
settlement and a production cask upgrade remain separate qualification scenarios.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.desktop.bundles import shared_fingerprint
from tests.unit.release.web_shell_delivery.posix.fixtures import NativeApplicationGuardFixture


class Build(NativeApplicationGuardFixture, unittest.TestCase):
    pass


def prepare(evidence):
    Build.setUpClass()
    try:
        helper = evidence / "BranespacePackageGuard"
        shutil.copyfile(Build.binary, helper)
        helper.chmod(0o500)
    finally:
        Build.doClassCleanups()
    manifest = {
        "schema": "branespace.homebrew_native_rnd.v1",
        "helper": str(helper),
        "sha256": hashlib.sha256(helper.read_bytes()).hexdigest(),
    }
    (evidence / "inputs.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


class Rehearsal:
    def __init__(self, evidence, manifest):
        self.evidence = evidence
        self.manifest = manifest
        self.root = Path("/private/tmp") / ("branespace-homebrew-native-fixture-" + str(uuid4()))
        self.app = self.root / "Branespace-rd.app"
        self.helper = self.root / "native" / "BranespacePackageGuard"
        self.results = []
        self.created = False

    def root_command(self, *arguments, expected=0, data=None):
        command = ["/usr/bin/sudo", "-n", "--", *map(str, arguments)]
        result = subprocess.run(command, input=data, capture_output=True, text=True, timeout=120)
        with (self.evidence / "commands.jsonl").open("a") as stream:
            stream.write(
                json.dumps(
                    {
                        "argv": command,
                        "exit_code": result.returncode,
                        "stdout": result.stdout,
                        "stderr": result.stderr,
                    }
                )
                + "\n"
            )
        if result.returncode != expected:
            diagnostic = (result.stderr or result.stdout).strip() or "No native diagnostic."
            raise RuntimeError(
                f"Native fixture command returned {result.returncode}; expected {expected}. "
                f"{diagnostic}\nSee {self.evidence / 'commands.jsonl'}."
            )
        return result

    def initialize(self):
        helper = Path(self.manifest["helper"])
        if hashlib.sha256(helper.read_bytes()).hexdigest() != self.manifest["sha256"]:
            raise RuntimeError("Prepared native helper changed.")
        self.root_command("/bin/mkdir", "-m", "755", self.root)
        self.created = True
        self.root_command("/bin/mkdir", "-m", "700", self.helper.parent)
        self.root_command("/usr/bin/install", "-m", "500", helper, self.helper)

    def candidate(self, version):
        coordinate = self.root / str(uuid4())
        payload = self.evidence / ("payload-" + str(uuid4()))
        binaries = payload / "Contents/MacOS"
        binaries.mkdir(parents=True)
        for name in ("Branespace", "BranespaceCLI"):
            shutil.copyfile(self.manifest["helper"], binaries / name)
            (binaries / name).chmod(0o755)
        (payload / "version.txt").write_text(version + "\n")
        self.root_command("/bin/mkdir", "-m", "755", coordinate)
        target = coordinate / "application"
        self.root_command("/usr/bin/ditto", payload, target)
        self.root_command("/usr/sbin/chown", "-RhP", "0:0", target)
        self.root_command("/bin/chmod", "-R", "u=rwX,go=rX", target)
        return target, shared_fingerprint(target)

    def temporary(self):
        return Path(tempfile.mkdtemp(prefix="brew-command-", dir=self.evidence))

    def apply(self, candidate, temporary, *, expected=0):
        path, digest = candidate
        return self.root_command(
            self.helper,
            "--branespace-homebrew-attach",
            self.app,
            path,
            digest,
            temporary,
            expected=expected,
        )

    def remove(self, candidate, temporary):
        path, digest = candidate
        self.root_command(
            self.helper, "--branespace-homebrew-detach", self.app, path, digest, temporary
        )
        if self.app.exists():
            raise AssertionError("Detached application still exists.")

    def manager(self, operation):
        """A separate ordinary-account parent gives each simulated Brew command a lifetime."""
        child = os.fork()
        if child == 0:
            try:
                operation()
            except BaseException:
                import traceback

                (self.evidence / "child-failure.txt").write_text(traceback.format_exc())
                os._exit(1)
            os._exit(0)
        _, status = os.waitpid(child, 0)
        if status != 0:
            raise RuntimeError(
                "Disposable manager failed; see child-failure.txt and commands.jsonl."
            )

    def marker(self):
        return self.root / ("." + self.app.name + ".branespace-update-pending")

    def unchanged(self, expected):
        if shared_fingerprint(self.app) != expected or self.marker().exists():
            raise AssertionError("Native completion did not leave the exact selected application.")

    def run(self):
        self.initialize()
        first = self.candidate("one")
        self.manager(lambda: self.apply(first, self.temporary()))
        self.unchanged(first[1])
        self.results.append("first installation")
        second = self.candidate("two")

        def upgrade():
            temporary = self.temporary()
            self.remove(self.candidate("one"), temporary)
            self.apply(second, temporary)

        self.manager(upgrade)
        self.unchanged(second[1])
        self.results.append("same-command upgrade")

        def reinstall():
            temporary = self.temporary()
            self.remove(self.candidate("two"), temporary)
            self.apply(self.candidate("two"), temporary)

        self.manager(reinstall)
        self.unchanged(second[1])
        self.results.append("same-version reinstall")

        # An exact root-owned binding left by a crash is preserved. Simulate only
        # this journal boundary, not a fabricated successful database receipt.
        third = self.candidate("three")
        old = self.candidate("two")
        checkpoint = self.root / ("." + self.app.name + ".branespace-homebrew") / old[0].parent.name

        def interrupted():
            temporary = self.temporary()
            self.remove(old, temporary)
            for name, contents in (
                ("candidate", str(third[0]) + "\n" + third[1] + "\n"),
                ("phase", "preparing\n"),
            ):
                source = self.evidence / ("interruption-" + name)
                source.write_text(contents)
                self.root_command("/usr/bin/install", "-m", "600", source, checkpoint / name)
            self.apply(old, temporary, expected=75)
            if self.app.exists():
                raise AssertionError("Rollback hook published old files across a bound handoff.")

        self.manager(interrupted)
        # Exercise the actual retained recovery entry, including its helper's
        # private holder, rather than recovering with the bootstrap executable.
        self.root_command("/bin/bash", checkpoint / "Finish update.command")
        self.unchanged(third[1])
        self.results.append("bound rollback refusal and retained recovery command")
        self.manager(lambda: self.remove(self.candidate("three"), self.temporary()))
        self.manager(lambda: self.apply(self.candidate("four"), self.temporary()))
        if (self.app / "version.txt").read_text() != "four\n" or self.marker().exists():
            raise AssertionError("Separate reinstall did not finish as a fresh installation.")
        self.results.append("separate uninstall and fresh install")

    def cleanup(self):
        if self.created:
            # Generated once here; never accept a cleanup path from a manifest.
            self.root_command("/bin/rm", "-rf", "--", self.root)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare-only", action="store_true")
    mode.add_argument("--run", action="store_true")
    parser.add_argument("--prepared", type=Path, help="Reuse a prior private inputs.json directory")
    args = parser.parse_args()
    if sys.platform != "darwin" or os.getuid() == 0:
        parser.error("Run from an ordinary macOS account.")
    evidence = args.prepared or Path(
        tempfile.mkdtemp(prefix="branespace-homebrew-native-evidence-", dir="/private/tmp")
    )
    evidence = evidence.resolve(strict=True)
    if args.run and any(
        (evidence / name).exists()
        for name in ("result.json", "commands.jsonl", "child-failure.txt")
    ):
        parser.error(
            "This rehearsal already ran. Prepare a new evidence directory; retain the previous failure."
        )
    if args.prepared:
        manifest = json.loads((evidence / "inputs.json").read_text())
        if (
            manifest["schema"] != "branespace.homebrew_native_rnd.v1"
            or Path(manifest["helper"]) != evidence / "BranespacePackageGuard"
        ):
            parser.error("Invalid prepared fixture coordinates.")
    else:
        manifest = prepare(evidence)
    if args.prepare_only:
        print(json.dumps({"status": "prepared, not rehearsed", "evidence": str(evidence)}))
        return 0
    subprocess.run(
        ["/usr/bin/sudo", "-v"], check=True
    )  # Standard terminal authentication; never collect a password.
    rehearsal = Rehearsal(evidence, manifest)
    result = {"mode": "R&D", "private_consumers": 0, "workspace": str(rehearsal.root)}
    try:
        rehearsal.run()
        rehearsal.cleanup()
        result.update(status="passed", observations=rehearsal.results)
    except BaseException:
        result.update(
            status="failed; root fixture retained for inspection", observations=rehearsal.results
        )
        raise
    finally:
        (evidence / "result.json").write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps({"evidence": str(evidence), **result}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
