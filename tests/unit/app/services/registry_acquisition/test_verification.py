import copy
import io
import unittest
from zipfile import ZIP_DEFLATED, ZipFile

from branespace.app.runtime.registry_acquisition.archive import verify_archive
from branespace.app.runtime.registry_acquisition.profile import (
    AcquisitionRejected,
    digest,
    encode,
    release_document,
)
from branespace.app.runtime.registry_acquisition.transport import RegistryFetcher
from branespace.app.runtime.registry_acquisition.verification import (
    VerifiedRepository,
    verify_bootstrap,
)

from .repository_fixture import (
    METADATA,
    PLUGIN,
    REGISTRY,
    VERSION,
    SignedRepository,
    example_package,
)


class PackageVerificationTests(unittest.TestCase):
    def test_community_license_profile_preserves_v1_and_inert_package_validation(self):
        raw, original, _ = example_package()
        for license_id in (
            "AGPL-3.0-only",
            "Apache-2.0",
            "BSD-2-Clause",
            "BSD-3-Clause",
            "ISC",
            "MIT",
            "MPL-2.0",
        ):
            with self.subTest(license_id=license_id):
                release = copy.deepcopy(original)
                release["profile"] = "branespace.registry.package.v2"
                release["license"] = license_id
                verified = release_document(
                    encode(release), registry_id=REGISTRY, plugin_id=PLUGIN, version=VERSION
                )
                self.assertEqual(verified["license"], license_id)
                verify_archive(raw, verified)
        original["license"] = "MIT"
        with self.assertRaises(AcquisitionRejected):
            release_document(
                encode(original), registry_id=REGISTRY, plugin_id=PLUGIN, version=VERSION
            )

    def test_community_license_profile_rejects_ambiguous_or_unbounded_values(self):
        _, original, _ = example_package()
        original["profile"] = "branespace.registry.package.v2"
        for value in (
            None,
            [],
            {},
            "",
            " MIT",
            "MIT OR Apache-2.0",
            "LicenseRef-private",
            "A" * 129,
            "MIT\n",
            "../MIT",
        ):
            with self.subTest(value=value), self.assertRaises(AcquisitionRejected):
                release = copy.deepcopy(original)
                release["license"] = value
                release_document(
                    encode(release), registry_id=REGISTRY, plugin_id=PLUGIN, version=VERSION
                )

    def test_real_http_signed_acquisition_and_inert_archive(self):
        repository = SignedRepository()
        verify_bootstrap(repository.bootstrap, digest(repository.bootstrap))
        with (
            repository.serve() as origin,
            VerifiedRepository(
                bootstrap=repository.bootstrap,
                retained={},
                high_water={},
                fetcher=RegistryFetcher(origin, allow_test_loopback=True),
            ) as verified,
        ):
            verified.refresh()
            raw, release = verified.release(registry_id=REGISTRY, plugin_id=PLUGIN, version=VERSION)
            self.assertEqual(raw, encode(repository.release))
            self.assertEqual(
                verify_archive(verified.package(release), release), repository.contents
            )
            self.assertEqual(set(verified.high_water), {"root", "timestamp", "snapshot", "targets"})

    def test_expired_or_invalid_signature_rejected(self):
        for failure in ("expired", "signature"):
            with self.subTest(failure=failure):
                repository = SignedRepository()
                if failure == "expired":
                    repository.publish(expired=True)
                else:
                    other = SignedRepository()
                    repository.files[METADATA + "timestamp.json"] = other.files[
                        METADATA + "timestamp.json"
                    ]
                with (
                    repository.serve() as origin,
                    VerifiedRepository(
                        bootstrap=repository.bootstrap,
                        retained={},
                        high_water={},
                        fetcher=RegistryFetcher(origin, allow_test_loopback=True),
                    ) as verified,
                    self.assertRaises(AcquisitionRejected),
                ):
                    verified.refresh()

    def test_rollback_and_missing_cache_do_not_reset_history(self):
        repository = SignedRepository()
        old_files = dict(repository.files)
        repository.publish(version=2)
        with repository.serve() as origin:
            with VerifiedRepository(
                bootstrap=repository.bootstrap,
                retained={},
                high_water={},
                fetcher=RegistryFetcher(origin, allow_test_loopback=True),
            ) as verified:
                verified.refresh()
                retained, high_water = verified.blobs, verified.high_water
            with self.assertRaises(AcquisitionRejected):
                VerifiedRepository(
                    bootstrap=repository.bootstrap,
                    retained={},
                    high_water=high_water,
                    fetcher=RegistryFetcher(origin, allow_test_loopback=True),
                )
            repository.files = old_files
            with (
                VerifiedRepository(
                    bootstrap=repository.bootstrap,
                    retained=retained,
                    high_water=high_water,
                    fetcher=RegistryFetcher(origin, allow_test_loopback=True),
                ) as verified,
                self.assertRaises(AcquisitionRejected),
            ):
                verified.refresh()

    def test_package_tampering_and_noncanonical_archives_rejected(self):
        raw, release, contents = example_package()
        self.assertEqual(verify_archive(raw, release), contents)
        archives = [raw + b"trailer", b"preamble" + raw, raw[:-1], raw.replace(b"Test.", b"Wrong")]
        compressed = io.BytesIO()
        with ZipFile(compressed, "w", compression=ZIP_DEFLATED) as archive:
            for name, data in contents.items():
                archive.writestr(name, data)
        archives.append(compressed.getvalue())
        for mutated in archives:
            descriptor = copy.deepcopy(release)
            descriptor["package"].update(sha256=digest(mutated), sizeBytes=len(mutated))
            with self.subTest(length=len(mutated)), self.assertRaises(AcquisitionRejected):
                verify_archive(mutated, descriptor)

    def test_signed_inventory_rejects_traversal_and_case_collisions(self):
        _, release, _ = example_package()
        for name in ("../escape", "/escape", "a\\b", "a:b", "a/./b", "a//b", "PLUGIN.JSON"):
            mutated = copy.deepcopy(release)
            mutated["files"].append({"path": name, "sha256": "0" * 64, "sizeBytes": 0})
            mutated["files"].sort(key=lambda item: item["path"])
            with self.subTest(name=name), self.assertRaises(AcquisitionRejected):
                release_document(
                    encode(mutated), registry_id=REGISTRY, plugin_id=PLUGIN, version=VERSION
                )

    def test_remote_http_is_not_a_runtime_option(self):
        with self.assertRaises(AcquisitionRejected):
            RegistryFetcher("http://127.0.0.1:8000")
        with self.assertRaises(AcquisitionRejected):
            RegistryFetcher("http://registry.invalid", allow_test_loopback=True)

    def test_wrong_bootstrap_confirmation_rejected(self):
        repository = SignedRepository()
        with self.assertRaises(AcquisitionRejected):
            verify_bootstrap(repository.bootstrap, "0" * 64)

    def test_malformed_compatibility_and_noncanonical_release_rejected(self):
        _, release, _ = example_package()
        for value in ([{}], [None], ["darwin", "darwin"], "darwin", []):
            changed = copy.deepcopy(release)
            changed["compatibility"]["platforms"] = value
            with self.subTest(value=value), self.assertRaises(AcquisitionRejected):
                release_document(
                    encode(changed), registry_id=REGISTRY, plugin_id=PLUGIN, version=VERSION
                )
        with self.assertRaises(AcquisitionRejected):
            release_document(
                encode(release) + b"\n", registry_id=REGISTRY, plugin_id=PLUGIN, version=VERSION
            )
