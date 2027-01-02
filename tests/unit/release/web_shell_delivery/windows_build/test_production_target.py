"""Production Windows assembly requires its selected client, Starter, signer and owner audience."""

import copy
import io
import json
import tempfile
import unittest
import zipfile
from dataclasses import replace
from functools import partial
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.web_shell.installed_core import canonical_json_bytes
from branespace.app.runtime.web_shell.runtime_support import RuntimeHost, SupportProfileError
from tests.unit.release.web_shell_delivery.windows_build.fixtures import (
    COMMIT,
    release_arguments,
    sha,
    starter_inventory,
)
from tests.unit.release.web_shell_distribution.web_shell_fixtures import WebShellArtifactFixture
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.distribution.web_shell_compatibility import INTEGRATION_CONTRACT_PATH
from tools.web_shell.windows.pipeline import inputs, production_target, release_inputs
from tools.web_shell.windows.preparation import starter


class ProductionTargetTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        target = json.loads((inputs.HERE / "rnd-target.json").read_bytes())
        self.core = COMMIT
        self.plugins = "e" * 40
        target.update(
            schema="branespace.windows_client_release_target.v1",
            core_commit=self.core,
            plugins_commit=self.plugins,
            version="1.0.0",
            revision=1,
            signer_sha256="b" * 64,
        )
        target["distribution"] = {
            "origin": production_target.ORIGIN,
            "channel": "production",
            "track": "stable",
        }
        system = target["profile"]["operating_system"]
        system.update(
            kind="client", versions={"minimum": "10.0.26299", "maximum_exclusive": "10.0.26302"}
        )
        browser = target["browser_observation"]["identity"]
        browser["version"] = browser["msedgedriver_version"] = "155.0.1.9"
        target["profile"]["browser"]["versions"] = {
            "minimum": "155.0.1.8",
            "maximum_exclusive": "155.0.1.11",
        }
        self.target = target
        self.host = RuntimeHost(
            "windows", "10.0.26300", "AMD64", "CPython", "3.14.8", "", "", "client", 0
        )

    def load(self, target, digest=None):
        path = self.root / "target.json"
        path.write_text(json.dumps(target))
        return production_target.load(
            path, digest if digest is not None else inputs.digest(path), self.core, 1
        )

    def test_server_support_requires_explicit_x64_selection_and_original_client_evidence(self):
        system = self.target["profile"]["operating_system"]
        system["server_desktop_builds"] = [20348, 26100]
        system["versions"] = {"minimum": "10.0.22631", "maximum_exclusive": "11.0"}
        target = self.load(self.target)
        measured = replace(self.host, os_version="10.0.26100")
        envelope = {
            "support_profile": target["profile"],
            "browser": target["browser_observation"]["identity"],
            "operating_system": {
                "name": "windows",
                "architecture": "x86_64",
                "version": measured.os_version,
            },
        }
        production_target.verify_assembly(target, envelope, target["signer_sha256"], measured)
        with self.assertRaises(ReleaseValidationError):
            production_target.verify_assembly(
                target,
                envelope,
                target["signer_sha256"],
                replace(measured, windows_kind="server_desktop"),
            )
        system["versions"]["minimum"] = "10.0.20348"
        with self.assertRaises(ReleaseValidationError):
            self.load(self.target)

    def test_native_arm_profile_requires_independently_matching_edge_architecture(self):
        arm = copy.deepcopy(self.target)
        arm["profile"]["architecture"] = "arm64"
        with self.assertRaises(ReleaseValidationError):
            self.load(arm)
        arm["browser_observation"]["identity"]["architecture"] = "arm64"
        self.assertEqual(self.load(arm), arm)
        arm["browser_observation"]["identity"]["msedgedriver_version"] = "155.0.2.9"
        with self.assertRaises(ReleaseValidationError):
            self.load(arm)

    def test_staging_target_preserves_its_channel_and_checks_the_same_browser_observations(self):
        doc = copy.deepcopy(self.target)
        doc["profile"]["architecture"] = doc["browser_observation"]["identity"]["architecture"] = (
            "arm64"
        )
        doc["distribution"] = json.loads((inputs.HERE / "rnd-target.json").read_bytes())[
            "distribution"
        ]
        path = self.root / "stage.json"
        path.write_text(json.dumps(doc))
        digest = inputs.digest(path)
        self.assertEqual(
            production_target.select(
                None, None, self.core, 1, staging_path=path, staging_sha=digest
            ),
            doc,
        )
        with self.assertRaises(ReleaseValidationError):
            production_target.load(path, digest, self.core, 1)
        with self.assertRaises(ReleaseValidationError):
            production_target.select(
                path, digest, self.core, 1, staging_path=path, staging_sha=digest
            )
        doc["browser_observation"]["session_closed"] = False
        path.write_text(json.dumps(doc))
        with self.assertRaises(ReleaseValidationError):
            production_target.select(
                None, None, self.core, 1, staging_path=path, staging_sha=inputs.digest(path)
            )

    def test_requires_all_independent_target_bytes_and_exact_browser_evidence(self):
        self.assertEqual(self.load(self.target), self.target)
        self.assertIsNone(production_target.load(None, None, self.core, 1))
        existing_sha = inputs.digest(self.root / "target.json")
        for observed in ("155.0.1.8", "155.0.1.10"):
            alternate = copy.deepcopy(self.target)
            alternate["browser_observation"]["identity"]["version"] = observed
            with self.subTest(observed=observed):
                with self.assertRaises(ReleaseValidationError):
                    self.load(alternate, existing_sha)
                self.assertEqual(self.load(alternate), alternate)
        selections = [
            (("distribution", "origin"), "https://staging.example"),
            (("distribution", "track"), "preview"),
            (("qualified",), True),
            (("core_commit",), "1" * 40),
            (("plugins_commit",), None),
            (("revision",), True),
            (("version",), "1.0.0rc1"),
            (("profile", "operating_system", "kind"), "server"),
            (("profile", "operating_system", "name"), "linux"),
            (("profile", "architecture"), "arm64"),
            (("profile", "browser", "versions", "minimum"), "155.0.1.10"),
            (("profile", "browser", "versions", "maximum_exclusive"), "155.0.1.9"),
            (("browser_observation", "existing_profile_used"), True),
            (("browser_observation", "features", "indexeddb_write"), False),
            (("browser_observation", "identity", "platform"), "linux"),
            (("browser_observation", "identity", "architecture"), "arm64"),
            (("browser_observation", "identity", "msedgedriver_version"), "155.0.2.1"),
        ]
        for keys, value in selections:
            with self.subTest(keys=keys), self.assertRaises(ReleaseValidationError):
                altered = copy.deepcopy(self.target)
                branch = altered
                for field in keys[:-1]:
                    branch = branch[field]
                branch[keys[-1]] = value
                self.load(altered)
        with self.assertRaises(ReleaseValidationError):
            self.load(self.target, "1" * 64)

    def client_inputs(self, *, change=None):
        args = release_arguments(self.root, change=change)
        lock = json.loads(args["desktop_inputs"].read_bytes())
        lock["observed_host"].update(
            operating_system_version=self.host.os_version, windows_kind="client"
        )
        return args, lock

    def test_native_starter_source_pins_and_desktop_lock_match(self):
        _, lock = self.client_inputs()
        source = {"plugins_commit": self.plugins, "core_commit": self.core}
        plugins = {
            "base": {"source": 0, "commit": self.core},
            "provider": {"source": 1, "commit": self.plugins},
        }

        def install_lock(items):
            raw = json.dumps({"plugins": items}).encode()
            lock["artifacts"]["starter_inventory"]["sha256"] = "sha256:" + sha(raw)
            return raw

        starter = install_lock(plugins)
        production_target.verify_binding(self.target, source, lock, starter)
        for host_version in ("10.0.26299", "10.0.26301"):
            accepted = copy.deepcopy(lock)
            accepted["observed_host"]["operating_system_version"] = host_version
            with self.subTest(observed=host_version):
                production_target.verify_binding(self.target, source, accepted, starter)
        for case in ("below-minimum", "at-maximum", "source", "missing", "hash", "wrong-commit"):
            with self.subTest(case=case), self.assertRaises(ReleaseValidationError):
                changed_lock = copy.deepcopy(lock)
                changed_source = source.copy()
                data = starter
                if case == "below-minimum":
                    changed_lock["observed_host"]["operating_system_version"] = "10.0.26298"
                if case == "at-maximum":
                    changed_lock["observed_host"]["operating_system_version"] = "10.0.26302"
                if case == "source":
                    changed_source["core_commit"] = "1" * 40
                if case == "missing":
                    data = install_lock({"base": plugins["base"]})
                    changed_lock = copy.deepcopy(lock)
                if case == "hash":
                    changed_lock["artifacts"]["starter_inventory"]["sha256"] = "sha256:" + "1" * 64
                if case == "wrong-commit":
                    data = install_lock(
                        {"base": plugins["base"], "provider": {"source": 1, "commit": self.core}}
                    )
                    changed_lock = copy.deepcopy(lock)
                production_target.verify_binding(self.target, changed_source, changed_lock, data)

    def test_mixed_starter_requires_the_selected_inventory_and_every_source_pin(self):
        _, lock = self.client_inputs()
        earlier = "c" * 40
        commits = [self.core, earlier, self.plugins]
        source = {"core_commit": self.core, "plugins_commit": self.plugins}
        plugins = {
            "base": {"source": 0, "commit": self.core},
            "unchanged": {"source": 1, "commit": earlier},
            "updated": {"source": 2, "commit": self.plugins},
        }

        def capture(rows):
            raw = json.dumps({"plugins": rows}).encode()
            digest = sha(raw)
            lock["artifacts"]["starter_inventory"]["sha256"] = "sha256:" + digest
            return raw, {"source_commits": commits, "inventory_sha256": digest}

        raw, selection = capture(plugins)
        target = self.load({**self.target, "starter_selection": selection})
        production_target.verify_binding(target, source, lock, raw)
        with self.assertRaises(ReleaseValidationError):
            production_target.verify_binding(self.target, source, lock, raw)
        for selected in ([self.core, earlier], [earlier, self.core, self.plugins], commits * 2):
            with self.subTest(invalid_commits=selected), self.assertRaises(ReleaseValidationError):
                self.load(
                    {**target, "starter_selection": {**selection, "source_commits": selected}}
                )
        for rows in (
            {name: facts for name, facts in plugins.items() if name != "updated"},
            {**plugins, "unchanged": {"source": 1, "commit": self.plugins}},
            {**plugins, "updated": {"source": True, "commit": earlier}},
        ):
            changed, rebound = capture(rows)
            for selected in (selection, rebound):
                with (
                    self.subTest(rows=rows, selected=selected),
                    self.assertRaises(ReleaseValidationError),
                ):
                    production_target.verify_binding(
                        self.load({**self.target, "starter_selection": selected}),
                        source,
                        lock,
                        changed,
                    )

    def test_relocation_must_match_the_measured_client_publisher_and_profile(self):
        envelope = {
            "support_profile": self.target["profile"],
            "browser": self.target["browser_observation"]["identity"],
            "operating_system": {
                "name": "windows",
                "architecture": "x86_64",
                "version": self.host.os_version,
            },
        }
        production_target.verify_assembly(
            self.target, envelope, self.target["signer_sha256"], self.host
        )
        for altered, pin, host in (
            (envelope, "a" * 64, self.host),
            ({**envelope, "browser": {}}, self.target["signer_sha256"], self.host),
            (
                {
                    **envelope,
                    "browser": {**envelope["browser"], "edge_binary_sha256": "sha256:" + "e" * 64},
                },
                self.target["signer_sha256"],
                self.host,
            ),
            ({**envelope, "support_profile": {}}, self.target["signer_sha256"], self.host),
            (envelope, self.target["signer_sha256"], replace(self.host, os_version="10.0.26301")),
            (envelope, self.target["signer_sha256"], replace(self.host, windows_kind="server")),
            (envelope, self.target["signer_sha256"], replace(self.host, architecture="ARM64")),
        ):
            with (
                self.subTest(host=host, pin=pin),
                self.assertRaises((ReleaseValidationError, SupportProfileError)),
            ):
                production_target.verify_assembly(self.target, altered, pin, host)

    def selected_inputs(self):
        payload = b"read-only manifest"
        name = "plugins/sample/plugin.json"
        inventory = starter_inventory(
            {name: payload},
            {
                "base": {"source": 0, "commit": self.core},
                starter.WINDOWS_COMPUTER_PLUGIN: {"source": 1, "commit": self.plugins},
            },
        )
        encoded = json.dumps(inventory).encode()
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w") as archive:
            archive.writestr(starter.INVENTORY, encoded)
            archive.writestr(name, payload)

        def select(files, record):
            files["windows-starter.zip"] = packed.getvalue()
            record.update(
                core_commit=self.core,
                plugins_commit=self.plugins,
                starter_sha256=sha(packed.getvalue()),
            )
            record["files"]["windows-starter.zip"] = record["starter_sha256"]

        arguments, lock = self.client_inputs(change=select)
        path = arguments["desktop_inputs"]
        lock["release"]["version"] = self.target["version"]
        lock["source_pins"]["core"]["commit"] = self.core
        lock["artifacts"]["starter_inventory"]["sha256"] = "sha256:" + sha(encoded)
        path.write_bytes(canonical_json_bytes(lock))
        arguments.update(desktop_inputs_sha256=inputs.digest(path), core_commit=self.core)
        return arguments, lock

    def test_release_capture_binds_the_actual_bytes_of_the_original_starter_archive(self):
        arguments, lock = self.selected_inputs()
        path = arguments["desktop_inputs"]
        self.assertEqual(
            release_inputs.capture(**arguments, production=self.load(self.target))[2], lock
        )
        adjacent = copy.deepcopy(lock)
        adjacent["observed_host"]["operating_system_version"] = "10.0.26301"
        path.write_text(json.dumps(adjacent))
        with self.assertRaises(ReleaseValidationError):
            release_inputs.capture(**arguments, production=self.load(self.target))
        self.assertEqual(
            release_inputs.capture(
                **{**arguments, "desktop_inputs_sha256": inputs.digest(path)},
                production=self.load(self.target),
            )[2],
            adjacent,
        )
        path.write_text(json.dumps(lock))
        wrong_source = {**self.target, "plugins_commit": "c" * 40}
        with self.assertRaises(ReleaseValidationError):
            release_inputs.prepare(
                **arguments,
                output=self.root / "unused",
                production_target_path=self.root / "target.json",
                production_target_sha256="e" * 64,
            )
        with self.assertRaises(ReleaseValidationError):
            release_inputs.capture(**arguments, production=self.load(wrong_source))
        self.assertFalse((self.root / "unused").exists())

    def test_stable_client_package_retains_exact_observations_and_contract(self):
        self._check_package()

    def test_server_package_retains_exact_client_observations_and_contract(self):
        self.target["profile"]["operating_system"].update(
            versions={"minimum": "10.0.22631", "maximum_exclusive": "11.0"},
            server_desktop_builds=[20348, 26100],
        )
        self._check_package()

    def _check_package(self):
        fixture = WebShellArtifactFixture()
        self.addCleanup(fixture.close)
        fixture.add_public_legal_files()
        self.core = fixture.source_commit
        self.target.update(core_commit=self.core, version="0.1.0")
        self.load(self.target)
        arguments, lock = self.selected_inputs()
        shell_output = arguments["shell_output"]
        receipt = shell_output / "disposable-build-receipt.json"
        receipt.write_bytes(fixture.qualified_build_receipt.read_bytes())
        spec = fixture.spec("client.tar.gz", strict_public=True)
        report_path = shell_output / "result.json"
        report = json.loads(report_path.read_bytes())
        report.update(
            source_commit=self.core,
            receipt_sha256=inputs.digest(receipt),
            source=str(fixture.source_repository),
            dist=str(fixture.dist),
            legal=str(fixture.dependency_legal_bundle),
            node_modules=str(fixture.node_modules),
            npm_cache=str(fixture.npm_cache),
            node=spec.node,
            npm=spec.npm,
            build_target={key: spec.node[key] for key in ("platform", "architecture")},
        )
        report_path.write_text(json.dumps(report))
        target = self.root / "target.json"
        output = self.root / "stable"
        legal = {"_project_legal_policy": fixture.project_legal_policy}
        with (
            patch.object(
                release_inputs, "build_artifact", partial(release_inputs.build_artifact, **legal)
            ),
            patch.object(
                release_inputs,
                "create_web_shell_compatibility_record_bytes",
                partial(release_inputs.create_web_shell_compatibility_record_bytes, **legal),
            ),
        ):
            result = release_inputs.prepare(
                **arguments,
                output=output,
                production_target_path=target,
                production_target_sha256=inputs.digest(target),
            )
        release = output / "release"
        record_path = release / "shell-compatibility.json"
        envelope = json.loads(record_path.read_bytes())["envelope"]
        self.assertEqual(
            (release / "integration-contract.md").read_bytes(),
            INTEGRATION_CONTRACT_PATH.with_name("0.1.0-web-shell-integration-v2.md").read_bytes(),
        )
        self.assertEqual(
            (release / "compatibility-lock.json").read_bytes(),
            arguments["desktop_inputs"].read_bytes(),
        )
        self.assertEqual(result["target_sha256"], inputs.digest(target))
        self.assertEqual(result["compatibility_sha256"], "sha256:" + inputs.digest(record_path))
        self.assertEqual(
            envelope["operating_system"]["version"],
            lock["observed_host"]["operating_system_version"],
        )
        self.assertEqual(envelope["browser"], self.target["browser_observation"]["identity"])
        self.assertEqual(envelope["support_profile"], self.target["profile"])
        production_target.verify_assembly(
            self.target, envelope, self.target["signer_sha256"], self.host
        )
