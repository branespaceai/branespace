import gzip
import hashlib
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.inspection.application_updates import Distribution
from shell.package_managers.dnf4 import history
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.delivery import linux_repository as repository
from tools.web_shell.delivery.linux_coordinates import PackageCoordinates
from tools.web_shell.delivery.linux_package_payload import inventory, inventory_digest
from tools.web_shell.delivery.linux_repository import channel_origin
from tools.web_shell.package_apt.predecessor import (
    AptPredecessor,
    HistoricalPackage,
    load_predecessor,
)


class LinuxRepositoryPreparationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(
            self.enterContext(tempfile.TemporaryDirectory(prefix="brane-feed-"))
        ).resolve()
        self.root.chmod(0o700)
        self.app = self.root / "app"
        self.app.mkdir(mode=0o700)
        self.key = self.root / "key"
        self.key.mkdir(mode=0o700)
        self.workspace = self.root / "repository"
        self.facts = {
            "architecture": "arm64",
            "glibc_minimum": "2.41",
            "systemd_minimum": 257,
            "apt_distribution": "debian/13",
            "apt_native_requirements": ["libapt-pkg7.0 (>= 3.0~)", "libarchive13t64 (>= 3.7.4)"],
        }

    def prepare(self, **overrides):
        arguments = {
            "app": self.app,
            "artifact": self.root / "input.deb",
            "workspace": self.workspace,
            "package_format": "deb",
            "expected_application_sha256": "a" * 64,
            "expected_package_sha256": "b" * 64,
            "signing_home": self.key,
            "fingerprint": "A" * 40,
            "valid_until": int((datetime.now(UTC) + timedelta(hours=1)).timestamp()),
            **overrides,
        }
        with patch.object(repository.sys, "platform", "linux"):
            return repository.prepare_repository(**arguments)

    def test_failed_package_or_release_admission_never_reaches_the_signing_key(self):
        for failure in ("package", "release"):
            self.workspace = self.root / failure
            with (
                patch.object(repository, "inspect_package", return_value=self.facts) as archive,
                patch.object(repository, "_verify_release") as release,
                patch.object(repository, "run_step") as native,
            ):
                (archive if failure == "package" else release).side_effect = ReleaseValidationError(
                    "fixture rejection"
                )
                with self.assertRaises(ReleaseValidationError):
                    self.prepare()
                native.assert_not_called()
                if failure == "package":
                    release.assert_not_called()
                self.assertTrue((self.workspace / "failure.json").exists())
                self.assertFalse((self.workspace / "public").exists())

    def test_original_predecessors_require_independent_pins_and_actual_admission(self):
        old = self.root / "repository.json"
        previous = PackageCoordinates("branespace", "0.1.0", 1)
        current = PackageCoordinates("branespace", "0.1.0", 2)
        for fmt, field, distro, reader, options in (
            ("deb", "apt_distribution", "debian/13", load_predecessor, {"channel": "production"}),
            (
                "rpm",
                "dnf_distribution",
                "centos/10",
                history.load_predecessor,
                {"verify_key": self.fail, "verify_rpm": self.fail},
            ),
        ):
            facts = {
                field: distro,
                "architecture": "arm64",
                "package_coordinates": current.record(),
            }
            selected = dict(
                facts,
                package_coordinates=previous.record(),
                package="branespace",
                channel="production",
                fingerprint="A" * 40,
                package_format=fmt,
                archive_payload_verified=True,
                release_admission_executed=True,
            )
            for change in (
                {},  # The unmodified report gets the wrong independent pin.
                {"package_coordinates": current.record()},
                {"architecture": "x86_64"},
                {field: "ubuntu/24.04"},
                {"fingerprint": "B" * 40},
                {"channel": "staging"},
                {"package_format": "rpm" if fmt == "deb" else "deb"},
                {"archive_payload_verified": False},
                {"release_admission_executed": False, "historical_admission": "unknown"},
                {"release_admission_executed": 1},
            ):
                body = json.dumps(selected | change).encode()
                old.write_bytes(body)
                pin = hashlib.sha256(body).hexdigest() if change else "0" * 64
                with (
                    self.subTest(fmt=fmt, change=change),
                    self.assertRaises(ReleaseValidationError),
                ):
                    reader(
                        old, pin, facts=facts, fingerprint="A" * 40, work=self.workspace, **options
                    )
                self.assertFalse(self.workspace.exists())

    def test_production_signers_require_distinct_independent_channel_pins(self):
        pins = self.root / "channel-keys.json"
        production = {"origin": "https://branespace.ai", "fingerprint": "A" * 40}
        staging = {"origin": "https://stage.example", "fingerprint": "B" * 40}
        good = json.dumps({"production": production, "staging": staging}).encode()
        pins.write_bytes(good)
        digest = hashlib.sha256(good).hexdigest()
        self.assertEqual(channel_origin("production", "A" * 40, pins, digest), production["origin"])
        self.assertEqual(channel_origin("staging", "B" * 40, pins, digest), staging["origin"])
        for key, path, expected in (
            ("A" * 40, None, None),
            ("A" * 40, pins, "0" * 64),
            ("B" * 40, pins, digest),
        ):
            with self.subTest(expected=expected), self.assertRaises(ReleaseValidationError):
                channel_origin("production", key, path, expected)
        for data in (
            good.replace(b"B" * 40, b"A" * 40),
            good.replace(b"https://branespace.ai", b"http://branespace.ai"),
            good.replace(b'"production":', b'"production": {}, "production":'),
        ):
            pins.write_bytes(data)
            with self.assertRaises(ReleaseValidationError):
                channel_origin("production", "A" * 40, pins, hashlib.sha256(data).hexdigest())

    def test_production_requires_the_matching_installed_distribution_before_signing(self):
        pins = self.root / "channel-keys.json"
        pins.write_text(
            json.dumps(
                {
                    "staging": {"origin": "https://stage.example", "fingerprint": "B" * 40},
                    "production": {"origin": "https://branespace.ai", "fingerprint": "A" * 40},
                }
            )
        )
        options = dict(
            channel="production",
            channel_pins=pins,
            expected_channel_pins_sha256=hashlib.sha256(pins.read_bytes()).hexdigest(),
        )
        with self.assertRaisesRegex(ReleaseValidationError, "versioned branespace"):
            self.prepare(**options)
        facts = dict(
            self.facts,
            package_coordinates=PackageCoordinates("branespace", "0.1.0", 1).record(),
            compatibility_sha256="c" * 64,
        )
        selection = dict(
            origin="https://branespace.ai",
            channel="production",
            track="stable",
            platform="linux",
            architecture="arm64",
            installation_owner="apt",
            version="0.1.0",
            revision=1,
            compatibility_sha256="sha256:" + "c" * 64,
            configuration_sha256="d" * 64,
            linux_distribution="debian/13",
        )
        for index, differences in enumerate(
            (
                None,
                {"origin": "https://stage.example"},
                {"channel": "staging"},
                {"architecture": "x86_64"},
                {"installation_owner": "dnf"},
                {"revision": 2},
                {"version": "0.1.1"},
                {"compatibility_sha256": "sha256:" + "0" * 64},
                {"linux_distribution": None},
                {"linux_distribution": "ubuntu/24.04"},
                {},
            )
        ):
            self.workspace = self.root / f"feed-{index}"
            distribution = (
                None if differences is None else Distribution(**(selection | differences))
            )
            with (
                self.subTest(differences=differences),
                patch.object(repository, "inspect_package", return_value=facts),
                patch.object(repository, "read_distribution", return_value=distribution),
                patch.object(
                    repository,
                    "_verify_release",
                    side_effect=ReleaseValidationError("admission check"),
                ) as verify,
                patch.object(repository, "run_step") as native,
                self.assertRaisesRegex(
                    ReleaseValidationError,
                    "admission check" if differences == {} else "distribution differs",
                ),
            ):
                self.prepare(package_name="branespace", package_revision=1, **options)
            self.assertEqual(verify.called, differences == {})
            native.assert_not_called()

    def test_release_verification_requires_exact_result_and_no_instance_creation(self):
        digest = inventory_digest(inventory(self.app))
        for answer, creates_home in (
            (b'{"state":"failed"}', False),
            (b'{"state":"verified","extra":true}', False),
            (b'{"state":"verified"}', True),
        ):

            def native(command, *, response=answer, create=creates_home, **_):
                if create:
                    Path(command[-1]).mkdir(mode=0o700)
                return response

            with (
                patch.object(repository, "run_step", side_effect=native),
                self.assertRaises(ReleaseValidationError),
            ):
                repository._verify_release(self.app, self.root, digest)

    def test_custody_expiry_and_native_macro_inputs_fail_before_commands(self):
        for overrides in (
            {"valid_until": 1},
            {"fingerprint": "A" * 16},
            {"fingerprint": "A" * 40 + "\n"},
            {"workspace": self.key / "output"},
            {"signing_home": self.app},
            {"workspace": self.root / "native%macro"},
        ):
            with (
                patch.object(repository, "inspect_package") as inspect,
                self.assertRaises(ReleaseValidationError),
            ):
                self.prepare(**overrides)
            inspect.assert_not_called()
        self.key.chmod(0o755)
        with (
            patch.object(repository, "inspect_package") as inspect,
            self.assertRaises(ReleaseValidationError),
        ):
            self.prepare()
        inspect.assert_not_called()

    def test_one_pinned_public_identity_allows_subkeys_but_not_another_root(self):
        listing = f"pub:::::::::\nfpr:::::::::{'A' * 40}:\nsub:::::::::\nfpr:::::::::{'B' * 40}:\n".encode()
        repository._key_identity(listing, "A" * 40)
        for contents in (
            b"",
            listing.replace(b"A", b"C"),
            listing + listing,
            b"sub:\nfpr:::::::::" + b"A" * 40,
        ):
            with self.assertRaises(ReleaseValidationError):
                repository._key_identity(contents, "A" * 40)

    def test_rpm_verification_uses_armored_key_and_rejects_unsigned_success(self):
        key = self.root / "public.asc"
        key.write_bytes(b"binary key fixture")
        with patch.object(repository, "run_step") as run, self.assertRaises(ReleaseValidationError):
            repository._verify_rpm(self.root / "package.rpm", key, self.root)
        run.assert_not_called()
        key.write_bytes(b"-----BEGIN PGP PUBLIC KEY BLOCK-----\nfixture\n")
        with (
            patch.object(
                repository, "run_step", side_effect=[b"", b"", b"package.rpm: digests OK\n"]
            ) as run,
            self.assertRaisesRegex(ReleaseValidationError, "did not confirm a signature"),
        ):
            repository._verify_rpm(self.root / "package.rpm", key, self.root)
        self.assertEqual(run.call_args_list[1].args[0][-2:], ["--import", str(key)])

    def test_enterprise_helper_inputs_cannot_substitute_for_another_rpm_or_key(self):
        pins = self.root / "channel-keys.json"
        pins.write_text(
            json.dumps(
                {
                    "staging": {"origin": "https://stage.example", "fingerprint": "B" * 40},
                    "production": {"origin": "https://branespace.ai", "fingerprint": "A" * 40},
                }
            )
        )
        options = dict(
            channel="production",
            channel_pins=pins,
            package_name="branespace",
            package_revision=1,
            package_format="rpm",
            expected_channel_pins_sha256=hashlib.sha256(pins.read_bytes()).hexdigest(),
        )
        pair = dict(
            dnf4_helper_artifact=self.root / "helper.rpm",
            expected_dnf4_helper_sha256="1" * 64,
            expected_dnf4_library_sha256="2" * 64,
        )
        cases = (
            {"expected_dnf4_library_sha256": None},
            {"expected_dnf4_helper_sha256": "short"},
            {"dnf4_helper_artifact": None},
            {"package_format": "deb"},
            {"expected_dnf_plugin_sha256": "3" * 64},
            {"channel": "staging", "channel_pins": None, "expected_channel_pins_sha256": None},
        )
        for i, changes in enumerate(cases):
            self.workspace = self.root / f"bad-pair-{i}"
            with (
                self.subTest(changes=changes),
                patch.object(repository, "inspect_package") as inspect,
                patch.object(repository, "run_step") as native,
                self.assertRaises(ReleaseValidationError),
            ):
                self.prepare(**(options | pair | changes))
            inspect.assert_not_called()
            native.assert_not_called()
        unsigned = self.root / "input.rpm"
        unsigned.write_bytes(b"changed after inspection")
        with (
            patch.object(repository, "run_step") as native,
            self.assertRaises(ReleaseValidationError),
        ):
            repository._sign_rpm(
                unsigned,
                "1" * 64,
                packages=self.root,
                workspace=self.root / "sign",
                signing_home=self.key,
                fingerprint="A" * 40,
                public_key=self.root / "key.asc",
            )
        native.assert_not_called()

        # A DNF upgrade must carry both signed roles for each earlier revision.
        def primary(revision):
            result = ET.Element(history.COMMON + "metadata", packages="2")
            evr = {"epoch": "0", "ver": "0.1.0", "rel": revision}
            for name in ("branespace", history.HELPER):
                digest = hashlib.sha256((name + revision).encode()).hexdigest()
                row = ET.SubElement(result, history.COMMON + "package", type="rpm")
                ET.SubElement(row, history.COMMON + "name").text = name
                ET.SubElement(row, history.COMMON + "arch").text = "aarch64"
                ET.SubElement(row, history.COMMON + "version", evr)
                ET.SubElement(
                    row, history.COMMON + "checksum", type="sha256", pkgid="YES"
                ).text = digest
                ET.SubElement(row, history.COMMON + "size", package="96")
                ET.SubElement(row, history.COMMON + "location", href=f"packages/{digest}.rpm")
                requires = ET.SubElement(
                    ET.SubElement(row, history.COMMON + "format"), history.RPM + "requires"
                )
                if name == "branespace":
                    ET.SubElement(
                        requires,
                        history.RPM + "entry",
                        name=history.HELPER + "(aarch-64)",
                        flags="EQ",
                        **evr,
                    )
            return result

        rows = primary("2")
        rows.extend(primary("1"))
        rows.set("packages", "4")
        self.assertEqual(len(history.signed_pairs(rows, "0.1.0", 2, "aarch64")), 4)
        for label in (
            "different OS architecture",
            "missing older helper",
            "wrong helper EVR",
            "added unrelated package",
        ):
            tree = ET.fromstring(ET.tostring(rows))
            if label == "different OS architecture":
                tree[0].find(history.COMMON + "arch").text = "x86_64"
            elif label == "missing older helper":
                tree.remove(tree[-1])
                tree.set("packages", "3")
            elif label == "wrong helper EVR":
                tree[0].find(".//" + history.RPM + "entry").set("rel", "1")
            else:
                tree[-1].find(history.COMMON + "name").text = "other"
            with self.subTest(label=label), self.assertRaises(ReleaseValidationError):
                history.signed_pairs(tree, "0.1.0", 2, "aarch64")
        for options in (
            {"dnf_predecessor_repository": self.root / "old.json"},
            {"expected_dnf_predecessor_sha256": "1" * 64},
        ):
            with (
                self.subTest(options=options),
                self.assertRaisesRegex(ReleaseValidationError, "original enterprise DNF report"),
            ):
                self.prepare(**options)

    def test_apt_catalog_binds_package_bytes_expiry_and_content_addressed_indexes(self):
        root = self.root / "public/staging/apt/arm64"
        root.mkdir(parents=True)
        package_bytes = b"selected native package"
        artifact = self.root / "input.deb"
        artifact.write_bytes(package_bytes)
        issued = datetime(2026, 10, 19, tzinfo=UTC)
        release = repository._apt_catalog(
            root, artifact, self.facts, issued, issued + timedelta(hours=2)
        )
        self.assertIn("Valid-Until: Mon, 19 Oct 2026 02:00:00 GMT", release.read_text())
        self.assertIn("Acquire-By-Hash: yes", release.read_text())
        digest = hashlib.sha256(package_bytes).hexdigest()
        self.assertEqual((root / f"pool/{digest}.deb").read_bytes(), package_bytes)
        index = release.parent / "main/binary-arm64/Packages"
        self.assertIn(f"Filename: pool/{digest}.deb\n", index.read_text())
        self.assertIn("libapt-pkg7.0 (>= 3.0~), libarchive13t64 (>= 3.7.4)", index.read_text())
        compressed = index.with_name("Packages.gz")
        self.assertEqual(gzip.decompress(compressed.read_bytes()), index.read_bytes())
        for path in (index, compressed):
            sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertEqual(
                (path.parent / "by-hash/SHA256" / sha256).read_bytes(), path.read_bytes()
            )
            self.assertIn(f" {sha256} {path.stat().st_size} ", release.read_text())
        public = self.root / "public"
        plan = repository._publication_plan(public)
        ranks = {"immutable": 0, "index-alias": 1, "catalog": 2}
        self.assertEqual(
            [ranks[row["role"]] for row in plan], sorted(ranks[row["role"]] for row in plan)
        )
        for row in plan:
            self.assertEqual(
                hashlib.sha256((public / row["path"]).read_bytes()).hexdigest(), row["sha256"]
            )
        # A previously fetched bootstrap can still request its exact version and both
        # historical by-hash URLs when the current feed selects the newer revision.
        pair = self.root / "paired"
        pair.mkdir()
        newer = self.root / "new.deb"
        newer.write_bytes(b"second native package")
        previous_root = self.root / "older"
        previous_root.mkdir()
        old_release = repository._apt_catalog(
            previous_root,
            artifact,
            {
                **self.facts,
                "package_coordinates": PackageCoordinates("branespace", "0.1.0", 1).record(),
            },
            issued,
            issued + timedelta(hours=2),
            channel="production",
        )
        old_index = old_release.parent / "main/binary-arm64/Packages"

        def capture_prior(index_path, artifacts):
            by_hash = {
                p.name: p.read_bytes() for p in (index_path.parent / "by-hash/SHA256").iterdir()
            }
            return AptPredecessor(artifacts, index_path.read_bytes(), by_hash)

        old_package = HistoricalPackage(artifact, "0.1.0-1", digest)
        previous = capture_prior(old_index, (old_package,))
        next_release = repository._apt_catalog(
            pair,
            newer,
            {
                **self.facts,
                "package_coordinates": PackageCoordinates("branespace", "0.1.0", 2).record(),
            },
            issued,
            issued + timedelta(hours=2),
            channel="production",
            predecessor=previous,
        )
        next_index = next_release.parent / "main/binary-arm64/Packages"
        self.assertTrue(next_index.read_bytes().endswith(previous.packages))
        self.assertEqual(next_index.read_bytes().count(b"\n\n"), 2)
        self.assertIn(b"Version: 0.1.0-2\n", next_index.read_bytes())
        self.assertIn(b"Version: 0.1.0-1\n", next_index.read_bytes())
        self.assertEqual(
            gzip.decompress(next_index.with_suffix(".gz").read_bytes()), next_index.read_bytes()
        )
        self.assertEqual((pair / f"pool/{digest}.deb").read_bytes(), package_bytes)
        for contents in (
            previous.packages,
            old_index.with_suffix(".gz").read_bytes(),
            next_index.read_bytes(),
            next_index.with_suffix(".gz").read_bytes(),
        ):
            hashed = next_index.parent / "by-hash/SHA256" / hashlib.sha256(contents).hexdigest()
            self.assertEqual(hashed.read_bytes(), contents)
        third = self.root / "third"
        third.mkdir()
        latest = self.root / "third.deb"
        latest.write_bytes(b"third native package")
        next_package = HistoricalPackage(
            newer, "0.1.0-2", hashlib.sha256(newer.read_bytes()).hexdigest()
        )
        second = capture_prior(next_index, (next_package, old_package))
        latest_release = repository._apt_catalog(
            third,
            latest,
            self.facts
            | {"package_coordinates": PackageCoordinates("branespace", "0.1.0", 3).record()},
            issued,
            issued + timedelta(hours=2),
            channel="production",
            predecessor=second,
        )
        index3 = latest_release.parent / "main/binary-arm64/Packages"
        self.assertTrue(index3.read_bytes().endswith(next_index.read_bytes()))
        self.assertEqual(index3.read_bytes().count(b"\n\n"), 3)
        for pkg in (old_package, next_package):
            self.assertEqual(
                (third / f"pool/{pkg.sha256}.deb").read_bytes(), pkg.package.read_bytes()
            )
        self.assertEqual(len(tuple((index3.parent / "by-hash/SHA256").iterdir())), 6)
        for digest, contents in second.by_hash.items():
            self.assertEqual((index3.parent / "by-hash/SHA256" / digest).read_bytes(), contents)
        stable = public / "production/apt/debian/13/arm64"
        stable.mkdir(parents=True)
        catalog = repository._apt_catalog(
            stable, artifact, self.facts, issued, issued + timedelta(hours=2), channel="production"
        )
        self.assertEqual(catalog.relative_to(stable).as_posix(), "dists/production/Release")
        self.assertIn("Suite: production\nCodename: production\n", catalog.read_text())
        self.assertIn("X-Branespace-APT-Distribution: debian/13\n", catalog.read_text())
        (public / "indirect").symlink_to(artifact)
        with self.assertRaises(ReleaseValidationError):
            repository._publication_plan(public)
