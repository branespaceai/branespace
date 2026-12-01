"""Check enterprise Linux application RPMs and their separately signed DNF4 helper."""

import hashlib
import json
import os
import platform
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from shell.package_managers.dnf4 import rpm as dnf4
from tests.unit.release.web_shell_delivery.linux.package_fixture import LinuxPackageFixture
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import CapturedProcessResult
from tools.web_shell.delivery import linux_package as package
from tools.web_shell.delivery import linux_package_inspection as inspection
from tools.web_shell.delivery.linux_package_payload import inventory, inventory_digest


class Dnf4PackageTests(LinuxPackageFixture, unittest.TestCase):
    def test_native_helper_compiler_has_time_for_all_three_cpp_sources(self):
        destination = self.root / "transaction.so"
        observed = {}

        def capture(command, *, label, timeout_seconds, **options):
            observed[label] = timeout_seconds
            if label == "dnf4-transaction-build":
                sources = [Path(arg).name for arg in command if arg.endswith(".cpp")]
                self.assertEqual(sources, ["operation.cpp", "manager_session.cpp", "rpm_stage.cpp"])
                self.assertEqual(command[-2:], ["-o", str(destination)])
                destination.touch()
            return CapturedProcessResult(0, b"", b"")

        with (
            patch.object(sys, "platform", "linux"),
            patch(
                "tools.web_shell.native.commands.run_captured_process_result", side_effect=capture
            ),
        ):
            dnf4.build.build_library(destination, workspace=self.root)
        self.assertEqual(observed.pop("dnf4-transaction-build"), 180)
        self.assertIn("dnf4-cleanup-build", observed)
        self.assertEqual(set(observed.values()), {30})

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
        with patch.object(
            platform, "freedesktop_os_release", return_value={"ID": "rhel", "VERSION_ID": "10.3"}
        ):
            for builder, payload, available in (
                ("x86_64", "x86_64", True),
                ("x86_64", "arm64", False),
                ("aarch64", "x86_64", False),
            ):
                with (
                    self.subTest(builder=builder, payload=payload),
                    patch.object(platform, "machine", return_value=builder),
                ):
                    facts = package.coordinates(
                        self.app, package_name="branespace", package_revision=1
                    )
                    facts.update(architecture=payload, glibc_minimum="2.39", systemd_minimum=257)
                    if available:
                        dnf4.select_distribution(facts)
                        self.assertEqual(facts["dnf_distribution"], "rhel/10.3")
                        self.assertTrue(dnf4.selected(facts))
                    else:
                        with self.assertRaises(ReleaseValidationError):
                            dnf4.select_distribution(facts)
                        self.assertNotIn("dnf_distribution", facts)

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
        expected_scope = "/".join(
            platform.freedesktop_os_release()[key] for key in ("ID", "VERSION_ID")
        )
        with self.assertRaisesRegex(ReleaseValidationError, f"{expected_scope} update feed"):
            package.prepare(
                app=self.app,
                workspace=self.root / "wrong-feed",
                expected_sha256=inventory_digest(inventory(self.app)),
                package_format="rpm",
                package_name="branespace",
                package_revision=1,
            )
        selection = self.app / "distribution.json"
        selection.unlink()
        if platform.machine() == "x86_64":
            stamp(1)
            foreign = json.loads(selection.read_bytes())
            foreign["linux_distribution"] = (
                "centos/10" if expected_scope == "rhel/10.3" else "rhel/10.3"
            )
            selection.write_text(json.dumps(foreign))
            with self.assertRaisesRegex(
                ReleaseValidationError, "configuration differs from the selected package"
            ):
                package.prepare(
                    app=self.app,
                    workspace=self.root / "foreign-distribution",
                    expected_sha256=inventory_digest(inventory(self.app)),
                    package_format="rpm",
                    package_name="branespace",
                    package_revision=1,
                )
            selection.unlink()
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
