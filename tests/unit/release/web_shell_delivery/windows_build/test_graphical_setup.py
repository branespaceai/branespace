import hashlib
import json
import os
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from tests.unit.release.web_shell_distribution.web_shell_fixtures import windows_edge_profile
from tools.web_shell.windows.setup import prepare


class GraphicalSetupTests(unittest.TestCase):
    def setUp(self):
        self.deliveries()

    def deliveries(self, *, server_desktop=False):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.direct, self.managed = self.root / "direct", self.root / "chocolatey"
        self.publisher = "a" * 64
        profile = windows_edge_profile()
        profile["operating_system"].update(
            kind="client", versions={"minimum": "10.0.22631", "maximum_exclusive": "11.0"}
        )
        if server_desktop:
            profile["operating_system"]["server_desktop_builds"] = [20348, 26100]
        self.record = json.dumps({"envelope": {"support_profile": profile}}).encode()
        self.compatibility = hashlib.sha256(self.record).hexdigest()
        self.script = b"fixture signed script"
        self.recipe = b"fixture signed recipe"
        self.previous = []
        for owner, directory in (("direct", self.direct), ("chocolatey", self.managed)):
            payload = directory / "payload"
            payload.mkdir(parents=True)
            for revision in (8, 9):
                old = directory / "previous"
                if revision == 8:
                    (old / "payload").mkdir(parents=True)
                path = (old / "payload" if revision == 8 else payload) / "application.zip"
                with zipfile.ZipFile(path, "x") as archive:
                    if revision == 9:
                        archive.writestr("release/shell-compatibility.json", self.record)
                    archive.writestr(
                        "distribution.json",
                        json.dumps(
                            dict(
                                schema="branespace.application_distribution.v1",
                                origin="https://branespace.ai",
                                track="stable",
                                channel="production",
                                platform="windows",
                                architecture="x86_64",
                                installation_owner=owner,
                                version="0.1.0",
                                revision=revision,
                                signer_sha256=[self.publisher],
                                compatibility_sha256="sha256:" + self.compatibility,
                            )
                        ),
                    )
                if revision == 8:
                    self.previous.append(old)
            report = dict(
                schema="branespace.windows_download_observation.v1",
                verified=True,
                scope="payload",
                version="0.1.0",
                architecture="x86_64",
                compatibility_sha256=self.compatibility,
                archive_sha256=prepare._digest(payload / "application.zip"),
                archive_bytes=(payload / "application.zip").stat().st_size,
                catalog_signer_sha256=self.publisher,
                installer_signer_sha256=self.publisher,
            )
            for name, field in (
                ("payload.json", "manifest"),
                ("payload.cat", "catalog"),
                ("BranespaceInstaller.exe", "installer"),
            ):
                file = payload / name
                file.write_bytes(f"{owner}/{name}".encode())
                report[field + "_sha256"] = prepare._digest(file)
            (directory / "payload-verification.json").write_text(json.dumps(report))
            old_archive = old / "payload/application.zip"
            previous_report = report | {
                "archive_sha256": prepare._digest(old_archive),
                "archive_bytes": old_archive.stat().st_size,
            }
            if owner == "direct":
                for name, field in (
                    ("payload.json", "manifest"),
                    ("payload.cat", "catalog"),
                    ("BranespaceInstaller.exe", "installer"),
                ):
                    prior = old / "payload" / name
                    prior.write_bytes(f"prior/{name}".encode())
                    previous_report[field + "_sha256"] = prepare._digest(prior)
            (old / "payload-verification.json").write_text(json.dumps(previous_report))
        (self.direct / "install.ps1").write_bytes(self.script)
        (self.managed / "branespace.0.1.0.9.nupkg").write_bytes(self.recipe)
        (self.direct / "owner-verification.json").write_text(
            json.dumps(
                dict(
                    schema="branespace.windows_bootstrap_signature.v1",
                    verified=True,
                    timestamped=True,
                    signed_sha256=hashlib.sha256(self.script).hexdigest(),
                    signed_bytes=len(self.script),
                    signer_sha256=self.publisher,
                )
            )
        )
        (self.managed / "owner-verification.json").write_text(
            json.dumps(
                dict(
                    schema="branespace.chocolatey_package_observation.v1",
                    verified=True,
                    version="0.1.0",
                    revision=9,
                    package_version="0.1.0.9",
                    compatibility_sha256=self.compatibility,
                    package_sha256=hashlib.sha256(self.recipe).hexdigest(),
                    package_bytes=len(self.recipe),
                    allowed_signer_sha256=[self.publisher],
                )
            )
        )

    def prepare(self):
        output = self.root / "prepared"
        prepare.prepare(output, self.direct, self.managed, self.previous)
        return output

    def test_exact_release_recognizes_both_existing_owners_and_the_target(self):
        output = self.prepare()
        owners = [line.split()[1:] for line in (output / "owners.txt").read_text().splitlines()]
        self.assertCountEqual(
            owners, [[owner, f"0.1.0.{r}"] for owner in ("direct", "chocolatey") for r in (8, 9)]
        )
        self.assertEqual((output / "install.ps1").read_bytes(), self.script)
        program = (output / "Program.cs").read_text()
        self.assertIn('BootstrapStagingV4.SupportedHost("x86_64")', program)
        self.assertLess(
            program.index("if (recovery == null && !BootstrapStagingV4.HasCppRuntime())"),
            program.index("using (var stage ="),
        )
        self.assertIn(hashlib.sha256(self.recipe).hexdigest(), program)
        self.assertIn('new System.Version("10.0.22631.0")', program)
        self.assertIn('new System.Version("11.0.0.0")', program)
        self.assertRegex(program, r"ServerDesktopBuilds = new int\[\] \{\s*\};")
        self.assertLess(
            program.index("if (recovery == null || !managed) CheckWindows();"),
            program.index("using (var stage ="),
        )
        recovery = (output / "Recovery.cs").read_text()
        for name in ("application.zip", "BranespaceInstaller.exe", "payload.json", "payload.cat"):
            self.assertIn(prepare._digest(self.managed / "payload" / name), recovery)
            self.assertNotIn(prepare._digest(self.direct / "payload" / name), recovery)
            self.assertIn(prepare._digest(self.direct / "payload" / name), program)
            self.assertIn(prepare._digest(self.previous[0] / "payload" / name), program)
        self.assertNotIn(prepare._digest(self.previous[1] / "payload/application.zip"), program)

    def test_setup_binds_server_builds_from_both_verified_payloads(self):
        self.deliveries(server_desktop=True)
        program = (self.prepare() / "Program.cs").read_text()
        self.assertIn("ServerDesktopBuilds = new int[] { 20348, 26100 };", program)
        self.assertIn(
            "WindowsHostV1.CheckWindows(MinimumWindows, MaximumWindows, ServerDesktopBuilds)",
            program,
        )
        for owner in (self.direct, self.managed):
            self.assertEqual(
                prepare.windows_bounds(owner / "payload/application.zip", self.compatibility),
                ("10.0.22631.0", "11.0.0.0", (20348, 26100)),
            )

    def test_setup_rejects_an_unlisted_server_build(self):
        data = json.loads(self.record)
        system = data["envelope"]["support_profile"]["operating_system"]
        system["server_desktop_builds"] = [20348, 26100, 26101]
        raw = json.dumps(data).encode()
        path = self.root / "other.zip"
        with zipfile.ZipFile(path, "x") as archive:
            archive.writestr("release/shell-compatibility.json", raw)
        with self.assertRaises(ValueError):
            prepare.windows_bounds(path, hashlib.sha256(raw).hexdigest())

    def test_archive_alone_identifies_the_old_owner_but_cannot_supply_a_repair(self):
        payload = self.previous[0] / "payload"
        (payload / "payload.cat").unlink()
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            self.prepare()
        (payload / "payload.json").unlink()
        (payload / "BranespaceInstaller.exe").unlink()
        output = self.prepare()
        _, label = prepare._label(payload / "application.zip")
        self.assertIn(label, (output / "owners.txt").read_text())
        self.assertNotIn(label, (output / "Program.cs").read_text())

    def test_setup_refuses_unbound_host_requirements(self):
        for owner in (self.direct, self.managed):
            with self.subTest(owner=owner), self.assertRaisesRegex(ValueError, "compatibility"):
                prepare.windows_bounds(owner / "payload/application.zip", "0" * 64)

    def test_changed_recipe_or_script_or_payload_is_rejected_before_output(self):
        for path in (
            self.direct / "install.ps1",
            self.direct / "payload/BranespaceInstaller.exe",
            self.direct / "payload/payload.cat",
            self.managed / "branespace.0.1.0.9.nupkg",
            self.managed / "payload/payload.json",
            self.managed / "payload/payload.cat",
            self.managed / "payload/BranespaceInstaller.exe",
            self.managed / "payload/application.zip",
            self.previous[0] / "payload/application.zip",
            self.previous[0] / "payload/BranespaceInstaller.exe",
            self.previous[0] / "payload/payload.cat",
            self.previous[0] / "payload/payload.json",
        ):
            original = path.read_bytes()
            with self.subTest(path=path):
                path.write_bytes(original + b"changed")
                with self.assertRaisesRegex(ValueError, "verification differs"):
                    self.prepare()
                self.assertFalse((self.root / "prepared").exists())
                path.write_bytes(original)

    @unittest.skipUnless(os.name == "nt", "requires Windows .NET Framework")
    def test_native_manager_failures_preserve_only_shareable_installer_details(self):
        self.check_native(server_desktop=False)
        self.deliveries(server_desktop=True)
        self.check_native(server_desktop=True)

    def check_native(self, *, server_desktop):
        source = self.prepare()
        # Point the disposable test library at its own directory, never Program Files.
        program = source / "Program.cs"
        host = "Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),"
        text = program.read_text()
        self.assertEqual(text.count(host), 1)
        program.write_text(
            text.replace(
                host,
                "Path.Combine(Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location),",
            )
        )
        with zipfile.ZipFile(self.previous[0] / "payload/application.zip") as old:
            (source / "prior.label").write_bytes(old.read("distribution.json"))
        system = Path(os.environ["SYSTEMROOT"]) / "System32"
        subprocess.run(
            [
                system / "WindowsPowerShell/v1.0/powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-File",
                Path(__file__).with_name("graphical_setup_diagnostics.ps1"),
                source,
                *(["-ServerDesktop"] if server_desktop else []),
            ],
            check=True,
            timeout=60,
        )
