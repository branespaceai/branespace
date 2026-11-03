"""Probe actual Homebrew lifecycle hooks in a disposable, isolated prefix.

No Branespace instance, application release, service or public tap is used.
The legacy bridge is an experiment with a deprecated API, not a shipped recipe.
"""

import argparse
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import time
from pathlib import Path

from tools.web_shell.homebrew.experiments.fixture import publish


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


class Probe:
    def __init__(self, root):
        self.root = root
        self.prefix = root / "prefix"
        self.commands = []
        self.observations = []
        self.deadline = time.monotonic() + 480
        self.env = {
            key: os.environ[key]
            for key in ("HOME", "USER", "LOGNAME", "TMPDIR")
            if key in os.environ
        }
        self.env.update(
            PATH="/usr/bin:/bin:/usr/sbin:/sbin",
            LANG="en_US.UTF-8",
            HOMEBREW_CACHE=str(root / "cache"),
            HOMEBREW_LOGS=str(root / "logs"),
            HOMEBREW_TEMP=str(root / "temp"),
            HOMEBREW_XDG_CONFIG_HOME=str(root / "config"),
            HOMEBREW_NO_AUTO_UPDATE="1",
            HOMEBREW_NO_ANALYTICS="1",
            HOMEBREW_NO_INSTALL_CLEANUP="1",
            HOMEBREW_NO_INSTALL_FROM_API="1",
            HOMEBREW_NO_ENV_HINTS="1",
            HOMEBREW_NO_SUDO="1",
            HOMEBREW_NO_BOOTSNAP="1",
            HOMEBREW_CASK_OPTS="--appdir=" + str(root / "applications"),
        )

    def run(self, label, arguments, *, success=True):
        """Bound each process group and preserve diagnostics on every failure."""
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Homebrew R&D probe exceeded eight minutes")
        print(label, flush=True)
        write_json(self.root / "progress.json", {"stage": label, "release_qualified": False})
        log = self.root / "results" / f"{label}.log"
        with log.open("xb") as output:
            process = subprocess.Popen(
                [str(self.prefix / "bin/brew"), *arguments],
                cwd=self.root,
                env=self.env,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            try:
                code = process.wait(timeout=min(90, remaining))
            except BaseException:
                # These are inert owned fixtures, never a live application.
                # Kill the whole group before reaping its leader; waiting for
                # the shell first could leave a TERM-resistant child behind.
                if process.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=5)
                raise
        self.commands.append({"label": label, "arguments": arguments, "exit_code": code})
        write_json(self.root / "commands.json", self.commands)
        if (code == 0) != success:
            raise AssertionError(
                f"Unexpected result for {label}: {code}\n{log.read_text()[-4000:]}"
            )
        return log.read_text()

    def prepare(self, source):
        # brew sources this global file before selecting its private user config.
        # Do not let ambient options redirect this disposable manager's writes.
        if Path("/etc/homebrew/brew.env").exists():
            raise ValueError("Disposable probe requires no global /etc/homebrew/brew.env")
        commit = subprocess.check_output(
            ["/usr/bin/git", "-C", str(source), "rev-parse", "HEAD"], text=True, timeout=10
        ).strip()
        if not re.fullmatch("[0-9a-f]{40}", commit) or subprocess.check_output(
            ["/usr/bin/git", "-C", str(source), "status", "--porcelain"], timeout=10
        ):
            raise ValueError("Supply an unchanged Homebrew checkout")
        raw = subprocess.check_output(
            ["/usr/bin/git", "-C", str(source), "archive", "--format=tar", commit], timeout=60
        )
        self.prefix.mkdir(mode=0o700)
        with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
            archive.extractall(self.prefix, filter="data")
        ruby = source / "Library/Homebrew/vendor/portable-ruby"
        version = (ruby / "current").readlink()
        if version.is_absolute() or len(version.parts) != 1 or version.name in {".", ".."}:
            raise ValueError("Unsupported portable Ruby input")
        target = self.prefix / "Library/Homebrew/vendor/portable-ruby"
        shutil.copytree(ruby / version, target / version, symlinks=True)
        (target / "current").symlink_to(version)
        for directory in (
            "cache",
            "logs",
            "temp",
            "config",
            "applications",
            "control",
            "results",
            "inputs",
        ):
            (self.root / directory).mkdir(mode=0o700)
        for tap_name, directory in (
            ("branespace-rnd/homebrew-fixtures", "Casks"),
            ("homebrew/homebrew-core", "Formula"),
        ):
            tap = self.prefix / "Library/Taps" / tap_name
            (tap / directory).mkdir(parents=True)
            subprocess.run(["/usr/bin/git", "init", "-q", str(tap)], check=True, timeout=10)
        # The empty local core tap prevents an incidental fetch of public taps.
        observed_prefix = self.run("prefix", ["--prefix"]).strip()
        if observed_prefix != str(self.prefix):
            raise AssertionError("Fixture manager selected a different prefix")
        self.run("version", ["--version"])
        write_json(
            self.root / "capture.json",
            {
                "homebrew_commit": commit,
                "source_archive_sha256": hashlib.sha256(raw).hexdigest(),
                "portable_ruby": str(version),
                "release_qualified": False,
                "scope": "inert vendor scripts and cask receipts, no Core or native update guard",
            },
        )

    def state(self, case):
        control = self.root / "control" / case
        token = "branespace-lifecycle-rnd-" + case
        metadata = self.prefix / "Caskroom" / token / ".metadata"
        retained = self.root / "results" / f"{case}-metadata.json"
        entries = {
            str(path.relative_to(metadata)): path.read_text()
            for pattern in ("*.json", "*.rb")
            for path in metadata.rglob(pattern)
        }
        if entries:
            write_json(retained, entries)
        return {
            "application": (control / "application").read_text().strip()
            if (control / "application").exists()
            else None,
            "pending": (control / "pending").exists(),
            "trace": (control / "trace").read_text().splitlines(),
            "effects": (control / "effects").read_text().splitlines(),
            "metadata_present": metadata.exists(),
            "installed_recipe_files": sorted(
                name for name in entries if Path(name).name in {f"{token}.rb", f"{token}.json"}
            ),
        }

    def record(self, case, observation, state):
        self.observations.append({"case": case, "observation": observation, "state": state})
        write_json(self.root / "observations.json", self.observations)

    def command(self, case, label, operation, *, success=True):
        return self.run(
            f"{case}-{label}",
            [operation, "--cask", "branespace-rnd/fixtures/branespace-lifecycle-rnd-" + case],
            success=success,
        )

    def mode(self, case, mode):
        (self.root / "control" / case / "mode").write_text(mode)

    def baselines(self):
        for case in ("plain", "custom"):
            publish(self.root, case, 1, profile=case)
            self.command(case, "install", "install")
            self.state(case)
            publish(self.root, case, 2, profile=case)
            self.command(case, "upgrade", "upgrade")
            self.command(case, "uninstall", "uninstall")
            state = self.state(case)
            if case == "plain":
                assert state["trace"] == [
                    "install 1 missing",
                    "remove 1 1",
                    "install 2 missing",
                    "remove 2 2",
                ]
                assert state["application"] is None
                self.record(
                    case, "stock uninstall runs during upgrade before the new installer", state
                )
            else:
                assert state["trace"] == ["install 1 missing", "install 2 1"]
                assert state["application"] == "2" and not state["metadata_present"]
                self.record(case, "custom Installer removal method is lost in JSON receipt", state)

    def bridge(self):
        case = "bridge"
        publish(self.root, case, 1, profile="bridge")
        self.command(case, "install", "install")
        self.state(case)
        publish(self.root, case, 2, profile="bridge")
        self.mode(case, "busy")
        self.command(case, "busy-upgrade", "upgrade", success=False)
        state = self.state(case)
        assert state["application"] == "1" and state["metadata_present"]
        assert state["effects"] == ["installed 1"]
        assert state["trace"] == ["install 1 missing", "install 2 1", "install 1 1"]
        self.record(case, "busy upgrade leaves application intact; old installer is rerun", state)
        self.mode(case, "normal")
        self.command(case, "idle-upgrade", "upgrade")
        self.command(case, "reinstall", "reinstall")
        state = self.state(case)
        assert state["application"] == "2"
        assert state["effects"] == ["installed 1", "installed 2"]
        assert not any(row.startswith("remove ") for row in state["trace"])
        self.record(case, "upgrade and same-version reinstall avoid premature removal", state)
        self.mode(case, "busy")
        self.command(case, "busy-uninstall", "uninstall", success=False)
        state = self.state(case)
        assert state["application"] == "2" and state["metadata_present"]
        assert state["effects"] == ["installed 1", "installed 2"]
        self.record(case, "failed uninstall retains application and manager receipt", state)
        self.mode(case, "normal")
        self.command(case, "idle-uninstall", "uninstall")
        state = self.state(case)
        assert state["application"] == "2" and not state["metadata_present"]
        assert state["effects"] == ["installed 1", "installed 2"]
        log = (self.root / "results" / "bridge-idle-uninstall.log").read_text()
        assert "Skipping loading untrusted Cask" in log
        self.record(
            case, "retry after failed uninstall loses handler when cask trust was revoked", state
        )

    def trusted(self):
        # This is a separate observation, not a weakening of the negative result:
        # default individual-cask trust and explicit tap trust differ on removal.
        case = "trusted"
        self.run("trust-fixture-tap", ["trust", "--tap", "branespace-rnd/fixtures"])
        publish(self.root, case, 1, profile="bridge")
        self.command(case, "install", "install")
        publish(self.root, case, 2, profile="bridge")
        self.command(case, "upgrade", "upgrade")
        self.mode(case, "busy")
        self.command(case, "busy-uninstall", "uninstall", success=False)
        self.run(
            "trusted-busy-force-uninstall",
            [
                "uninstall",
                "--cask",
                "--force",
                "branespace-rnd/fixtures/branespace-lifecycle-rnd-trusted",
            ],
            success=False,
        )
        state = self.state(case)
        assert state["application"] == "2" and state["metadata_present"]
        assert state["effects"] == ["installed 1", "installed 2"]
        self.record(case, "tap trust retains removal guard after refusal, including --force", state)
        self.mode(case, "normal")
        self.command(case, "idle-uninstall", "uninstall")
        state = self.state(case)
        assert state["application"] is None and not state["metadata_present"]
        assert state["effects"] == ["installed 1", "installed 2", "removed 2"]
        self.record(case, "trusted-tap retry completes the vendor uninstall", state)

    def uncertain(self):
        case = "uncertain"
        publish(self.root, case, 1, profile="bridge")
        self.command(case, "install", "install")
        publish(self.root, case, 2, profile="bridge")
        self.mode(case, "uncertain")
        self.command(case, "interrupted-upgrade", "upgrade", success=False)
        state = self.state(case)
        assert state["application"] == "2" and state["pending"]
        assert state["effects"] == ["installed 1", "installed 2"]
        assert state["trace"][-1] == "install 1 2"
        self.record(case, "old installer is invoked even after new vendor bytes changed", state)
        assert not state["installed_recipe_files"]
        self.mode(case, "normal")
        upgrade_log = self.command(case, "repeated-upgrade", "upgrade", success=False)
        uninstall_log = self.command(case, "pending-uninstall", "uninstall", success=False)
        assert "is not installed" in upgrade_log and "is not installed" in uninstall_log
        assert self.state(case)["trace"] == state["trace"]
        self.record(
            case,
            "failed rollback loses installed receipt; later commands never reach vendor",
            self.state(case),
        )
        self.command(case, "fresh-install-with-pending", "install", success=False)
        state = self.state(case)
        assert state["application"] == "2" and state["pending"]
        assert state["effects"] == ["installed 1", "installed 2"]
        assert state["trace"][-1] == "install 2 2"
        self.record(
            case,
            "fresh install reaches vendor but fixture hold refuses to repeat replacement",
            state,
        )

    def execute(self, source, *, case="all"):
        self.prepare(source)
        if case == "all":
            self.baselines()
            self.bridge()
            self.trusted()
        else:
            self.run("trust-fixture-tap", ["trust", "--tap", "branespace-rnd/fixtures"])
        self.uncertain()
        logs = "\n".join(path.read_text() for path in (self.root / "results").glob("*.log"))
        assert "uninstall_preflight` is deprecated" in logs
        write_json(
            self.root / "result.json",
            {
                "status": "observed",
                "case": case,
                "observations": len(self.observations),
                "release_qualified": False,
                "adopted_product_integration": False,
                "limitation": "bridge requires deprecated Ruby flights and an internal artifact method",
                "individual_cask_trust": "failed uninstall revokes trust; retry loses vendor removal",
                "scope": "manager ordering only; simulated busy work and uncertainty, no Core instance",
            },
        )
        # Only remove this newly created manager copy/cache, after preserving receipts.
        shutil.rmtree(self.prefix)
        shutil.rmtree(self.root / "cache")
        write_json(self.root / "cleanup.json", {"private_prefix_removed": not self.prefix.exists()})
        print("Homebrew lifecycle observations captured; product adoption remains open", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--homebrew-source", default=Path("/opt/homebrew"), type=Path)
    parser.add_argument("--case", choices=("all", "uncertain"), default="all")
    args = parser.parse_args()
    if sys.platform != "darwin" or os.geteuid() == 0:
        parser.error("This disposable Homebrew probe requires an ordinary macOS account")
    root = args.workspace.absolute()
    if root.parent.resolve() != Path("/private/tmp") or root.exists() or root.is_symlink():
        parser.error("Supply a new direct child of /private/tmp")
    root.mkdir(mode=0o700)
    try:
        Probe(root).execute(args.homebrew_source.resolve(strict=True), case=args.case)
    except BaseException as error:
        write_json(
            root / "failure.json",
            {"exception": type(error).__name__, "detail": str(error)[-4000:]},
        )
        raise


if __name__ == "__main__":
    main()
