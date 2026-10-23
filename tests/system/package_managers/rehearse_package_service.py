"""Native APT/DNF update/removal with a running systemd-managed Core/Shell.

Run only in a disposable Debian or Fedora container with systemd as PID 1, UID 10001's
login/user manager, the source at /core and writable /fixture output. --two-users
creates a second disposable account/login (UID 10002) inside that container.
--desktop-update drives the real Tk Update action through the native launcher,
Xterm, pkexec and the package manager; only the advisory/status/confirmation and
container-local authorization decision are supplied. Requires
Python 3.14 with Core dependencies, native build tools, the selected package manager and Git templates.
The container needs its own writable cgroup namespace and native proc inspection;
it must have no host mounts, credentials or external network.

Application release admission and the source runtime are explicit test seams.
The ordinary branespace package identity, prerelease version ordering, package
signature, native hooks, selected SQLite store and systemd are real.
"""

import base64
import faulthandler
import hashlib
import http.client
import json
import os
import pwd
import shlex
import shutil
import socket
import subprocess
import sys
import time
import traceback
from pathlib import Path
from urllib.parse import urlsplit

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
from tests.unit.release.web_shell_delivery.posix.test_native_custody_restart import (
    NativeCustodyRestartTests,
)
from tools.web_shell.delivery.linux_coordinates import PackageCoordinates


class ServiceScenario:
    package_coordinates = PackageCoordinates("branespace", "0.1.0rc1", 1)
    candidate_coordinates = PackageCoordinates("branespace", "0.1.0rc2", 1)
    package_name = "branespace"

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
        if self.desktop_update:
            (self.application / "distribution.json").write_text('{"fixture":"desktop-update"}\n')
            (self.application / "release/shell-compatibility.json").write_text(
                '{"fixture":"old"}\n'
            )
            desktop = self.application / "desktop"
            desktop.mkdir()
            (desktop / "desktop_ui.py").write_text(
                'import sys;from pathlib import Path;sys.path.insert(0,"/core");'
                "from tests.system.package_managers.service_probe import desktop_update_window;"
                'desktop_update_window(Path(sys.argv[sys.argv.index("--resources")+1]))\n'
            )
        self.candidate = self.root / "candidate"
        shutil.copytree(self.application, self.candidate)
        (self.candidate / "version").write_text("2")
        if self.desktop_update:
            (self.candidate / "release/shell-compatibility.json").write_text('{"fixture":"new"}\n')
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

    def owner(self, operation, uid=10001):
        assert uid in self.uids
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                "import sys;sys.path.insert(0,'/core');"
                "from tests.system.package_managers.service_probe import owner;"
                "from pathlib import Path;owner(sys.argv[1],Path(sys.argv[2]))",
                operation,
                str(self.application),
            ],
            preexec_fn=self.as_user(uid),
            env={"HOME": pwd.getpwuid(uid).pw_dir, "PATH": "/usr/bin:/bin"},
            capture_output=True,
            text=True,
            timeout=65,
        )
        if result.returncode:
            raise AssertionError((uid, operation, result.returncode, result.stdout, result.stderr))
        return json.loads(result.stdout) if result.stdout else None

    def prepare_second_login(self):
        try:
            pwd.getpwuid(10002)
        except KeyError:
            pass
        else:
            raise AssertionError("The second disposable UID must not exist before this rehearsal")
        self.run_command(
            "useradd",
            "-m",
            "-U",
            "-u",
            "10002",
            "-d",
            "/brane-third-user",
            "-s",
            "/bin/bash",
            "brane-third-user",
        )
        assert pwd.getpwuid(10002).pw_gid == 10002
        Path("/brane-third-user").chmod(0o700)
        self.run_command(
            "systemd-run",
            "--unit=brane-rd-second-login",
            "--property=User=10002",
            "--property=PAMName=login",
            "--property=TasksMax=450",
            "/bin/sleep",
            "600",
        )
        deadline = time.monotonic() + 10
        while not Path("/run/user/10002/bus").is_socket():
            if time.monotonic() >= deadline:
                raise AssertionError("The second disposable login has no user manager")
            time.sleep(0.05)

    def postpone_issued_http_request(self, arguments, before, *, version):
        # Uvicorn emits 100 Continue only when the actual route reads its body.
        # This synchronizes with finite Core HTTP ownership, without mocking
        # readiness or adding a test route. The later UID is busy, so the native
        # transaction must release preparation already acquired for the first.
        # No pairing code is sent or issued.
        busy = before[self.uids[-1]]
        shell_args = Path(f"/proc/{busy['children']['Shell']}/cmdline").read_bytes().split(b"\0")
        origin = shell_args[shell_args.index(b"--core-origin") + 1].decode()
        core = urlsplit(origin)
        path = "/api/v1/shell/authority-handoff"
        with socket.create_connection((core.hostname, core.port), timeout=5) as request:
            request.sendall(
                (
                    f"POST {path} HTTP/1.1\r\nHost: {core.netloc}\r\n"
                    f"Origin: {busy['origin']}\r\n"
                    f"Branespace-Shell-Host: {urlsplit(busy['origin']).netloc}\r\n"
                    "Content-Type: application/json\r\nContent-Length: 2\r\n"
                    "Expect: 100-continue\r\nConnection: close\r\n\r\n"
                ).encode()
            )
            interim = bytearray()
            while not interim.endswith(b"\r\n\r\n") and len(interim) < 4096:
                chunk = request.recv(1)
                assert chunk, interim
                interim.extend(chunk)
            assert bytes(interim) == b"HTTP/1.1 100 Continue\r\n\r\n", interim
            self.run_command(*arguments, success=False)
            assert (self.application / "version").read_text() == version
            assert not self.pending.exists()
            if version == "1":
                for marker in ("under-hold", "pre-under-hold"):
                    assert not (self.workspace / marker).exists()
            current = {
                uid: self.owner("inspect" if version == "1" else "verify", uid) for uid in self.uids
            }
            for uid in self.uids:
                for field in ("supervisor_pid", "children", "origin", "installation", "control"):
                    assert current[uid][field] == before[uid][field], (uid, field, before, current)
            # The original request still completes through the same Core. Its
            # empty object is rejected normally; update never cancels/replays it.
            request.sendall(b"{}")
            reply = http.client.HTTPResponse(request)
            reply.begin()
            reply.read()
            assert reply.status == 400, reply.status
        for uid in self.uids:
            shell = urlsplit(before[uid]["origin"])
            connection = http.client.HTTPConnection(shell.hostname, shell.port, timeout=5)
            try:
                connection.request(
                    "POST", path, body=b"{}", headers={"Origin": before[uid]["origin"]}
                )
                reply = connection.getresponse()
                reply.read()
                assert reply.status == 400, (uid, reply.status)
            finally:
                connection.close()
        return {"original_request_completed": True, "new_intake_restored": True, "users": current}

    def update_from_desktop(self, manager, native_command):
        """One ordinary native desktop -> OS broker -> signed manager -> running service."""
        if manager == "apt":
            package = next((self.workspace / "repository/pool").glob("*.deb"))
            native_version = self.package_versions["2"]
            config = Path("/etc/apt/apt.conf.d/99branespace-disposable-update")
            assert not config.exists()
            config.write_text(self.config.read_text())
            self.addCleanup(config.unlink, missing_ok=True)
        else:
            package = next((self.workspace / "repository").glob("*.rpm"))
            native_version = self.package_versions["2"] + "-1"
            url = next(
                v.split(",", 1)[1] for v in native_command if v.startswith("--repofrompath=")
            )
            repository = self.workspace / "default-repositories"
            repository.mkdir()
            (repository / "fixture.repo").write_text(
                "[brane-hook-fixture]\nname=Disposable desktop update\n"
                f"baseurl={url}\nenabled=1\ngpgcheck=1\nrepo_gpgcheck=1\n"
                f"skip_if_unavailable=0\ngpgkey={self.public_key.as_uri()}\n"
            )
            config = Path("/etc/dnf/dnf.conf")
            original = config.read_bytes()
            config.write_text(
                f"[main]\nreposdir={repository}\ncachedir={self.workspace}/native-cache\n"
            )
            self.addCleanup(config.write_bytes, original)

        def digest(path):
            return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()

        selection = {
            "status": "selected",
            "configuration_sha256": digest(self.application / "distribution.json"),
            "distribution": {"platform": "linux", "installation_owner": manager},
            "candidate": {
                "package_version": native_version,
                "compatibility_sha256": digest(self.candidate / "release/shell-compatibility.json"),
                "delivery": {"sha256": digest(package)},
            },
        }
        Path("/fixture/desktop-offer.json").write_text(
            json.dumps(
                {
                    "check": {
                        "state": "update_check",
                        "status": "available",
                        "checked_at": int(time.time()),
                        "installed_version": "0.1.0rc1",
                        "installed_revision": 1,
                        "available_version": "0.1.0rc2",
                        "available_revision": 1,
                        "proposal_sha256": "d" * 64,
                    },
                    "selected": selection,
                }
            )
        )
        policy = Path("/etc/polkit-1/rules.d/00-branespace-disposable.rules")
        assert not policy.exists()
        policy.write_text(
            'polkit.addRule(function(action, subject) { if (action.id === "org.freedesktop.policykit.exec" '
            '&& subject.user === "brane-second-user" && action.lookup("program") === '
            '"/opt/branespace/bin/branespace") return polkit.Result.YES; });\n'
        )
        self.addCleanup(policy.unlink)
        self.run_command("systemctl", "start", "polkit.service")
        display_log = self.enterContext(Path("/fixture/desktop-display.log").open("w"))
        display = subprocess.Popen(
            ["Xvfb", ":42", "-screen", "0", "1024x768x24", "-ac", "-nolisten", "tcp"],
            stdout=display_log,
            stderr=subprocess.STDOUT,
        )
        terminal = None
        try:
            deadline = time.monotonic() + 5
            while not Path("/tmp/.X11-unix/X42").exists():
                assert display.poll() is None and time.monotonic() < deadline
                time.sleep(0.05)
            desktop_log = self.enterContext(Path("/fixture/desktop.log").open("w"))
            desktop = subprocess.run(
                [str(self.application / "bin/branespace-desktop")],
                preexec_fn=self.as_user(10001),
                env={
                    "HOME": pwd.getpwuid(10001).pw_dir,
                    "PATH": "/usr/bin:/bin",
                    "DISPLAY": ":42",
                    "XDG_RUNTIME_DIR": "/run/user/10001",
                    "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/10001/bus",
                },
                stdout=desktop_log,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=15,
            )
            desktop_log.flush()
            output = Path("/fixture/desktop.log").read_text()
            assert desktop.returncode == 0, (desktop.returncode, output)
            facts = json.loads(output)
            terminal = facts["terminal"]
            children = Path(f"/proc/{terminal}/task/{terminal}/children")
            deadline = time.monotonic() + 100
            while True:
                assert children.exists(), "The retained progress terminal exited"
                if (
                    not children.read_text().strip()
                    and (self.application / "version").read_text() == "2"
                    and not self.pending.exists()
                ):
                    break
                assert time.monotonic() < deadline, "Desktop update completion is unconfirmed"
                time.sleep(0.1)
            window = subprocess.check_output(
                ["xwininfo", "-root", "-tree"],
                env={"DISPLAY": ":42", "PATH": "/usr/bin:/bin"},
                text=True,
                timeout=5,
            )
            assert "Branespace Update" in window
            return {**facts, "retained_progress_window": True, "native_manager_child_settled": True}
        finally:
            # All effects are confined to this disposable container. Preserve logs
            # before its existing outer cleanup, including uncertain failures.
            if terminal is not None and Path(f"/proc/{terminal}").exists():
                os.kill(terminal, 15)
            display.terminate()
            display.wait(timeout=5)
            display_log.close()
            if manager == "apt":
                config.unlink(missing_ok=True)
            else:
                config.write_bytes(original)

    def next_login(self, before, uid):
        # End this disposable user's real PAM session and manager. The next
        # login must launch the enabled unit itself; issue no service start.
        self.run_command("loginctl", "terminate-user", str(uid))
        bus = Path(f"/run/user/{uid}/bus")
        processes = [before["supervisor_pid"], *before["children"].values()]
        deadline = time.monotonic() + 20
        while bus.exists() or any(Path(f"/proc/{pid}").exists() for pid in processes):
            if time.monotonic() >= deadline:
                raise AssertionError("The disposable login did not settle")
            time.sleep(0.05)
        self.run_command(
            "systemd-run",
            f"--unit=brane-rd-relogin-{uid}",
            f"--property=User={uid}",
            "--property=PAMName=login",
            "--property=TasksMax=450",
            "/bin/sleep",
            "300",
        )
        deadline = time.monotonic() + 10
        while not bus.is_socket():
            if time.monotonic() >= deadline:
                raise AssertionError("The next disposable login has no user manager")
            time.sleep(0.05)
        current = self.owner("verify", uid)
        for field in ("origin", "installation", "selected"):
            assert current[field] == before[field], (field, before, current)
        assert current["supervisor_pid"] != before["supervisor_pid"]
        for role, pid in before["children"].items():
            assert current["children"][role] != pid
        return current


class AptScenario(ServiceScenario, AptInstalledTransactionTests):
    package_versions = {
        "1": ServiceScenario.package_coordinates.deb_version,
        "2": ServiceScenario.candidate_coordinates.deb_version,
    }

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
        return self.apt, f"{self.package_name}={self.package_versions['2']}"


class DnfScenario(ServiceScenario, DnfInstalledTransactionTests):
    package_versions = {
        "1": ServiceScenario.package_coordinates.native_version,
        "2": ServiceScenario.candidate_coordinates.native_version,
    }

    # Includes sequential settlement and real Core/Shell startup for two owners;
    # the smaller candidate-only fixture does not launch those processes.
    command_timeout_seconds = 90


if (
    len(sys.argv) < 2
    or sys.argv[1] not in {"apt", "dnf"}
    or len(set(sys.argv[2:])) != len(sys.argv[2:])
    or set(sys.argv[2:]) - {"--two-users", "--desktop-update"}
):
    raise SystemExit("Choose apt or dnf, optionally with --two-users and --desktop-update.")
manager = sys.argv[1]
Scenario = AptScenario if manager == "apt" else DnfScenario


os.umask(0o022)
case = Scenario()
case.desktop_update = "--desktop-update" in sys.argv
case.uids = (10001, 10002) if "--two-users" in sys.argv else (10001,)
report = {
    "qualified": False,
    "manager": manager,
    "package": case.package_name,
    "versions": case.package_versions,
    "users": case.uids,
    "checks": [],
}
out = Path("/fixture/result.json")
started = time.monotonic()


def installed_package(expected):
    command = (
        ("dpkg-query", "-W", "-f=${Package} ${Version}", case.package_name)
        if manager == "apt"
        else ("rpm", "-q", "--qf", "%{NAME} %{VERSION}-%{RELEASE}", case.package_name)
    )
    observed = case.run_command(*command).strip()
    version = expected.deb_version if manager == "apt" else f"{expected.native_version}-1"
    assert observed == f"{expected.name} {version}", observed
    return observed


def record(name, **facts):
    report["checks"].append(
        {"check": name, "elapsed_seconds": round(time.monotonic() - started, 3), **facts}
    )
    out.write_text(json.dumps(report, indent=2))
    print(f"{name} at {time.monotonic() - started:.3f}s", flush=True)


try:
    # Regression: APT's callback must still run after its installed hook is gone.
    assert os.statvfs("/run").f_flag & os.ST_NOEXEC, "This rehearsal requires noexec /run"
    Scenario.setUpClass()
    case.setUp()
    command, candidate = case.prepare_transaction()
    initial_package = installed_package(case.package_coordinates)
    if len(case.uids) == 2:
        case.prepare_second_login()
    before = {uid: case.owner("prepare", uid) for uid in case.uids}
    assert len({item["origin"] for item in before.values()}) == len(case.uids)
    assert len({item["installation"] for item in before.values()}) == len(case.uids)
    assert {int(path.read_bytes().splitlines()[1]) for path in case.registry.iterdir()} == set(
        case.uids
    )
    record("running-native-service", users=before, installed_package=initial_package)
    postponed = case.postpone_issued_http_request(
        (*command, "install", candidate), before, version="1"
    )
    record("issued-http-request-postpones-package-update", **postponed)
    if case.desktop_update:
        desktop_update = case.update_from_desktop(manager, command)
        record("reviewed-native-desktop-update-dispatched", **desktop_update)
    else:
        case.run_command(*command, "install", candidate)
    after = {uid: case.owner("verify", uid) for uid in case.uids}
    for uid in case.uids:
        for field in ("supervisor_pid", "origin", "installation", "control"):
            assert after[uid][field] == before[uid][field], (uid, field, before, after)
        for role, pid in before[uid]["children"].items():
            assert after[uid]["children"][role] != pid and not Path(f"/proc/{pid}").exists()
    assert not case.pending.exists()
    record(
        f"signed-{manager}-update-completed",
        users=after,
        installed_package=installed_package(case.candidate_coordinates),
    )
    restarted = {uid: case.owner("restart", uid) for uid in case.uids}
    for uid in case.uids:
        assert (
            restarted[uid]["supervisor_pid"] != before[uid]["supervisor_pid"]
            and restarted[uid]["origin"] == before[uid]["origin"]
            and restarted[uid]["installation"] == before[uid]["installation"]
        )
        for role, pid in after[uid]["children"].items():
            assert restarted[uid]["children"][role] != pid and not Path(f"/proc/{pid}").exists()
    record("updated-native-service-restarted", users=restarted)
    relogged = dict(restarted)
    for uid in case.uids:
        relogged[uid] = case.next_login(restarted[uid], uid)
        for other in set(case.uids) - {uid}:
            assert case.owner("verify", other) == relogged[other]
    record("next-login-starts-updated-service-automatically", users=relogged)
    if len(case.uids) == 2:
        postponed = case.postpone_issued_http_request(
            (*command, "remove", case.package_name), relogged, version="2"
        )
        record("issued-http-request-postpones-package-removal", **postponed)
    case.run_command(*command, "remove", case.package_name)
    removed = {uid: case.owner("removed", uid) for uid in case.uids}
    assert not case.pending.exists()
    assert not list(case.registry.iterdir())
    for item in relogged.values():
        for pid in [item["supervisor_pid"], *item["children"].values()]:
            assert not Path(f"/proc/{pid}").exists()
    assert not case.application.exists()
    record("running-package-removal-retains-data", users=removed)
    report["outcome"] = "passed"
except BaseException as error:
    traceback.print_exc()
    report.update(outcome="failed", error=repr(error))
finally:
    print("cleanup: capture logs", flush=True)
    faulthandler.dump_traceback_later(20, repeat=True)
    logs = [(getattr(case, "log", None), "native.log")]
    for uid in case.uids:
        try:
            user = Path(pwd.getpwuid(uid).pw_dir)
        except KeyError:
            continue
        suffix = "" if uid == 10001 else f"-{uid}"
        logs.extend(
            (
                (user / "running-service-fixture.log", f"service{suffix}.log"),
                (user / "core-startup-fixture.log", f"core{suffix}.log"),
            )
        )
    for source, name in logs:
        if source and source.exists():
            shutil.copyfile(source, Path("/fixture") / name)
    for uid in case.uids:
        try:
            print(f"cleanup: owner {uid}", flush=True)
            case.owner("cleanup", uid)
        except Exception as error:
            report.update(outcome="failed", **{f"cleanup_error_{uid}": repr(error)})
    print("cleanup: instance fixtures", flush=True)
    if not case.doCleanups():
        report.update(outcome="failed", cleanup_error="Fixture cleanups failed")
    print("cleanup: class fixtures", flush=True)
    Scenario.doClassCleanups()
    faulthandler.cancel_dump_traceback_later()
    out.write_text(json.dumps(report, indent=2))
    print(json.dumps(report), flush=True)
raise SystemExit(report.get("outcome") != "passed")
