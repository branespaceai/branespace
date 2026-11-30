import gzip
import hashlib
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.delivery import linux_repository as repository
from tools.web_shell.delivery.linux_package_payload import inventory, inventory_digest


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
        (public / "indirect").symlink_to(artifact)
        with self.assertRaises(ReleaseValidationError):
            repository._publication_plan(public)
