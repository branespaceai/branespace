"""Native APT/DNF update/removal with a running systemd-managed Core/Shell.

Run only in a disposable Debian or Fedora container with systemd as PID 1, UID 10001's
login/user manager, the source at /core and writable /fixture output. Requires
Python 3.14 with Core dependencies, native build tools, the selected package manager and Git templates.
The container needs its own writable cgroup namespace and native proc inspection;
it must have no host mounts, credentials or external network.

Application release admission and the source runtime are explicit test seams.
The package signature, native hooks, selected SQLite store and systemd are real.
"""

import base64
import json
import os
import shlex
import shutil
import subprocess
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
if (
    sys.platform != "linux"
    or os.getuid() != 0
    or not Path("/.dockerenv").is_file()
    or os.environ.get("BRANESPACE_DISPOSABLE_SYSTEMD_PACKAGE_TEST") != "1"
):
    raise SystemExit("Use the explicit disposable systemd package runner.")

from tests.system.package_lifecycle.fixtures import NativePackageFixture
from tests.system.package_managers.test_apt_installed import AptInstalledTransactionTests
from tests.system.package_managers.test_dnf_installed import DnfInstalledTransactionTests
from tests.unit.release.web_shell_delivery.test_native_custody_restart import (
    NativeCustodyRestartTests,
)


class ServiceScenario:
    def setUp(self):
        NativePackageFixture.setUp(self)
        for name in ("runtime/bin", "release", "plugins"):
            (self.application / name).mkdir(parents=True)
        wrapper = self.application / "runtime/bin/python3.14"
        wrapper.write_text(
            f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -I -B -c '"
            'import sys;sys.path.insert(0,"/core");'
            "from tests.system.package_managers.service_probe import entry;"
            "entry(sys.argv[1],sys.argv[2:])"
            '\' "$0" "$@"\n'
        )
        wrapper.chmod(0o755)
        (self.application / "version").write_text("1")
        self.candidate = self.root / "candidate"
        shutil.copytree(self.application, self.candidate)
        (self.candidate / "version").write_text("2")
        release = NativeCustodyRestartTests.prepare_release(self)
        Path("/fixture/release.json").write_text(
            json.dumps(
                {
                    "manifest": release.manifest,
                    "payloads": {
                        key: base64.b64encode(value).decode()
                        for key, value in release.archive_payloads.items()
                    },
                }
            )
        )

    def owner(self, operation):
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                "import sys;sys.path.insert(0,'/core');"
                "from tests.system.package_managers.service_probe import owner;"
                "owner(sys.argv[1])",
                operation,
            ],
            preexec_fn=self.as_user(10001),
            env={"HOME": "/brane-second-user", "PATH": "/usr/bin:/bin"},
            capture_output=True,
            text=True,
            timeout=65,
        )
        if result.returncode:
            raise AssertionError((operation, result.returncode, result.stdout, result.stderr))
        return json.loads(result.stdout) if result.stdout else None


class AptScenario(ServiceScenario, AptInstalledTransactionTests):
    def setUp(self):
        super().setUp()
        self.workspace = self.root / "apt"
        self.workspace.mkdir(mode=0o755)
        self.log = self.workspace / "native.log"
        self.log.touch()
        self.arch = subprocess.check_output(["dpkg", "--print-architecture"], text=True).strip()
        self.sources = self.workspace / "sources.list"
        self.sources.touch()
        for name in ("sources.d", "lists", "cache"):
            (self.workspace / name).mkdir()
        self.config = self.workspace / "apt.conf"
        self.config.write_text(
            f'Dir::Etc::sourcelist "{self.sources}";\n'
            f'Dir::Etc::sourceparts "{self.workspace}/sources.d";\n'
            f'Dir::State::lists "{self.workspace}/lists";\n'
            f'Dir::Cache "{self.workspace}/cache";\n'
            'Dir::Cache::pkgcache "";\nDir::Cache::srcpkgcache "";\n'
            'Acquire::Languages "none";\nAPT::Update::Error-Mode "any";\n'
            "#clear DPkg::Options;\n"
        )
        self.apt = ("apt-get", "-c", str(self.config), "-y")

    def prepare_transaction(self):
        super().prepare_transaction()
        return self.apt, "branespace-rd=2"


class DnfScenario(ServiceScenario, DnfInstalledTransactionTests):
    pass


if sys.argv[1:] not in (["apt"], ["dnf"]):
    raise SystemExit("Choose exactly one native package manager: apt or dnf.")
manager = sys.argv[1]
Scenario = AptScenario if manager == "apt" else DnfScenario


os.umask(0o022)
case = Scenario()
report = {"qualified": False, "manager": manager, "checks": []}
out = Path("/fixture/result.json")


def record(name, **facts):
    report["checks"].append({"check": name, **facts})
    out.write_text(json.dumps(report, indent=2))
    print(name, flush=True)


try:
    # Regression: APT's callback must still run after its installed hook is gone.
    assert os.statvfs("/run").f_flag & os.ST_NOEXEC, "This rehearsal requires noexec /run"
    Scenario.setUpClass()
    case.setUp()
    command, candidate = case.prepare_transaction()
    before = case.owner("prepare")
    record("running-native-service", **before)
    case.run_command(*command, "install", candidate)
    after = case.owner("verify")
    for field in ("supervisor_pid", "origin", "installation", "control"):
        assert after[field] == before[field], (field, before, after)
    for role, pid in before["children"].items():
        assert after["children"][role] != pid and not Path(f"/proc/{pid}").exists()
    assert not case.pending.exists()
    record(f"signed-{manager}-update-completed", **after)
    restarted = case.owner("restart")
    assert (
        restarted["supervisor_pid"] != before["supervisor_pid"]
        and restarted["origin"] == before["origin"]
        and restarted["installation"] == before["installation"]
    )
    for role, pid in after["children"].items():
        assert restarted["children"][role] != pid and not Path(f"/proc/{pid}").exists()
    record("updated-native-service-restarted", **restarted)
    case.run_command(*command, "remove", "branespace-rd")
    removed = case.owner("removed")
    assert not case.pending.exists()
    for pid in [restarted["supervisor_pid"], *restarted["children"].values()]:
        assert not Path(f"/proc/{pid}").exists()
    assert not case.application.exists()
    record("running-package-removal-retains-data", **removed)
    report["outcome"] = "passed"
except BaseException as error:
    traceback.print_exc()
    report.update(outcome="failed", error=repr(error))
finally:
    for source, name in (
        (getattr(case, "log", None), "native.log"),
        (Path("/brane-second-user/running-service-fixture.log"), "service.log"),
        (Path("/brane-second-user/core-startup-fixture.log"), "core.log"),
    ):
        if source and source.exists():
            shutil.copyfile(source, Path("/fixture") / name)
    try:
        case.owner("cleanup")
    except Exception as error:
        report.update(outcome="failed", cleanup_error=repr(error))
    if not case.doCleanups():
        report.update(outcome="failed", cleanup_error="Fixture cleanups failed")
    Scenario.doClassCleanups()
    out.write_text(json.dumps(report, indent=2))
    print(json.dumps(report), flush=True)
raise SystemExit(report.get("outcome") != "passed")
