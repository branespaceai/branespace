import contextlib
import copy
import gzip
import hashlib
import io
import json
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import ThreadingTCPServer
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from branespace.app.cli.main import main
from branespace.app.runtime.desktop import files as desktop_files
from branespace.app.runtime.desktop.files import DesktopServiceError
from branespace.app.runtime.inspection import application_updates as updates
from branespace.app.runtime.web_shell.runtime_support import FEATURES, RuntimeHost

HOST = RuntimeHost("macos", "26.0", "arm64", "CPython", "3.14.0")
PROFILE = {
    "architecture": "arm64",
    "python": {"implementation": "cpython", "version": "3.14.1"},
    "operating_system": {
        "name": "macos",
        "versions": {"minimum": "14.0", "maximum_exclusive": "30.0"},
    },
    "service": {"manager": "launchd", "scope": "user-login"},
    "browser": {
        "name": "safari",
        "versions": {"minimum": "17.0", "maximum_exclusive": "30.0"},
        "required_features": FEATURES,
    },
}


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def digest(raw):
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def release(version="1.1.0", revision=1):
    return {
        "version": version,
        "revision": revision,
        "compatibility_sha256": "sha256:" + "a" * 64,
        "support_profile": copy.deepcopy(PROFILE),
        "installation_owner": "direct",
        "delivery": {
            "path": f"/downloads/{version}/macos-14.0/arm64/{revision}/Branespace.dmg",
            "sha256": "sha256:" + "b" * 64,
            "bytes": 1000,
        },
        "package_version": None,
    }


def linux_release(owner, arch, path):
    candidate = release()
    candidate.update(installation_owner=owner, package_version="1.1.0-1")
    candidate["delivery"]["path"] = path
    profile = candidate["support_profile"]
    profile["architecture"] = arch
    profile["operating_system"] = {
        "name": "linux",
        "versions": {"minimum": "5.4", "maximum_exclusive": "7.0"},
        "libc": {"family": "glibc", "minimum": "2.28"},
    }
    profile["service"] = {"manager": "systemd", "scope": "user-login", "minimum": 252}
    profile["browser"]["name"] = "chrome"
    return candidate


def index(*releases, **fields):
    return encoded(
        {
            "schema": "branespace.application_updates.v1",
            "channel": "staging",
            "track": "stable",
            "platform": "macos",
            "architecture": "arm64",
            "releases": list(releases),
            **fields,
        }
    )


def configured(test, origin="https://releases.example.test"):
    directory = tempfile.TemporaryDirectory(prefix="brane-update-check-")
    test.addCleanup(directory.cleanup)
    root = Path(directory.name).resolve() / "application"
    desktop_files.directory(root, private=True, create=True)
    desktop_files.directory(root / "release", private=True, create=True)
    lock = encoded(
        {
            "schema_id": "branespace.release_compatibility_lock.v1",
            "schema_version": 1,
            "release": {"version": "1.0.0"},
        }
    )
    record = encoded(
        {
            "schema_id": "branespace.web_shell_compatibility.v2",
            "schema_version": 2,
            "core": {"compatibility_lock_sha256": digest(lock)},
            "envelope": {
                "operating_system": {"name": "macos", "architecture": "arm64", "version": "26.0"}
            },
        }
    )
    desktop_files.write_bytes(root / "release/compatibility-lock.json", lock)
    desktop_files.write_bytes(root / "release/shell-compatibility.json", record)
    desktop_files.write_bytes(
        root / "desktop.json",
        encoded({"schema": "branespace.desktop_app.v1", "compatibility_sha256": digest(record)}),
    )
    config = {
        "schema": "branespace.application_distribution.v1",
        "origin": origin,
        "channel": "staging",
        "track": "stable",
        "platform": "macos",
        "architecture": "arm64",
        "installation_owner": "direct",
        "version": "1.0.0",
        "revision": 1,
        "compatibility_sha256": digest(record),
    }
    desktop_files.write_bytes(root / "distribution.json", encoded(config))
    return root, config, updates.read_distribution(root)


class UpdateSelectionTests(unittest.TestCase):
    def setUp(self):
        self.root, self.config, self.distribution = configured(self)

    def test_about_reads_only_this_runtime_and_its_matching_distribution(self):
        runtime = str(self.root / "runtime")
        with (
            patch.object(updates.sys, "prefix", runtime),
            patch.object(updates.sys, "base_prefix", runtime),
            patch.object(updates, "__version__", self.config["version"]),
            patch.object(updates, "fetch_index", side_effect=AssertionError("unexpected network")),
        ):
            self.assertEqual(updates.installed_package_label(), "1.0.0 (build 1)")
            with patch.object(updates.sys, "prefix", str(self.root / "venv")):
                self.assertIsNone(updates.installed_package_label())
            with patch.object(updates, "__version__", "2.0.0"):
                self.assertIsNone(updates.installed_package_label())
            (self.root / "release/shell-compatibility.json").write_bytes(b"{}")
            self.assertIsNone(updates.installed_package_label())
            (self.root / "distribution.json").unlink()
            self.assertIsNone(updates.installed_package_label())

    def test_package_labels_match_the_native_owner(self):
        for owner, version, expected in (
            ("apt", "0.1.0", "0.1.0-5"),
            ("dnf", "0.1.0", "0.1.0-5"),
            ("apt", "0.1.0rc2", "0.1.0~rc2-5"),
            ("homebrew", "0.1.0", "0.1.0,5"),
            ("chocolatey", "0.1.0", "0.1.0.5"),
            ("chocolatey", "0.1.0rc2", "0.1.0-rc0002r0005"),
            ("direct", "0.1.0", None),
        ):
            with self.subTest(owner=owner, version=version):
                self.assertEqual(updates._package_version(owner, version, 5), expected)

    def test_native_selection_rechecks_exact_offer_and_never_reselects_changed_bytes(self):
        offered = release()
        with (
            patch.object(updates.runtime_support, "current_host", return_value=HOST),
            patch.object(updates, "fetch_index", return_value=index(offered)) as fetch,
        ):
            shown = updates.check(self.root)
            selected = updates.select_update(self.root, expected_proposal=shown["proposal_sha256"])
            self.assertEqual(selected["status"], "selected")
            self.assertEqual(selected["candidate"], offered)
            self.assertEqual(selected["distribution"]["origin"], self.distribution.origin)
            offered["delivery"]["sha256"] = "sha256:" + "c" * 64
            fetch.return_value = index(offered)
            changed = updates.select_update(self.root, expected_proposal=shown["proposal_sha256"])
            self.assertEqual(
                changed,
                {
                    "state": "update_selection",
                    "status": "failed",
                    "reason": "update_selection_changed",
                },
            )
            self.assertNotIn("candidate", changed)

    def test_selection_requires_an_explicit_observation_before_network(self):
        with patch.object(updates, "fetch_index", side_effect=AssertionError("unexpected request")):
            for expected in (None, "", "a" * 63, "A" * 64, True):
                result = updates.select_update(self.root, expected_proposal=expected)
                self.assertEqual(result["reason"], "update_selection_changed")

    def test_selection_does_not_open_instance_paths(self):
        from argparse import Namespace
        from contextlib import redirect_stdout
        from io import StringIO

        from branespace.app.cli.commands.desktop import application as cli

        output = StringIO()
        with (
            patch.object(updates.runtime_support, "current_host", return_value=HOST),
            patch.object(updates, "fetch_index", return_value=index(release())),
            patch.object(
                cli, "paths_for", side_effect=AssertionError("instance must stay untouched")
            ),
        ):
            shown = updates.check(self.root)
            args = Namespace(
                action="select-update",
                resources=self.root,
                expected_update=shown["proposal_sha256"],
            )
            with redirect_stdout(output):
                self.assertEqual(cli.run_app_command(args), 0)
        self.assertEqual(json.loads(output.getvalue())["status"], "selected")

    def test_higher_version_and_same_version_packaging_revision_are_offered(self):
        for offered in (release(), release("1.0.0", 2)):
            with self.subTest(offered=offered["version"]):
                self.assertEqual(
                    updates.select_candidate(index(offered), self.distribution, HOST), offered
                )

    def test_old_equal_and_incompatible_versions_are_not_offered(self):
        incompatible = release("3.0.0")
        incompatible["support_profile"]["operating_system"]["versions"]["minimum"] = "27.0"
        incompatible["delivery"]["path"] = incompatible["delivery"]["path"].replace(
            "macos-14.0", "macos-27.0"
        )
        self.assertIsNone(
            updates.select_candidate(
                index(release("0.9.0"), release("1.0.0"), incompatible), self.distribution, HOST
            )
        )

    def test_target_python_patch_does_not_have_to_match_old_installed_python(self):
        self.assertNotEqual(PROFILE["python"]["version"], HOST.python_version)
        self.assertEqual(
            updates.select_candidate(index(release()), self.distribution, HOST)["version"], "1.1.0"
        )

    def test_preview_ordering_and_stable_track_are_explicit(self):
        preview = updates.replace(self.distribution, track="preview")
        choices = [release(v) for v in ("2.0.0a9", "2.0.0b1", "2.0.0rc1", "2.0.0")]
        self.assertEqual(
            updates.select_candidate(index(*reversed(choices), track="preview"), preview, HOST)[
                "version"
            ],
            "2.0.0",
        )
        with self.assertRaises(updates.UpdateCheckError):
            updates.select_candidate(index(choices[0]), self.distribution, HOST)

    def test_other_installation_owner_is_never_adopted(self):
        other = release("9.0.0")
        other.update(installation_owner="homebrew", package_version="9.0.0,1")
        direct_path = other["delivery"]["path"]
        other["delivery"]["path"] = direct_path.replace(
            "/Branespace.dmg", "/homebrew/Branespace.dmg"
        )
        self.assertIsNone(updates.select_candidate(index(other), self.distribution, HOST))
        managed = updates.replace(self.distribution, installation_owner="homebrew")
        self.assertEqual(updates.select_candidate(index(release(), other), managed, HOST), other)
        with self.assertRaises(updates.UpdateCheckError):
            updates.select_candidate(
                index(dict(other, installation_owner="direct", package_version=None)),
                self.distribution,
                HOST,
            )
        with self.assertRaises(updates.UpdateCheckError):
            updates.select_candidate(index(dict(other, package_version="9.0.0")), managed, HOST)
        other["delivery"]["path"] = direct_path
        with self.assertRaises(updates.UpdateCheckError):
            updates.select_candidate(index(other), managed, HOST)

    def test_linux_package_offer_requires_its_libc_service_and_installation_owner(self):
        distribution = updates.replace(
            self.distribution, platform="linux", installation_owner="apt"
        )
        candidate = linux_release(
            "apt", "arm64", "/downloads/linux/staging/apt/arm64/pool/fixture.deb"
        )
        other = copy.deepcopy(candidate)
        other["installation_owner"] = "dnf"
        raw = index(other, candidate, platform="linux")
        host = RuntimeHost(
            "linux", "6.1.0", "aarch64", "CPython", "3.14.0", "glibc", "2.36", None, 252
        )
        self.assertEqual(updates.select_candidate(raw, distribution, host), candidate)
        for incompatible in (
            updates.replace(host, libc_version="2.27"),
            updates.replace(host, systemd_version=251),
            updates.replace(host, libc_family="musl"),
        ):
            with self.subTest(host=incompatible):
                self.assertIsNone(updates.select_candidate(raw, distribution, incompatible))

        for owner in ("apt", "dnf"):
            selected = updates.replace(distribution, installation_owner=owner)
            offered = copy.deepcopy(candidate)
            offered["installation_owner"] = owner
            for native in ("1.0.0-1", "1.1.0-2"):
                offered["package_version"] = native
                with (
                    self.subTest(owner=owner, native=native),
                    self.assertRaises(updates.UpdateCheckError),
                ):
                    updates.select_candidate(index(offered, platform="linux"), selected, host)
            selected = updates.replace(selected, track="preview")
            for version, native in (
                ("1.1.0a1", "1.1.0~a1-1"),
                ("1.1.0b2", "1.1.0~b2-1"),
                ("1.1.0rc3", "1.1.0~rc3-1"),
            ):
                offered.update(version=version, package_version=native)
                with self.subTest(owner=owner, version=version):
                    self.assertEqual(
                        updates.select_candidate(
                            index(offered, platform="linux", track="preview"), selected, host
                        ),
                        offered,
                    )

    def test_scoped_linux_offer_requires_exact_distro_index_owner_and_content_path(self):
        choices = (
            ("apt", "ubuntu/24.04", "pool", "deb", "arm64"),
            ("dnf", "centos/10", "packages", "rpm", "arm64"),
            ("dnf", "rhel/10.3", "packages", "rpm", "x86_64"),
        )
        for owner, scope, directory, suffix, arch in choices:
            host = RuntimeHost(
                "linux", "6.1.0", arch, "CPython", "3.14.0", "glibc", "2.39", None, 255
            )
            fields = {
                "channel": "production",
                "platform": "linux",
                "linux_distribution": scope,
                "architecture": arch,
            }
            selected = updates.replace(self.distribution, installation_owner=owner, **fields)
            path = f"/downloads/linux/production/{owner}/{scope}/{arch}/{directory}/{'b' * 64}.{suffix}"
            candidate = linux_release(owner, arch, path)
            with self.subTest(scope=scope):
                self.assertEqual(
                    updates.select_candidate(index(candidate, **fields), selected, host), candidate
                )
                for invalid in (
                    path.replace(scope, "ubuntu/26.04"),
                    path.replace("b" * 64, "c" * 64),
                    path.replace(f"/{arch}/", "/x86_64/" if arch == "arm64" else "/arm64/"),
                    path.replace("production", "staging"),
                ):
                    candidate["delivery"]["path"] = invalid
                    with self.assertRaises(updates.UpdateCheckError):
                        updates.select_candidate(index(candidate, **fields), selected, host)
                candidate["delivery"]["path"] = path
                with self.assertRaises(updates.UpdateCheckError):
                    updates.select_candidate(
                        index(candidate, **(fields | {"linux_distribution": "ubuntu/26.04"})),
                        selected,
                        host,
                    )
                legacy_fields = {"channel": "production", "platform": "linux"}
                for target in (selected, updates.replace(selected, linux_distribution=None)):
                    with self.assertRaises(updates.UpdateCheckError):
                        updates.select_candidate(index(candidate, **legacy_fields), target, host)
                wrong_owner = "dnf" if owner == "apt" else "apt"
                candidate["installation_owner"] = wrong_owner
                with self.assertRaises(updates.UpdateCheckError):
                    updates.select_candidate(index(candidate, **fields), selected, host)
                with patch.object(
                    updates.linux_update_distribution, "host_distribution", return_value=scope
                ):
                    self.assertTrue(selected.matches_host(host))
                with patch.object(
                    updates.linux_update_distribution, "host_distribution", return_value="debian/13"
                ):
                    self.assertFalse(selected.matches_host(host))

    def test_windows_server_offer_does_not_match_client_or_another_architecture(self):
        fields = {"platform": "windows", "architecture": "x86_64"}
        distribution = updates.replace(self.distribution, installation_owner="chocolatey", **fields)
        candidate = release()
        candidate.update(installation_owner="chocolatey", package_version="1.1.0.1")
        candidate["delivery"]["path"] = "/downloads/1.1.0/windows/x86_64/1/Branespace.zip"
        profile = candidate["support_profile"]
        profile["architecture"] = "x86_64"
        profile["operating_system"] = {
            "name": "windows",
            "kind": "server",
            "versions": {"minimum": "10.0.26100", "maximum_exclusive": "10.0.30000"},
        }
        profile["service"] = {"manager": "task-scheduler", "scope": "user-login"}
        profile["browser"]["name"] = "chrome"
        raw = index(candidate, **fields)
        host = RuntimeHost(
            "windows", "10.0.26100", "AMD64", "CPython", "3.14.0", windows_kind="server"
        )
        self.assertEqual(updates.select_candidate(raw, distribution, host), candidate)
        for incompatible in (
            updates.replace(host, windows_kind="client"),
            updates.replace(host, architecture="arm64"),
        ):
            with self.subTest(host=incompatible):
                self.assertIsNone(updates.select_candidate(raw, distribution, incompatible))

        distribution = updates.replace(distribution, track="preview")
        for version, revision, package in (
            ("1.1.0", 2, "1.1.0.2"),
            ("1.1.0a1", 9, "1.1.0-alpha0001r0009"),
            ("1.1.0b2", 1, "1.1.0-beta0002r0001"),
            ("1.1.0rc3", 10, "1.1.0-rc0003r0010"),
        ):
            candidate.update(version=version, revision=revision, package_version=package)
            with self.subTest(version=version, revision=revision):
                offered = index(candidate, **fields, track="preview")
                self.assertEqual(updates.select_candidate(offered, distribution, host), candidate)
                for wrong in (version, package + "-other", "1.1.0.9999"):
                    candidate["package_version"] = wrong
                    with self.subTest(wrong=wrong), self.assertRaises(updates.UpdateCheckError):
                        updates.select_candidate(
                            index(candidate, **fields, track="preview"),
                            distribution,
                            host,
                        )

    def test_ambiguous_newest_offer_and_duplicate_coordinates_fail(self):
        first, second = release(), release()
        second["compatibility_sha256"] = "sha256:" + "c" * 64
        for choices in ((first, first), (first, second)):
            with self.subTest(choices=choices), self.assertRaises(updates.UpdateCheckError):
                updates.select_candidate(index(*choices), self.distribution, HOST)

    def test_wrong_environment_and_malformed_index_fail_instead_of_up_to_date(self):
        documents = [
            b"",
            b"[]",
            b"{",
            b" " * (updates.MAX_INDEX_BYTES + 1),
            index(channel="production"),
            index(architecture="x86_64"),
            index(unknown="field"),
            index(*[release(str(i) + ".0.0") for i in range(65)]),
        ]
        raw = index(release())
        documents.append(
            raw.replace(b'"channel":"staging"', b'"channel":"staging","channel":"staging"')
        )
        for raw in documents:
            with self.subTest(raw=raw[:100]), self.assertRaises(updates.UpdateCheckError):
                updates.select_candidate(raw, self.distribution, HOST)

    def test_delivery_cannot_supply_external_urls_paths_commands_or_boolean_sizes(self):
        for value in (
            "https://evil.example/downloads/a",
            "/downloads/../a",
            "/downloads/%2e%2e/a",
            "/downloads//a",
            "/downloads/a?secret=x",
            "/downloads/a\\b",
        ):
            candidate = release()
            candidate["delivery"]["path"] = value
            with self.subTest(value=value), self.assertRaises(updates.UpdateCheckError):
                updates.select_candidate(index(candidate), self.distribution, HOST)
        for field, value in (
            ("revision", True),
            ("revision", 0),
            ("version", "01.0.0"),
            ("package_version", "install --force"),
            ("command", "unexpected"),
        ):
            candidate = release()
            candidate[field] = value
            with self.subTest(field=field), self.assertRaises(updates.UpdateCheckError):
                updates.select_candidate(index(candidate), self.distribution, HOST)
        candidate = release()
        candidate["delivery"]["bytes"] = True
        with self.assertRaises(updates.UpdateCheckError):
            updates.select_candidate(index(candidate), self.distribution, HOST)

    def test_protected_configuration_matches_installed_release_and_cannot_redirect_trust(self):
        for origin in (
            "http://example.test",
            "https://user:secret@example.test",
            "https://example.test/",
            "https://example.test?token=x",
            "https://example.test#x",
            "https://example.test\\evil",
            " https://example.test",
            "https://example.test:0",
        ):
            config = {**self.config, "origin": origin}
            (self.root / "distribution.json").write_bytes(encoded(config))
            with self.subTest(origin=origin), self.assertRaises(updates.UpdateCheckError):
                updates.read_distribution(self.root)
        (self.root / "distribution.json").write_bytes(encoded(self.config))
        (self.root / "release/compatibility-lock.json").write_bytes(
            encoded({"release": {"version": "9.0.0"}})
        )
        with self.assertRaises(updates.UpdateCheckError):
            updates.read_distribution(self.root)

    def test_untrusted_application_inputs_return_a_closed_failure_without_network(self):
        with (
            patch.object(
                updates.inputs, "directory", side_effect=DesktopServiceError("private/path")
            ),
            patch.object(updates, "fetch_index") as fetch,
        ):
            self.assertEqual(
                updates.check(self.root),
                {
                    "state": "update_check",
                    "status": "failed",
                    "reason": "update_configuration_invalid",
                },
            )
        fetch.assert_not_called()

    def test_changed_record_schema_is_rejected_even_with_matching_local_hashes(self):
        path = self.root / "release/shell-compatibility.json"
        record = json.loads(path.read_bytes())
        record["schema_id"] = "branespace.web_shell_compatibility.v99"
        raw = encoded(record)
        path.write_bytes(raw)
        (self.root / "desktop.json").write_bytes(
            encoded({"schema": "branespace.desktop_app.v1", "compatibility_sha256": digest(raw)})
        )
        (self.root / "distribution.json").write_bytes(
            encoded({**self.config, "compatibility_sha256": digest(raw)})
        )
        with self.assertRaises(updates.UpdateCheckError):
            updates.read_distribution(self.root)

    def test_explicit_default_https_port_matches_the_http_clients_canonical_request(self):
        import httpx2

        from branespace.app.runtime.managed import issuer_transport

        distribution = updates.replace(
            self.distribution, origin="https://releases.example.test:443"
        )
        captured = []
        real_transport = issuer_transport.BoundedHttpsTransport

        def transport(**kwargs):
            instance = real_transport(**kwargs)

            def respond(request):
                kwargs["validate_endpoint"](str(request.url))
                captured.append(str(request.url))
                return httpx2.Response(
                    200, headers={"content-type": "application/json"}, content=index()
                )

            instance.handle_request = respond
            return instance

        with patch.object(issuer_transport, "BoundedHttpsTransport", side_effect=transport):
            self.assertEqual(updates.fetch_index(distribution), index())
        self.assertEqual(
            captured, ["https://releases.example.test/downloads/updates/v1/stable/macos/arm64.json"]
        )

    def test_source_launch_without_distribution_performs_no_network_or_home_operation(self):
        (self.root / "distribution.json").unlink()
        with patch.object(updates, "fetch_index") as fetch:
            self.assertEqual(
                updates.check(self.root), {"state": "update_check", "status": "not_configured"}
            )
        fetch.assert_not_called()

    def test_missing_optional_transport_does_not_break_unconfigured_checks(self):
        # The prepared app includes these dependencies. A source/server install
        # can omit them; its local metadata check must remain usable.
        code = """
import importlib.abc, json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
class NoOptionalTransport(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {'httpx2', 'authlib'}:
            raise ModuleNotFoundError(fullname)
sys.meta_path.insert(0, NoOptionalTransport())
from branespace.app.runtime.inspection import application_updates as updates
from branespace.app.cli.main import main
root = Path(sys.argv[2])
distribution = updates.read_distribution(root)
try:
    updates.fetch_index(distribution)
except updates.UpdateCheckError as error:
    assert str(error) == 'update_check_unavailable'
else:
    raise AssertionError('missing transport claimed success')
(root / 'distribution.json').unlink()
raise SystemExit(main(['shell', 'desktop', 'check-updates', '--resources', str(root)]))
"""
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                code,
                str(Path(__file__).resolve().parents[4]),
                str(self.root),
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            json.loads(result.stdout), {"state": "update_check", "status": "not_configured"}
        )

    def test_failed_fetch_and_changed_configuration_are_closed_failures(self):
        with patch.object(updates.runtime_support, "current_host", return_value=HOST):
            with patch.object(
                updates, "fetch_index", side_effect=updates.UpdateCheckError("update_check_failed")
            ):
                self.assertEqual(
                    updates.check(self.root),
                    {"state": "update_check", "status": "failed", "reason": "update_check_failed"},
                )

            def changed(_distribution, _host):
                (self.root / "distribution.json").write_bytes(
                    encoded({**self.config, "track": "preview"})
                )
                return index(release())

            with patch.object(updates, "fetch_index", side_effect=changed):
                self.assertEqual(updates.check(self.root)["status"], "failed")


class _LoopbackServer(ThreadingTCPServer):
    # Keep ThreadingHTTPServer's socket and worker settings without its reverse lookup.
    allow_reuse_address = True
    daemon_threads = True


class UpdateHttpsTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="brane-update-tls-")))
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
        now = datetime.now(UTC)
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1))
            .not_valid_after(now + timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256())
        )
        self.ca = root / "test-ca.pem"
        self.ca.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        private = root / "test-key.pem"
        private.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        private.chmod(0o600)
        self.body, self.status, self.delay = index(release()), 200, 0
        self.encoding = None
        self.requests = []
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                fixture.requests.append((self.path, dict(self.headers)))
                time.sleep(fixture.delay)
                try:
                    self.send_response(fixture.status)
                    self.send_header("Content-Type", "application/json")
                    if fixture.encoding is not None:
                        self.send_header("Content-Encoding", fixture.encoding)
                    if fixture.status == 302:
                        self.send_header("Location", "/unexpected")
                    self.send_header("Content-Length", str(len(fixture.body)))
                    self.end_headers()
                    self.wfile.write(fixture.body)
                except BrokenPipeError, ConnectionError, ssl.SSLError:
                    pass

            def log_message(self, *_args):
                pass

        server = self.enterContext(_LoopbackServer(("127.0.0.1", 0), Handler))
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(self.ca, private)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.origin = f"https://localhost:{server.server_address[1]}"
        self.root, self.config, self.distribution = configured(self, self.origin)
        self.enterContext(
            patch(
                "branespace.app.runtime.managed.issuer_transport.client_ca_file",
                return_value=str(self.ca),
            )
        )

    def test_real_native_cli_check_uses_https_without_opening_an_instance(self):
        home = self.root / "must-not-be-created"
        output = io.StringIO()
        with (
            patch.object(updates.runtime_support, "current_host", return_value=HOST),
            patch(
                "branespace.app.cli.commands.desktop.application.paths_for",
                side_effect=AssertionError("must not inspect an instance"),
            ),
            contextlib.redirect_stdout(output),
        ):
            code = main(
                [
                    "shell",
                    "desktop",
                    "check-updates",
                    "--resources",
                    str(self.root),
                    "--home",
                    str(home),
                ]
            )
        result = json.loads(output.getvalue())
        self.assertEqual(
            (code, result["status"], result["available_version"]), (0, "available", "1.1.0")
        )
        self.assertRegex(result["proposal_sha256"], "^[0-9a-f]{64}$")
        self.assertFalse(home.exists())
        self.assertEqual(len(self.requests), 1)
        path, headers = self.requests[0]
        self.assertEqual(path, "/downloads/updates/v1/stable/macos/arm64.json")
        self.assertNotIn("Authorization", headers)
        self.assertNotIn("Cookie", headers)
        self.assertNotIn(str(home), output.getvalue())

    def test_failure_to_start_the_update_worker_is_local(self):
        with (
            patch(
                "branespace.app.runtime.managed.issuer_transport.subprocess.Popen",
                side_effect=OSError("private path"),
            ) as spawn,
            self.assertRaisesRegex(updates.UpdateCheckError, "^update_check_unavailable$"),
        ):
            updates.fetch_index(self.distribution)
        spawn.assert_called_once()
        self.assertEqual(self.requests, [])

    def test_redirect_is_not_followed_and_oversized_response_is_not_accepted(self):
        for status, body in ((302, index()), (200, b" " * (updates.MAX_INDEX_BYTES + 1))):
            self.status, self.body = status, body
            with (
                self.subTest(status=status),
                self.assertRaisesRegex(updates.UpdateCheckError, "^update_response_invalid$"),
            ):
                updates.fetch_index(self.distribution)
        self.assertEqual(len(self.requests), 2)
        self.assertTrue(all(path != "/unexpected" for path, _headers in self.requests))

    def test_rejected_encoding_is_a_known_response_without_decoding_or_retry(self):
        body = self.body
        for status, encoding in ((200, "gzip"), (503, "gzip"), (200, "Identity")):
            self.status, self.encoding = status, encoding
            self.body = gzip.compress(body) if encoding == "gzip" else body
            with (
                self.subTest(status=status, encoding=encoding),
                self.assertRaisesRegex(updates.UpdateCheckError, "^update_response_invalid$"),
            ):
                updates.fetch_index(self.distribution)
        self.assertEqual(len(self.requests), 3)

    def test_issuer_encoding_and_size_failures_keep_their_distinct_errors(self):
        import httpx2

        from branespace.app.runtime.managed import issuer_transport

        for encoding, expected in (
            ("gzip", issuer_transport.ManagedHttpsError),
            ("identity", issuer_transport.ManagedHttpsResponseLimitExceeded),
        ):
            self.encoding = encoding
            self.body = b"x" * (issuer_transport.MAX_DOCUMENT_BYTES + 1)
            with (
                issuer_transport.BoundedHttpsTransport(
                    validate_endpoint=lambda _url: None, ca_file=str(self.ca), timeout_seconds=3
                ) as transport,
                self.assertRaises(issuer_transport.ManagedHttpsError) as error,
            ):
                transport.handle_request(httpx2.Request("GET", self.origin))
            self.assertIs(type(error.exception), expected)
        self.assertEqual(len(self.requests), 2)

    def test_unknown_or_unsuccessful_worker_reply_is_inconclusive(self):
        for code, output in (
            (0, b'{"error":"unknown"}'),
            (1, b'{"error":"unsupported_update_encoding"}'),
            (3, b""),
        ):
            with (
                self.subTest(code=code),
                patch("branespace.app.runtime.managed.issuer_transport.subprocess.Popen") as spawn,
                self.assertRaisesRegex(updates.UpdateCheckError, "^update_check_failed$"),
            ):
                spawn.return_value.returncode = code
                spawn.return_value.communicate.return_value = (output, None)
                updates.fetch_index(self.distribution)
            spawn.assert_called_once()
        self.assertEqual(self.requests, [])

    def test_certificate_failure_does_not_disable_verification_or_retry(self):
        with (
            patch(
                "branespace.app.runtime.managed.issuer_transport.client_ca_file", return_value=None
            ),
            self.assertRaisesRegex(updates.UpdateCheckError, "^update_check_failed$"),
        ):
            updates.fetch_index(self.distribution)
        self.assertEqual(self.requests, [])

    def test_slow_response_worker_is_stopped_at_the_owned_deadline(self):
        self.delay = 2
        started = time.monotonic()
        with (
            patch.object(updates, "CHECK_TIMEOUT_SECONDS", 0.5),
            self.assertRaises(updates.UpdateCheckError),
        ):
            updates.fetch_index(self.distribution)
        self.assertLess(time.monotonic() - started, 1.8)
        self.assertLessEqual(len(self.requests), 1)
