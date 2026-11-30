import hashlib
import json
import os
import platform
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.web_shell.runtime_support import FEATURES, RuntimeHost
from tests.unit.release.web_shell_distribution.test_web_shell_compatibility import (
    _desktop_input_fixture,
)
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.delivery import linux_package as package
from tools.web_shell.delivery import linux_package_inspection as inspection
from tools.web_shell.delivery import linux_repository as repository
from tools.web_shell.delivery import linux_rpm_dnf4 as dnf4
from tools.web_shell.delivery.linux_package_payload import copy_payload, inventory, inventory_digest
from tools.web_shell.package_apt import build as apt_build


class LinuxPackagePreparationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(
            self.enterContext(tempfile.TemporaryDirectory(prefix="brane-package-"))
        ).resolve()
        self.root.chmod(0o700)
        self.app = self.root / "input"
        self.output = self.root / "output"
        self.write("bin/branespace", b"never execute this fixture", executable=True)
        self.write("bin/branespace-desktop", b"never execute this fixture", executable=True)
        self.write("runtime/data.txt", b"exact payload\n")
        (self.app / "runtime/alias").symlink_to("data.txt")
        host = {
            "operating_system": "linux",
            "operating_system_version": "7.0.14-test",
            "architecture": "aarch64",
            "python_implementation": "CPython",
            "python_version": "3.14.8",
        }
        lock = json.dumps({"qualified_host": host, "release": {"version": "0.1.0rc1"}}).encode()
        self.record = {
            "schema_id": "branespace.web_shell_compatibility.v2",
            "schema_version": 2,
            "core": {"compatibility_lock_sha256": "sha256:" + hashlib.sha256(lock).hexdigest()},
            "envelope": {
                "operating_system": {
                    "name": "linux",
                    "version": "7.0.14-test",
                    "architecture": "aarch64",
                },
                "runtime": {
                    "platform": "linux",
                    "architecture": "aarch64",
                    "implementation": "cpython",
                    "version": "3.14.8",
                },
                "browser": {"name": "firefox", "version": "153.5.0"},
                "support_profile": {
                    "architecture": "arm64",
                    "python": {"implementation": "cpython", "version": "3.14.8"},
                    "operating_system": {
                        "name": "linux",
                        "versions": {"minimum": "7.0.14", "maximum_exclusive": "7.0.15"},
                        "libc": {"family": "glibc", "minimum": "2.41"},
                    },
                    "service": {"manager": "systemd", "scope": "user-login", "minimum": 257},
                    "browser": {
                        "name": "firefox",
                        "versions": {"minimum": "153.5.0", "maximum_exclusive": "153.6"},
                        "required_features": FEATURES,
                    },
                },
            },
        }
        self.write("release/compatibility-lock.json", lock)
        self.write_record()
        self.original = inventory(self.app)
        self.digest = inventory_digest(self.original)

    def write(self, relative, data, *, executable=False):
        path = self.app / relative
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.write_bytes(data)
        path.chmod(0o700 if executable else 0o600)

    def write_record(self):
        raw = json.dumps(self.record).encode()
        self.write("release/shell-compatibility.json", raw)
        self.write(
            "desktop.json",
            json.dumps(
                {
                    "schema": package.APP_SCHEMA,
                    "compatibility_sha256": "sha256:" + hashlib.sha256(raw).hexdigest(),
                }
            ).encode(),
        )

    def select_native_architecture(self):
        machine = {"arm64": "aarch64", "aarch64": "aarch64", "x86_64": "x86_64"}[platform.machine()]
        architecture = "arm64" if machine == "aarch64" else "x86_64"
        envelope = self.record["envelope"]
        envelope["operating_system"]["architecture"] = machine
        envelope["runtime"]["architecture"] = machine
        envelope["support_profile"]["architecture"] = architecture
        lock = json.loads((self.app / "release/compatibility-lock.json").read_bytes())
        lock["qualified_host"]["architecture"] = machine
        raw = json.dumps(lock).encode()
        self.write("release/compatibility-lock.json", raw)
        self.record["core"]["compatibility_lock_sha256"] = (
            "sha256:" + hashlib.sha256(raw).hexdigest()
        )
        self.write_record()
        self.original = inventory(self.app)
        self.digest = inventory_digest(self.original)

    def prepare(self):
        with (
            patch.object(package.sys, "platform", "linux"),
            patch.object(apt_build, "host_distribution", return_value="debian/13"),
        ):
            return package.prepare(
                app=self.app,
                workspace=self.output,
                expected_sha256=self.digest,
                package_format="deb",
            )

    def fake_build(self, app, workspace, facts, selected):
        extracted = workspace / "extracted"
        (extracted / "opt").mkdir(parents=True)
        copy_payload(app, extracted / package.TARGET.relative_to("/"), selected)
        for path in (package.COMMAND, package.MENU):
            (extracted / path.relative_to("/")).parent.mkdir(parents=True, exist_ok=True)
        (extracted / package.COMMAND.relative_to("/")).symlink_to(package.TARGET / "bin/branespace")
        (extracted / package.MENU.relative_to("/")).write_text(
            package.entry_contents(package.TARGET)
        )
        hook = workspace / "branespace-rd-apt"
        hook.write_bytes(b"inert hook fixture")
        hook.chmod(0o755)
        for path in (apt_build.HOOK, apt_build.CONFIGURATION):
            (extracted / path.relative_to("/")).parent.mkdir(parents=True, exist_ok=True)
        (extracted / apt_build.HOOK.relative_to("/")).write_bytes(hook.read_bytes())
        (extracted / apt_build.HOOK.relative_to("/")).chmod(0o755)
        (extracted / apt_build.CONFIGURATION.relative_to("/")).write_text(
            apt_build.configuration("branespace-rd")
        )
        artifact = workspace / "test.deb"
        artifact.write_bytes(b"inert archive fixture")
        return artifact, extracted

    def test_exact_capture_preserves_links_bytes_and_executable_meaning(self):
        target = self.root / "captured"
        copy_payload(self.app, target, self.original)
        self.assertEqual(inventory(target), self.original)
        self.assertEqual(inventory(self.app), self.original)
        self.assertEqual((target / "bin/branespace").stat().st_mode & 0o777, 0o755)
        self.assertEqual((target / "runtime/data.txt").stat().st_mode & 0o777, 0o644)
        self.assertEqual((self.app / "runtime/data.txt").stat().st_mode & 0o777, 0o600)

    def test_changed_source_refused_before_any_package_command(self):
        self.write("runtime/data.txt", b"changed")
        with patch.object(package, "_deb") as build, self.assertRaises(ReleaseValidationError):
            self.prepare()
        build.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_unsafe_source_modes_and_hardlinks_are_refused(self):
        path = self.app / "runtime/data.txt"
        path.chmod(0o666)
        with self.assertRaises(ReleaseValidationError):
            inventory(self.app)
        path.chmod(0o600)
        os.link(path, self.app / "runtime/second")
        with self.assertRaises(ReleaseValidationError):
            inventory(self.app)

    @unittest.skipUnless(sys.platform == "linux", "native Linux set-ID modes")
    def test_set_id_source_files_are_refused(self):
        path = self.app / "runtime/data.txt"
        for mode in (0o4755, 0o2755):
            path.chmod(mode)
            self.assertEqual(path.stat().st_mode & 0o7777, mode)
            with self.subTest(mode=mode), self.assertRaises(ReleaseValidationError):
                inventory(self.app)

    def test_links_cannot_escape_or_use_absolute_targets(self):
        link = self.app / "runtime/alias"
        for value in ("../../outside", str(self.app / "runtime/data.txt")):
            link.unlink()
            (self.root / "outside").write_text("outside")
            link.symlink_to(value)
            with self.subTest(target=value), self.assertRaises(ReleaseValidationError):
                inventory(self.app)

    def test_special_files_control_characters_and_indirect_roots_refused(self):
        fifo = self.app / "runtime/fifo"
        os.mkfifo(fifo)
        with self.assertRaises(ReleaseValidationError):
            inventory(self.app)
        fifo.unlink()
        self.write("runtime/line\nbreak", b"bad name")
        with self.assertRaises(ReleaseValidationError):
            inventory(self.app)
        (self.app / "runtime/line\nbreak").unlink()
        indirect = self.root / "indirect"
        indirect.symlink_to(self.app)
        with self.assertRaises(ReleaseValidationError):
            inventory(indirect)

    def test_world_writable_source_ancestor_is_refused(self):
        self.root.chmod(0o777)
        try:
            with self.assertRaises(ReleaseValidationError):
                inventory(self.app)
        finally:
            self.root.chmod(0o700)

    def test_inventory_entry_and_byte_limits_are_enforced(self):
        from tools.web_shell.delivery import linux_package_payload

        for setting in ("MAX_ENTRIES", "MAX_BYTES"):
            with (
                self.subTest(setting=setting),
                patch.object(linux_package_payload, setting, 1),
                self.assertRaises(ReleaseValidationError),
            ):
                inventory(self.app)

    def update_configuration(self):
        lock_path = self.app / "release/compatibility-lock.json"
        lock = json.loads(lock_path.read_bytes())
        lock.update(schema_id="branespace.release_compatibility_lock.v1", schema_version=1)
        raw = json.dumps(lock).encode()
        self.write("release/compatibility-lock.json", raw)
        self.record["core"]["compatibility_lock_sha256"] = (
            "sha256:" + hashlib.sha256(raw).hexdigest()
        )
        self.write_record()
        return {
            "origin": "https://private.example.test",
            "channel": "staging",
            "track": "preview",
        }

    def configure_update(self, package_format="deb", *, revision=3):
        from tools.web_shell.delivery.linux_distribution import write_distribution

        return write_distribution(
            self.app,
            self.update_configuration(),
            identity=package.PackageCoordinates("branespace", "0.1.0rc1", revision),
            package_format=package_format,
        )

    def test_linux_update_preparation_binds_native_owner_and_release(self):
        from branespace.app.runtime.inspection.application_updates import read_distribution

        for package_format, owner in (("deb", "apt"), ("rpm", "dnf")):
            with self.subTest(package_format=package_format):
                value = self.configure_update(package_format)
                selected = read_distribution(self.app)
                self.assertEqual(selected.installation_owner, owner)
                self.assertEqual(selected.version, "0.1.0rc1")
                self.assertEqual(selected.revision, 3)
                # The real Linux release envelope uses native aarch64; its
                # distribution and runtime-support profile use canonical arm64.
                self.assertEqual(selected.architecture, "arm64")
                self.assertEqual(value["compatibility_sha256"], selected.compatibility_sha256)
                facts = package.coordinates(self.app, package_name="branespace", package_revision=3)
                self.assertEqual(facts["package_coordinates"]["deb_version"], "0.1.0~rc1-3")
                (self.app / "distribution.json").unlink()

    def test_linux_update_preparation_is_idempotent_and_never_overwrites_policy(self):
        from branespace.app.runtime.desktop.files import DesktopServiceError
        from tools.web_shell.delivery.linux_distribution import write_distribution

        self.configure_update()
        path = self.app / "distribution.json"
        before = path.read_bytes()
        self.configure_update()
        self.assertEqual(path.read_bytes(), before)
        for configuration, package_format in (
            ({**self.update_configuration(), "origin": "https://other.example.test"}, "deb"),
            ({**self.update_configuration(), "track": "stable"}, "deb"),
            (self.update_configuration(), "rpm"),
        ):
            with self.subTest(configuration=configuration, package_format=package_format):
                with self.assertRaises(DesktopServiceError):
                    write_distribution(
                        self.app,
                        configuration,
                        identity=package.PackageCoordinates("branespace", "0.1.0rc1", 3),
                        package_format=package_format,
                    )
                self.assertEqual(path.read_bytes(), before)

    def test_production_native_update_configuration_binds_the_observed_distro(self):
        from branespace.app.runtime.inspection import linux_update_distribution
        from branespace.app.runtime.inspection.application_updates import read_distribution
        from tools.web_shell.delivery.linux_distribution import (
            require_selection,
            write_distribution,
        )

        self.assertEqual(
            set(apt_build.APT_DISTRIBUTIONS), linux_update_distribution.DISTRIBUTIONS["apt"]
        )
        config = self.update_configuration() | {"channel": "production"}
        identity = package.PackageCoordinates("branespace", "0.1.0rc1", 3)
        for fmt, owner, scope in (("deb", "apt", "ubuntu/24.04"), ("rpm", "dnf", "centos/10")):
            with (
                self.subTest(scope=scope),
                patch.object(
                    linux_update_distribution, "host_distribution", return_value=scope
                ) as current,
            ):
                value = write_distribution(self.app, config, identity=identity, package_format=fmt)
                selected = read_distribution(self.app)
                self.assertEqual(value["linux_distribution"], scope)
                self.assertEqual(
                    selected.index_url,
                    f"{config['origin']}/downloads/updates/v1/preview/linux/{owner}/{scope}/arm64.json",
                )
                current.return_value = "ubuntu/26.04"
                with self.assertRaises(ReleaseValidationError):
                    require_selection(self.app, identity, fmt)
                (self.app / "distribution.json").unlink()
        with (
            patch.object(linux_update_distribution, "host_distribution", return_value="ubuntu/99"),
            self.assertRaises(ReleaseValidationError),
        ):
            write_distribution(self.app, config, identity=identity, package_format="deb")
        self.assertFalse((self.app / "distribution.json").exists())

    def test_configured_package_refuses_other_revision_and_rnd_identity(self):
        self.configure_update()
        for selection in ({"package_name": "branespace", "package_revision": 4}, {}):
            with self.subTest(selection=selection), self.assertRaises(ReleaseValidationError):
                package.coordinates(self.app, **selection)

    def test_wrong_manager_refuses_before_package_build_or_inspection_workspace(self):
        self.configure_update("deb")
        digest = inventory_digest(inventory(self.app))
        with patch.object(sys, "platform", "linux"), patch.object(package, "_rpm") as build:
            with self.assertRaisesRegex(ReleaseValidationError, "update configuration"):
                package.prepare(
                    app=self.app,
                    workspace=self.output,
                    expected_sha256=digest,
                    package_format="rpm",
                    package_name="branespace",
                    package_revision=3,
                )
            build.assert_not_called()
            self.assertFalse(self.output.exists())
            with patch.object(inspection, "_capture") as capture:
                with self.assertRaisesRegex(ReleaseValidationError, "update configuration"):
                    inspection.inspect_package(
                        app=self.app,
                        artifact=self.root / "not-opened.rpm",
                        workspace=self.output,
                        package_format="rpm",
                        expected_application_sha256=digest,
                        expected_package_sha256="a" * 64,
                        package_name="branespace",
                        package_revision=3,
                    )
                capture.assert_not_called()
                self.assertFalse(self.output.exists())

    def test_invalid_update_configuration_refuses_before_publication(self):
        from tools.web_shell.delivery.linux_distribution import write_distribution

        valid = self.update_configuration()
        for change in (
            {"origin": "http://private.example.test"},
            {"origin": "https://name:secret@private.example.test"},
            {"origin": "https://private.example.test/path"},
            {"channel": "other"},
            {"track": "other"},
            {"installation_owner": "direct"},
            {"signer_sha256": ["a" * 64]},
        ):
            with self.subTest(change=change), self.assertRaises(ReleaseValidationError):
                write_distribution(
                    self.app,
                    {**valid, **change},
                    identity=package.PackageCoordinates("branespace", "0.1.0rc1", 3),
                    package_format="deb",
                )
            self.assertFalse((self.app / "distribution.json").exists())

    def test_update_configuration_cli_uses_explicit_package_coordinates(self):
        import contextlib
        import io

        self.update_configuration()
        arguments = [
            "linux_package",
            "configure-updates",
            "--application",
            str(self.app),
            "--format",
            "rpm",
            "--origin",
            "https://private.example.test",
            "--channel",
            "staging",
            "--track",
            "preview",
            "--package-revision",
            "3",
        ]
        output = io.StringIO()
        with patch.object(sys, "argv", arguments), contextlib.redirect_stdout(output):
            self.assertEqual(package.main(), 0)
        value = json.loads(output.getvalue())
        self.assertEqual(value["installation_owner"], "dnf")
        self.assertEqual(value["revision"], 3)
        self.assertEqual(value["version"], "0.1.0rc1")
        self.assertEqual(
            (self.app / "distribution.json").read_bytes(),
            (json.dumps(value, sort_keys=True) + "\n").encode(),
        )
        self.assertFalse(self.output.exists())

    def test_native_desktop_inputs_supply_linux_package_coordinates(self):
        self.record["envelope"]["operating_system"]["architecture"] = "arm64"
        lock, _, _ = _desktop_input_fixture(
            RuntimeHost(
                "linux",
                "7.0.14-test",
                "arm64",
                "CPython",
                "3.14.8",
                "glibc",
                "2.41",
                systemd_version=257,
            )
        )
        self.write("release/compatibility-lock.json", lock)
        self.record["core"]["compatibility_lock_sha256"] = (
            "sha256:" + hashlib.sha256(lock).hexdigest()
        )
        self.write_record()
        facts = package.coordinates(self.app, package_name="branespace", package_revision=3)
        self.assertEqual(facts["package_coordinates"]["release_version"], "0.1.0rc1")
        self.assertEqual(facts["glibc_minimum"], "2.41")
        self.assertEqual(facts["systemd_minimum"], 257)

    def test_normal_package_labels_are_derived_from_the_exact_selected_lock(self):
        facts = package.coordinates(self.app, package_name="branespace", package_revision=3)
        self.assertEqual(facts["package_coordinates"]["release_version"], "0.1.0rc1")
        control = package.deb_control(
            {**facts, "apt_distribution": "debian/13"}, ("libapt-pkg7.0",)
        )
        self.assertIn("Package: branespace\nVersion: 0.1.0~rc1-3\n", control)
        self.assertIn("Name: branespace\nVersion: 0.1.0~rc1\nRelease: 3\n", package.rpm_spec(facts))
        self.assertIn(
            "/opt/branespace/bin/branespace", package.deb_postinst(package.package_identity(facts))
        )
        for revision in (None, 0, True):
            with self.assertRaises(ReleaseValidationError):
                package.coordinates(self.app, package_name="branespace", package_revision=revision)
        self.write("release/compatibility-lock.json", b'{"release":{"version":"9.9.9"}}')
        with self.assertRaises(ReleaseValidationError):
            package.coordinates(self.app, package_name="branespace", package_revision=3)

    def test_normal_package_rejects_missing_or_malformed_release_identity(self):
        lock = json.loads((self.app / "release/compatibility-lock.json").read_bytes())
        for release in (None, [], "0.1.0", {}, {"version": None}, {"version": "0.1.0;id"}):
            with self.subTest(release=release):
                lock["release"] = release
                raw = json.dumps(lock).encode()
                self.write("release/compatibility-lock.json", raw)
                self.record["core"]["compatibility_lock_sha256"] = (
                    "sha256:" + hashlib.sha256(raw).hexdigest()
                )
                self.write_record()
                with self.assertRaises(ReleaseValidationError):
                    package.coordinates(self.app, package_name="branespace", package_revision=1)

    def test_dependency_labels_follow_the_selected_profile(self):
        for machine, expected in (("x86_64", "amd64"), ("aarch64", "arm64")):
            with patch.object(platform, "machine", return_value=machine):
                self.select_native_architecture()
            self.assertIn(
                f"Architecture: {expected}\n",
                package.deb_control(
                    {**package.coordinates(self.app), "apt_distribution": "debian/13"},
                    ("libapt-pkg7.0",),
                ),
            )
        facts = package.coordinates(self.app)
        self.assertIn("glibc >= 2.41, systemd >= 257", package.rpm_spec(facts))
        self.assertIn(
            "libc6 (>= 2.41), systemd (>= 257)",
            package.deb_control({**facts, "apt_distribution": "debian/13"}, ("libapt-pkg7.0",)),
        )
        self.record["envelope"]["support_profile"]["operating_system"]["libc"]["family"] = "musl"
        self.write_record()
        with self.assertRaises(ReleaseValidationError):
            package.coordinates(self.app)

    def test_apt_distribution_requires_its_native_abi_and_compatible_application(self):
        for distro, version, loader, glibc, systemd, lower, upper in (
            ("debian", "13", "libapt-pkg7.0", "2.41", 257, "3.0.3", "4~"),
            ("ubuntu", "24.04", "libapt-pkg6.0t64", "2.39", 255, "2.8.4ubuntu0.1", "3~"),
            ("ubuntu", "26.04", "libapt-pkg7.0", "2.43", 259, "3.2.1ubuntu0.1", "4~"),
        ):
            with (
                self.subTest(distro=distro, version=version),
                patch.object(
                    platform,
                    "freedesktop_os_release",
                    return_value={"ID": distro, "VERSION_ID": version},
                ),
            ):
                facts = {
                    **package.coordinates(self.app),
                    "glibc_minimum": glibc,
                    "systemd_minimum": systemd,
                }
                apt_build.add_distribution(facts)
                control = package.deb_control(facts, (loader + " (>= 1.0)",))
                self.assertIn(f"X-Branespace-APT-Distribution: {distro}/{version}\n", control)
                self.assertIn(f"apt (>= {lower}), apt (<< {upper})", control)
                for requirements in ((), ("libapt-pkg9.0",), (loader, "libapt-pkg9.0")):
                    with self.assertRaises(ReleaseValidationError):
                        package.deb_control(facts, requirements)
                for update in ({"systemd_minimum": systemd + 1}, {"glibc_minimum": "100.0"}):
                    with self.assertRaises(ReleaseValidationError):
                        apt_build.add_distribution({**facts, **update})
        for release in (
            {},
            {"ID": "ubuntu", "VERSION_ID": "25.10"},
            {"ID": "linuxmint", "VERSION_ID": "24.04", "ID_LIKE": "ubuntu"},
        ):
            with self.assertRaises(ReleaseValidationError):
                apt_build.distribution_from_os_release(release)

    def test_rpm_update_does_not_reinitialize_the_held_consumer_registry(self):
        for argument, status in (("2", 0), ("0", 1), ("3", 1), ("", 1)):
            with self.subTest(argument=argument):
                result = subprocess.run(
                    ["/bin/sh", "-s", "--", argument],
                    input=package.rpm_postinstall(),
                    text=True,
                    capture_output=True,
                    timeout=3,
                )
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertEqual(result.stdout + result.stderr, "")

    def test_enterprise_spec_separates_the_exact_isa_and_five_helper_files(self):
        for machine, isa in (("arm64", "aarch-64"), ("x86_64", "x86-64")):
            facts = package.coordinates(self.app, package_name="branespace", package_revision=1)
            facts.update(architecture=machine, dnf_distribution="centos/10")
            spec = package.rpm_spec(facts, ("librpm.so.10()(64bit)",))
            main, helper = spec.split("%package -n branespace-dnf4-transaction\n")
            self.assertIn(f"Requires: branespace-dnf4-transaction({isa}) = 0.1.0~rc1-1\n", main)
            self.assertNotIn("dnf5", spec)
            self.assertNotIn("librpm.so.10", main)
            self.assertIn("Requires: librpm.so.10()(64bit)\n", helper)
            app_files, helper_files = helper.split("%files\n", 1)[1].split(
                "%files -n branespace-dnf4-transaction\n"
            )
            self.assertEqual(
                set(app_files.split()),
                {
                    "%defattr(-,root,root,-)",
                    "/opt/branespace",
                    "/usr/bin/branespace",
                    "/usr/share/applications/branespace.desktop",
                },
            )
            self.assertEqual(
                set(helper_files.split()), {"%defattr(0644,root,root,-)", *map(str, dnf4.MEMBERS)}
            )
            self.assertEqual(len(dnf4.MEMBERS), 5)
        with patch.object(
            platform, "freedesktop_os_release", return_value={"ID": "centos", "VERSION_ID": "10"}
        ):
            facts = package.coordinates(self.app, package_name="branespace", package_revision=1)
            with self.assertRaisesRegex(ReleaseValidationError, "requirement exceeds"):
                dnf4.select_distribution(facts)
            facts["glibc_minimum"] = "2.39"
            dnf4.select_distribution(facts)
            self.assertEqual(facts["dnf_distribution"], "centos/10")
            with self.assertRaisesRegex(ReleaseValidationError, "branespace package"):
                dnf4.select_distribution(package.coordinates(self.app))
        for distro, release in (("centos", "9"), ("rhel", "10.1")):
            with (
                patch.object(
                    platform,
                    "freedesktop_os_release",
                    return_value={"ID": distro, "VERSION_ID": release},
                ),
                self.assertRaisesRegex(ReleaseValidationError, "centos/10"),
            ):
                dnf4.select_distribution({})

    def test_mismatched_release_and_inconsistent_architecture_refused(self):
        self.write("desktop.json", b"{}")
        with self.assertRaises(ReleaseValidationError):
            package.coordinates(self.app)
        self.record["envelope"]["support_profile"]["architecture"] = "x86_64"
        self.write_record()
        with self.assertRaises(ReleaseValidationError):
            package.coordinates(self.app)

    def test_success_retains_digest_and_explicit_unqualified_result(self):
        with patch.object(package, "_deb", side_effect=self.fake_build):
            result = self.prepare()
        self.assertTrue(result["archive_payload_verified"])
        self.assertFalse(result["release_qualified"])
        self.assertFalse(result["publication_eligible"])
        self.assertFalse(result["release_admission_executed"])
        self.assertTrue(result["apt_update_hook"])
        self.assertFalse(result["package_consumer_initialization_only"])
        self.assertEqual(
            result["apt_hook_sha256"], hashlib.sha256(b"inert hook fixture").hexdigest()
        )
        self.assertEqual(result["application_sha256"], self.digest)
        self.assertEqual(json.loads((self.output / "preparation.json").read_text()), result)

    @unittest.skipUnless(
        os.environ.get("BRANESPACE_DISPOSABLE_PACKAGE_TEST") == "1"
        and sys.platform == "linux"
        and os.getuid() != 0
        and Path("/usr/bin/dpkg-shlibdeps").is_file(),
        "explicit disposable unprivileged native DEB build only",
    )
    def test_native_deb_includes_exact_hook_and_dependencies(self):
        selected = apt_build.APT_DISTRIBUTIONS[apt_build.host_distribution()]
        profile = self.record["envelope"]["support_profile"]
        profile["operating_system"]["libc"]["minimum"] = selected.glibc
        profile["service"]["minimum"] = selected.systemd
        self.select_native_architecture()
        for package_name, revision in (("branespace-rd", None), ("branespace", 2)):
            with self.subTest(package=package_name):
                self._native_deb_package(package_name, revision)

    def _native_deb_package(self, package_name, revision):

        if package_name == "branespace":
            self.configure_update("deb", revision=revision)
            self.digest = inventory_digest(inventory(self.app))

        retained = Path(tempfile.mkdtemp(prefix="brane-deb-hook-package-", dir="/var/tmp"))
        print(f"Disposable DEB hook preparation: {retained}", flush=True)
        result = package.prepare(
            app=self.app,
            workspace=retained / "package",
            expected_sha256=self.digest,
            package_format="deb",
            package_name=package_name,
            package_revision=revision,
        )
        identity = package.package_identity(result)
        arguments = dict(
            app=self.app,
            artifact=Path(result["package"]),
            package_format="deb",
            package_name=package_name,
            package_revision=revision,
            expected_application_sha256=self.digest,
            expected_package_sha256=result["package_sha256"],
            expected_apt_hook_sha256=result["apt_hook_sha256"],
        )
        inspected = inspection.inspect_package(workspace=retained / "inspection", **arguments)
        self.assertTrue(result["apt_update_hook"])
        self.assertEqual(inspected["apt_distribution"], apt_build.host_distribution())
        self.assertEqual(result["apt_distribution"], inspected["apt_distribution"])
        self.assertEqual(inspected["apt_hook_sha256"], result["apt_hook_sha256"])
        self.assertTrue(
            any(row.startswith("libapt-pkg") for row in inspected["apt_native_requirements"])
        )
        self.assertTrue(
            any(row.startswith("libarchive") for row in inspected["apt_native_requirements"])
        )
        hook = retained / "package/extracted" / identity.apt_hook.relative_to("/")
        self.assertEqual(hook.stat().st_mode & 0o777, 0o755)
        if package_name == "branespace":
            installed = retained / "package/extracted" / identity.target.relative_to("/")
            self.assertEqual(
                (installed / "distribution.json").read_bytes(),
                (self.app / "distribution.json").read_bytes(),
            )
            self._native_repository(retained, arguments, identity)
            with self.assertRaises(ReleaseValidationError):
                inspection.inspect_package(
                    workspace=retained / "wrong-revision", **{**arguments, "package_revision": 3}
                )
            with self.assertRaises(ReleaseValidationError):
                inspection.inspect_package(
                    workspace=retained / "wrong-name",
                    **{**arguments, "package_name": "branespace-rd", "package_revision": None},
                )
        arguments["expected_apt_hook_sha256"] = "0" * 64
        with self.assertRaisesRegex(ReleaseValidationError, "file bytes differ"):
            inspection.inspect_package(workspace=retained / "wrong-hook", **arguments)
        self.assertTrue((retained / "wrong-hook/failure.json").is_file())

    @unittest.skipUnless(
        os.environ.get("BRANESPACE_DISPOSABLE_PACKAGE_TEST") == "1"
        and sys.platform == "linux"
        and os.getuid() != 0
        and Path("/usr/bin/rpmbuild").is_file()
        and Path("/usr/bin/dnf5").is_file(),
        "explicit disposable unprivileged native RPM build only",
    )
    def test_native_rpm_includes_exact_installed_dnf_hook(self):
        self.select_native_architecture()
        for package_name, revision in (("branespace-rd", None), ("branespace", 2)):
            with self.subTest(package=package_name):
                self._native_rpm_package(package_name, revision)

    @unittest.skipUnless(
        os.environ.get("BRANESPACE_DISPOSABLE_PACKAGE_TEST") == "1"
        and sys.platform == "linux"
        and os.getuid() != 0
        and Path("/usr/bin/rpmbuild").is_file()
        and platform.freedesktop_os_release().get("ID") in {"centos", "rhel"},
        "explicit disposable unprivileged native EL10 build only",
    )
    def test_native_el10_inspects_both_rpms_and_refuses_substitutions(self):
        from tools.web_shell.delivery.linux_distribution import write_distribution

        def stamp(revision, channel="production"):
            configuration = {**self.update_configuration(), "channel": channel}
            write_distribution(
                self.app,
                configuration,
                identity=package.PackageCoordinates("branespace", "0.1.0rc1", revision),
                package_format="rpm",
            )

        profile = self.record["envelope"]["support_profile"]
        profile["operating_system"]["libc"]["minimum"] = "2.39"
        profile["service"]["minimum"] = 257
        self.select_native_architecture()
        stamp(1, channel="staging")
        with self.assertRaisesRegex(ReleaseValidationError, "centos/10 update feed"):
            package.prepare(
                app=self.app,
                workspace=self.root / "wrong-feed",
                expected_sha256=inventory_digest(inventory(self.app)),
                package_format="rpm",
                package_name="branespace",
                package_revision=1,
            )
        (self.app / "distribution.json").unlink()
        pairs = []
        for revision in (1, 2):
            stamp(revision)
            digest = inventory_digest(inventory(self.app))
            result = package.prepare(
                app=self.app,
                workspace=self.root / f"build-{revision}",
                expected_sha256=digest,
                package_format="rpm",
                package_name="branespace",
                package_revision=revision,
            )
            pairs.append(result)
            self.assertEqual(set(result["dnf4_helper_member_sha256"]), set(map(str, dnf4.MEMBERS)))
            self.assertTrue(result["dnf4_update_hook"])
            self.assertFalse(result["dnf5_update_hook"])
            (self.app / "distribution.json").unlink()
        stamp(1)
        first, second = pairs
        arguments = dict(
            app=self.app,
            artifact=Path(first["package"]),
            package_format="rpm",
            package_name="branespace",
            package_revision=1,
            expected_application_sha256=first["application_sha256"],
            expected_package_sha256=first["package_sha256"],
            dnf4_helper_artifact=Path(first["dnf4_helper_package"]),
            expected_dnf4_helper_sha256=first["dnf4_helper_package_sha256"],
            expected_dnf4_library_sha256=first["dnf4_library_sha256"],
        )
        observed = inspection.inspect_package(
            workspace=self.root / "publisher-inspection", **arguments
        )
        self.assertEqual(observed["dnf4_helper_member_sha256"], first["dnf4_helper_member_sha256"])
        for label, replacement in (
            ("unpaired", {"dnf4_helper_artifact": None}),
            ("changed-helper", {"expected_dnf4_helper_sha256": "0" * 64}),
            ("changed-elf", {"expected_dnf4_library_sha256": "0" * 64}),
            ("foreign-hook", {"expected_dnf_plugin_sha256": "0" * 64}),
            (
                "wrong-role",
                {
                    "dnf4_helper_artifact": Path(first["package"]),
                    "expected_dnf4_helper_sha256": first["package_sha256"],
                },
            ),
            (
                "wrong-revision",
                {
                    "dnf4_helper_artifact": Path(second["dnf4_helper_package"]),
                    "expected_dnf4_helper_sha256": second["dnf4_helper_package_sha256"],
                    "expected_dnf4_library_sha256": second["dnf4_library_sha256"],
                },
            ),
        ):
            with self.subTest(label=label), self.assertRaises(ReleaseValidationError):
                inspection.inspect_package(
                    workspace=self.root / label, **{**arguments, **replacement}
                )
        build = self.root / "build-1"
        spec = (build / "SPECS/branespace.spec").read_text()
        cache = build / "SOURCES" / dnf4.CACHES[1].name
        for label, changed_spec, expected_error in (
            (
                "helper-script",
                spec + f"\n%post -n {dnf4.build.PACKAGE}\n:\n",
                "installation behavior",
            ),
            ("different-bytecode", spec, "file bytes differ"),
        ):
            altered = self.root / label
            altered.mkdir(mode=0o700)
            if label == "different-bytecode":
                # Keep the original PEP 552 magic/flags/source hash. Matching the full
                # independently generated cache must still detect a changed body.
                original = cache.read_bytes()
                cache.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
            changed = altered / "changed.spec"
            changed.write_text(changed_spec)
            package.run_step(
                [
                    "/usr/bin/rpmbuild",
                    "-bb",
                    "--define",
                    f"_topdir {build}",
                    "--define",
                    f"_rpmdir {altered}/RPMS",
                    str(changed),
                ],
                workspace=altered,
                label="repack-fixture",
            )
            helper = dnf4.rpm_path(altered, first, dnf4.build.PACKAGE)
            with (
                self.subTest(label=label),
                self.assertRaisesRegex(ReleaseValidationError, expected_error),
            ):
                inspection.inspect_package(
                    workspace=altered / "independent",
                    **{
                        **arguments,
                        "dnf4_helper_artifact": helper,
                        "expected_dnf4_helper_sha256": hashlib.sha256(
                            helper.read_bytes()
                        ).hexdigest(),
                    },
                )

    def _native_rpm_package(self, package_name, revision):

        if package_name == "branespace":
            self.configure_update("rpm", revision=revision)
            self.digest = inventory_digest(inventory(self.app))

        # Retain native preparation/inspection diagnostics independently of the
        # temporary inert input, including on failure. Never install this RPM.
        retained = Path(tempfile.mkdtemp(prefix="brane-rpm-hook-package-", dir="/var/tmp"))
        print(f"Disposable RPM hook preparation: {retained}", flush=True)
        result = package.prepare(
            app=self.app,
            workspace=retained / "package",
            expected_sha256=self.digest,
            package_format="rpm",
            package_name=package_name,
            package_revision=revision,
        )
        identity = package.package_identity(result)
        self.assertTrue(result["dnf5_update_hook"])
        self.assertFalse(result["package_consumer_initialization_only"])
        for relative in (identity.dnf_plugin, identity.dnf_configuration):
            path = retained / "package/extracted" / relative.relative_to("/")
            self.assertEqual(path.stat().st_mode & 0o777, 0o644)
        arguments = dict(
            app=self.app,
            artifact=Path(result["package"]),
            package_format="rpm",
            package_name=package_name,
            package_revision=revision,
            expected_application_sha256=self.digest,
            expected_package_sha256=result["package_sha256"],
            expected_dnf_plugin_sha256=result["dnf_plugin_sha256"],
        )
        inspected = inspection.inspect_package(workspace=retained / "inspection", **arguments)
        self.assertEqual(inspected["dnf_plugin_sha256"], result["dnf_plugin_sha256"])
        self.assertFalse(inspected["publication_eligible"])
        if package_name == "branespace":
            installed = retained / "package/extracted" / identity.target.relative_to("/")
            self.assertEqual(
                (installed / "distribution.json").read_bytes(),
                (self.app / "distribution.json").read_bytes(),
            )
            self._native_repository(retained, arguments, identity)
            with self.assertRaises(ReleaseValidationError):
                inspection.inspect_package(
                    workspace=retained / "wrong-revision", **{**arguments, "package_revision": 3}
                )
            with self.assertRaises(ReleaseValidationError):
                inspection.inspect_package(
                    workspace=retained / "wrong-name",
                    **{**arguments, "package_name": "branespace-rd", "package_revision": None},
                )
        arguments["expected_dnf_plugin_sha256"] = "0" * 64
        with self.assertRaisesRegex(ReleaseValidationError, "file bytes differ"):
            inspection.inspect_package(workspace=retained / "wrong-hook", **arguments)
        self.assertTrue((retained / "wrong-hook/failure.json").is_file())

    def _native_repository(self, retained, arguments, identity):
        # Real signatures and archive checks, with inert application admission.
        # The temporary key is never an operator key or a publication trust root.
        key_home = self.root / "ephemeral-signing"
        key_home.mkdir(mode=0o700)
        gpg = ["/usr/bin/gpg", "--homedir", str(key_home), "--batch"]
        subprocess.run(
            [
                *gpg,
                "--pinentry-mode",
                "loopback",
                "--passphrase",
                "",
                "--quick-generate-key",
                "Branespace disposable repository test",
                "ed25519",
                "sign",
                "0",
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        listing = subprocess.check_output([*gpg, "--with-colons", "--list-keys"], timeout=10)
        fingerprint = next(
            row.split(b":")[9].decode() for row in listing.splitlines() if row.startswith(b"fpr:")
        )
        workspace = retained / "repository"
        with patch.object(repository, "_verify_release") as release:
            result = repository.prepare_repository(
                **arguments,
                workspace=workspace,
                signing_home=key_home,
                fingerprint=fingerprint,
                valid_until=int((datetime.now(UTC) + timedelta(hours=1)).timestamp()),
            )
        release.assert_called_once_with(self.app, workspace, self.digest)
        self.assertEqual(result["package"], identity.name)
        self.assertEqual(result["package_coordinates"], identity.record())
        self.assertFalse(result["release_qualified"])
        self.assertEqual(
            result["compatibility_sha256"],
            hashlib.sha256(
                (self.app / "release/shell-compatibility.json").read_bytes()
            ).hexdigest(),
        )
        self.assertFalse(result["publication_eligible"])
        self.assertFalse(result["uploaded"])
        package_format = arguments["package_format"]
        packaged = next(
            row for row in result["objects"] if row["path"].endswith("." + package_format)
        )
        if package_format == "deb":
            self.assertEqual(packaged["sha256"], arguments["expected_package_sha256"])
            architecture = result["architecture"]
            native_architecture = "arm64" if architecture == "arm64" else "amd64"
            index = (
                workspace
                / "public/staging/apt"
                / architecture
                / "dists/staging/main"
                / f"binary-{native_architecture}/Packages"
            )
            self.assertIn(
                f"Package: branespace\nVersion: {identity.deb_version}\n", index.read_text()
            )
            self.assertIn(
                f"X-Branespace-APT-Distribution: {apt_build.host_distribution()}\n",
                index.read_text(),
            )
        else:
            self.assertNotEqual(packaged["sha256"], arguments["expected_package_sha256"])
            self.assertTrue((workspace / "signed-inspection/inspection.json").is_file())
        (retained / "admission-fixture.json").write_text(
            json.dumps({"application_release_admission": "inert fixture", "qualified": False})
            + "\n"
        )

    def test_native_archive_payload_mutation_is_detected_and_retained(self):
        def corrupt(*args):
            artifact, extracted = self.fake_build(*args)
            (extracted / package.TARGET.relative_to("/") / "runtime/data.txt").write_bytes(
                b"stripped"
            )
            return artifact, extracted

        with (
            patch.object(package, "_deb", side_effect=corrupt),
            self.assertRaises(ReleaseValidationError),
        ):
            self.prepare()
        self.assertTrue((self.output / "failure.json").is_file())
        self.assertFalse((self.output / "preparation.json").exists())
        self.assertEqual(inventory(self.app), self.original)

    def test_output_reuse_and_rpm_macro_paths_fail_before_build(self):
        for output in (
            self.app,
            self.root / "bad%path",
            self.root / "bad;path",
            self.app / "output",
        ):
            self.output = output
            with (
                self.subTest(output=output),
                patch.object(package, "_deb") as build,
                self.assertRaises(ReleaseValidationError),
            ):
                self.prepare()
            build.assert_not_called()

    def test_no_root_package_preparation(self):
        with (
            patch.object(package.os, "getuid", return_value=0),
            self.assertRaises(ReleaseValidationError),
        ):
            self.prepare()
        self.assertFalse(self.output.exists())

    def test_timed_out_archive_step_retains_phase_without_retry(self):
        self.output.mkdir(mode=0o700)
        with (
            patch.object(
                package.subprocess, "run", side_effect=subprocess.TimeoutExpired("cpio", 180)
            ) as run,
            self.assertRaises(subprocess.TimeoutExpired),
        ):
            package._archive_command(["/usr/bin/cpio"], workspace=self.output, label="extract")
        run.assert_called_once()
        self.assertEqual(
            json.loads((self.output / "progress.json").read_text()),
            {"phase": "extract", "state": "failed"},
        )
