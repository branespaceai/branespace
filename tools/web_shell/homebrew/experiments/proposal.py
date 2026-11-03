"""Exercise an experimental Homebrew compatibility patch in a private copy.

This does not adopt patched Homebrew as a supported product dependency. It uses
inert vendor scripts, never a Branespace instance or native package coordinator.
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from tools.web_shell.homebrew.experiments.fixture import publish
from tools.web_shell.homebrew.experiments.rehearse import Probe, write_json


class ProposalProbe(Probe):
    def execute(self, source, patch):
        self.prepare(source)
        retained_patch = self.root / "inputs/lifecycle-proposal.patch"
        shutil.copyfile(patch, retained_patch)
        for options in (("--check",), ()):
            subprocess.run(
                ["/usr/bin/git", "apply", "--whitespace=error", *options, str(retained_patch)],
                cwd=self.prefix,
                env=self.env,
                check=True,
                timeout=15,
            )
        capture = json.loads((self.root / "capture.json").read_text())
        capture["experimental_patch_sha256"] = hashlib.sha256(
            retained_patch.read_bytes()
        ).hexdigest()
        write_json(self.root / "capture.json", capture)

        case = "proposal"
        publish(self.root, case, 1, profile="proposal")
        self.command(case, "install", "install")
        publish(self.root, case, 2, profile="proposal")
        self.mode(case, "busy")
        self.command(case, "busy-upgrade", "upgrade", success=False)
        state = self.state(case)
        assert state["application"] == "1" and state["metadata_present"]
        assert state["effects"] == ["installed 1"]
        assert state["trace"] == ["install 1 missing", "install 2 1"]
        self.record(case, "busy upgrade preserves old bytes and installed receipt", state)

        self.mode(case, "normal")
        self.command(case, "idle-upgrade", "upgrade")
        self.command(case, "reinstall", "reinstall")
        state = self.state(case)
        assert state["application"] == "2" and not state["pending"]
        assert state["effects"] == ["installed 1", "installed 2"]
        assert not any(row.startswith("remove ") for row in state["trace"])
        assert any(name.endswith(".json") for name in state["installed_recipe_files"])
        self.record(case, "JSON receipt retains vendor-script upgrade and reinstall opt-out", state)

        self.mode(case, "busy")
        self.command(case, "busy-uninstall", "uninstall", success=False)
        self.run(
            "proposal-busy-force-uninstall",
            [
                "uninstall",
                "--cask",
                "--force",
                "branespace-rnd/fixtures/branespace-lifecycle-rnd-proposal",
            ],
            success=False,
        )
        state = self.state(case)
        assert state["application"] == "2" and state["metadata_present"]
        assert state["effects"] == ["installed 1", "installed 2"]
        assert state["trace"][-2:] == ["remove 2 2", "remove 2 2"]
        self.record(case, "JSON receipt retains the vendor handler across repeated refusal", state)

        self.mode(case, "normal")
        self.command(case, "idle-uninstall", "uninstall")
        state = self.state(case)
        assert state["application"] is None and not state["metadata_present"]
        assert state["effects"] == ["installed 1", "installed 2", "removed 2"]
        self.record(case, "explicit retry reaches vendor and completes removal", state)

        self.uncertain()
        logs = "\n".join(path.read_text() for path in (self.root / "results").glob("*.log"))
        assert "uninstall_preflight` is deprecated" not in logs
        assert "Unknown arguments" not in logs
        assert "Skipping loading untrusted Cask" not in logs
        write_json(
            self.root / "result.json",
            {
                "status": "observed",
                "observations": len(self.observations),
                "release_qualified": False,
                "adopted_product_integration": False,
                "scope": "inert vendor scripts and actual Homebrew receipts, no Core instance",
                "limitation": "unmerged Homebrew prototype; native installer integration remains unproven",
            },
        )
        shutil.rmtree(self.prefix)
        shutil.rmtree(self.root / "cache")
        write_json(self.root / "cleanup.json", {"private_prefix_removed": not self.prefix.exists()})
        print(
            "Experimental Homebrew observations captured; product integration remains open",
            flush=True,
        )

    def uncertain(self):
        case = "proposal-uncertain"
        publish(self.root, case, 1, profile="proposal")
        self.command(case, "install", "install")
        publish(self.root, case, 2, profile="proposal")
        self.mode(case, "uncertain")
        self.command(case, "interrupted-upgrade", "upgrade", success=False)
        state = self.state(case)
        assert state["application"] == "2" and state["pending"] and state["metadata_present"]
        assert state["effects"] == ["installed 1", "installed 2"]
        assert state["trace"] == ["install 1 missing", "install 2 1"]
        assert state["installed_recipe_files"]
        assert all(name.startswith("1.0/") for name in state["installed_recipe_files"])
        self.record(
            case, "JSON rollback retains the receipt without replaying the old installer", state
        )

        self.mode(case, "normal")
        self.command(case, "repeated-upgrade", "upgrade", success=False)
        self.command(case, "pending-uninstall", "uninstall", success=False)
        state = self.state(case)
        assert state["application"] == "2" and state["pending"] and state["metadata_present"]
        assert state["effects"] == ["installed 1", "installed 2"]
        assert state["trace"][-2:] == ["install 2 2", "remove 1 2"]
        self.record(
            case, "later commands reach the pending guard and refuse further effects", state
        )

        # This explicit fixture action stands in for separate owner recovery;
        # it is not evidence for the native recovery implementation.
        (self.root / "control" / case / "pending").unlink()
        self.command(case, "after-simulated-repair", "reinstall")
        state = self.state(case)
        assert state["application"] == "2" and not state["pending"]
        assert state["effects"] == ["installed 1", "installed 2"]
        assert state["installed_recipe_files"]
        assert all(name.startswith("2.0/") for name in state["installed_recipe_files"])
        self.record(
            case, "after simulated owner repair, reinstall records already-current bytes", state
        )
        self.command(case, "final-uninstall", "uninstall")
        state = self.state(case)
        assert state["application"] is None and not state["metadata_present"]
        self.record(case, "removal succeeds after receipt recovery", state)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--homebrew-source", required=True, type=Path)
    parser.add_argument("--patch", required=True, type=Path)
    args = parser.parse_args()
    if sys.platform != "darwin" or os.geteuid() == 0:
        parser.error("This inert probe requires an ordinary macOS account")
    root = args.workspace.absolute()
    if root.parent.resolve() != Path("/private/tmp") or root.exists() or root.is_symlink():
        parser.error("Supply a new direct child of /private/tmp")
    root.mkdir(mode=0o700)
    try:
        ProposalProbe(root).execute(
            args.homebrew_source.resolve(strict=True), args.patch.resolve(strict=True)
        )
    except BaseException as error:
        write_json(
            root / "failure.json", {"exception": type(error).__name__, "detail": str(error)[-4000:]}
        )
        raise


if __name__ == "__main__":
    main()
