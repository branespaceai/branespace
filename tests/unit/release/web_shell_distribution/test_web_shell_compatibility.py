from __future__ import annotations

import copy
import hashlib
import json
import os
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path

from branespace.app.runtime.web_shell.installed_core import (
    WebShellReleaseError,
    validate_desktop_release_inputs,
    validate_desktop_runtime_binding,
)
from branespace.app.runtime.web_shell.runtime_support import RuntimeHost
from tests.support.release.compatibility_lock_fixtures import _lock_fixture as lock_fixture
from tests.unit.release.web_shell_distribution.web_shell_fixtures import (
    WebShellArtifactFixture,
    edge_identity,
    firefox_identity,
    windows_edge_profile,
)
from tools.compatibility.compatibility_primitives import (
    CompatibilityLockError,
    canonical_json_bytes,
    validate_schema_value,
)
from tools.web_shell.artifact.desktop_release_inputs import create_desktop_release_inputs
from tools.web_shell.artifact.web_shell_artifact import validate_manifest_bytes
from tools.web_shell.distribution import web_shell_compatibility as compatibility
from tools.web_shell.distribution.web_shell_compatibility import (
    INTEGRATION_CONTRACT_BUNDLE_PATH,
    INTEGRATION_CONTRACT_ID,
    INTEGRATION_CONTRACT_PATH,
    MANIFEST_SCHEMA_ID,
    SCHEMA_ID,
    SCHEMA_PATH,
    WebShellCompatibilityError,
    create_web_shell_compatibility_record_bytes,
    load_web_shell_compatibility_record,
    publish_web_shell_compatibility_record,
    validate_web_shell_compatibility_record_bytes,
)

_PERSISTENT_FIXTURE_DIRECTORIES: list[tempfile.TemporaryDirectory[str]] = []


@dataclass(frozen=True, slots=True)
class _DependencyEvidence:
    npm_cache: Path
    node_modules: Path
    project_legal_policy: object

    def as_kwargs(self) -> dict[str, object]:
        return {
            "dependency_npm_cache": self.npm_cache,
            "dependency_node_modules": self.node_modules,
            "_project_legal_policy": self.project_legal_policy,
        }


def tearDownModule() -> None:
    while _PERSISTENT_FIXTURE_DIRECTORIES:
        _PERSISTENT_FIXTURE_DIRECTORIES.pop().cleanup()


class WebShellCompatibilityTests(unittest.TestCase):
    def test_desktop_input_records_bind_prepared_bytes_for_all_native_hosts(self):
        hosts = (
            RuntimeHost(
                "windows", "10.0.26100", "AMD64", "CPython", "3.14.8", windows_kind="server"
            ),
            RuntimeHost("macos", "26.5.2", "arm64", "CPython", "3.14.5"),
            RuntimeHost(
                "linux",
                "6.12.0-289.el10.aarch64",
                "aarch64",
                "CPython",
                "3.14.8",
                "glibc",
                "2.39",
                systemd_version=257,
            ),
            RuntimeHost(
                "linux",
                "6.12.8-amd64",
                "x86_64",
                "CPython",
                "3.14.8",
                "glibc",
                "2.39",
                systemd_version=256,
            ),
        )
        for host in hosts:
            with self.subTest(host=host.operating_system, architecture=host.architecture):
                raw, preparation, starter = _desktop_input_fixture(host)
                record = json.loads(raw)
                canonical_cpu = "arm64" if host.architecture in ("aarch64", "arm64") else "x86_64"
                self.assertEqual(record["observed_host"]["architecture"], canonical_cpu)
                self.assertEqual(json.loads(preparation)["architecture"], host.architecture)
                foreign_cpu = "x86_64" if canonical_cpu == "arm64" else "arm64"
                for refused_cpu in (foreign_cpu, "riscv64", "x64"):
                    with (
                        self.subTest(prepared_cpu=refused_cpu),
                        self.assertRaises(WebShellReleaseError),
                    ):
                        _desktop_input_fixture(host, prepared_architecture=refused_cpu)
                self.assertEqual(record["observed_host"]["operating_system"], host.operating_system)
                self.assertNotIn("qualified_host", record)
                schema = json.loads(
                    SCHEMA_PATH.with_name("desktop-release-inputs-v1.schema.json").read_bytes()
                )
                validate_schema_value(record, schema=schema, root=schema, path="$", depth=0)
                validate_desktop_runtime_binding(
                    record, preparation_bytes=preparation, starter_bytes=starter
                )
                self.assertEqual(compatibility._validate_core_inputs(raw), record)
                for field, changed in (
                    ("preparation_bytes", preparation + b" "),
                    ("starter_bytes", starter + b" "),
                ):
                    kwargs = {
                        "preparation_bytes": preparation,
                        "starter_bytes": starter,
                        field: changed,
                    }
                    with self.assertRaises(WebShellReleaseError):
                        validate_desktop_runtime_binding(record, **kwargs)
                for role in ("core_wheel", "dependency_lock"):
                    changed = copy.deepcopy(record)
                    changed["artifacts"][role]["sha256"] = "sha256:" + "0" * 64
                    with self.assertRaises(WebShellReleaseError):
                        validate_desktop_runtime_binding(
                            changed, preparation_bytes=preparation, starter_bytes=starter
                        )

    def test_desktop_inputs_refuse_unknown_or_incomplete_native_coordinates(self):
        raw, _, _ = _desktop_input_fixture(
            RuntimeHost(
                "windows", "10.0.26100", "x86_64", "CPython", "3.14.8", windows_kind="server"
            )
        )
        record = json.loads(raw)
        for field, value in (("schema_version", True), ("extra", "ignored")):
            with self.subTest(field=field), self.assertRaises(WebShellReleaseError):
                validate_desktop_release_inputs({**record, field: value})
        for field, value in (
            ("architecture", "AMD64"),
            ("windows_kind", ""),
            ("python_version", "3.14"),
            ("systemd_version", True),
            ("libc_family", "glibc"),
            ("operating_system_version", None),
            ("extra", "ignored"),
        ):
            changed = copy.deepcopy(record)
            changed["observed_host"][field] = value
            with self.subTest(field=field), self.assertRaises(WebShellReleaseError):
                validate_desktop_release_inputs(changed)
        with self.assertRaises(WebShellCompatibilityError):
            compatibility._validate_core_inputs(json.dumps(record).encode())

    def test_windows_desktop_inputs_build_a_complete_v2_shell_tuple(self):
        fixture = WebShellArtifactFixture()
        self.addCleanup(fixture.close)
        fixture.add_public_legal_files()
        host = RuntimeHost(
            "windows", "10.0.26100", "x86_64", "CPython", "3.14.8", windows_kind="server"
        )
        inputs, _, _ = _desktop_input_fixture(host, core_commit=fixture.source_commit)
        browser = edge_identity()
        profile = windows_edge_profile()
        spec = copy.replace(
            fixture.spec("windows-v2.tar.gz", strict_public=True),
            support_profile=profile,
            server_runtime={
                "implementation": "cpython",
                "version": "3.14.8",
                "platform": "win32",
                "architecture": "x86_64",
            },
            operating_systems=(
                {"name": "windows", "version": "10.0.26100", "architecture": "x86_64"},
            ),
            browsers=(browser,),
        )
        artifact = fixture.build_artifact(spec)
        kwargs = {
            "compatibility_lock_bytes": inputs,
            "shell_archive_bytes": artifact.path.read_bytes(),
            "integration_contract_bytes": INTEGRATION_CONTRACT_PATH.read_bytes(),
            "browser_runtime_coordinates": {"identity": browser},
            "support_profile": profile,
            "dependency_npm_cache": fixture.npm_cache,
            "dependency_node_modules": fixture.node_modules,
            "_project_legal_policy": fixture.project_legal_policy,
        }
        record = create_web_shell_compatibility_record_bytes(**kwargs)
        observed = validate_web_shell_compatibility_record_bytes(
            record, **{k: v for k, v in kwargs.items() if k != "support_profile"}
        )
        self.assertEqual(observed.value["schema_version"], 2)
        self.assertEqual(observed.value["core"]["compatibility_lock_sha256"], _digest(inputs))
        changed = json.loads(inputs)
        changed["observed_host"]["windows_kind"] = "client"
        with self.assertRaises(WebShellCompatibilityError):
            create_web_shell_compatibility_record_bytes(
                **{**kwargs, "compatibility_lock_bytes": canonical_json_bytes(changed)}
            )
        legacy = fixture.build_artifact(fixture.spec("legacy-inputs.tar.gz", strict_public=True))
        with self.assertRaisesRegex(WebShellCompatibilityError, "v2 Shell tuple"):
            create_web_shell_compatibility_record_bytes(
                **{**kwargs, "shell_archive_bytes": legacy.path.read_bytes()}
            )

    def test_v2_browser_schema_keeps_native_observations_closed(self):
        schema = json.loads(
            SCHEMA_PATH.with_name("web-shell-compatibility-v2.schema.json").read_bytes()
        )
        for browser in (_browser_manifest_identity(), firefox_identity(), edge_identity()):
            validate_schema_value(
                browser,
                schema=schema["$defs"]["browser_coordinate"],
                root=schema,
                path="$",
                depth=0,
            )
            for change in ({"unknown": "value"}, {"name": "other"}, {"version": None}):
                with (
                    self.subTest(browser=browser["name"], change=change),
                    self.assertRaises(CompatibilityLockError),
                ):
                    validate_schema_value(
                        {**browser, **change},
                        schema=schema["$defs"]["browser_coordinate"],
                        root=schema,
                        path="$",
                        depth=0,
                    )
        safari = _browser_manifest_identity()
        safari["bundle_identifier"] = "unrelated.browser"
        with self.assertRaises(CompatibilityLockError):
            validate_schema_value(
                safari, schema=schema["$defs"]["browser_coordinate"], root=schema, path="$", depth=0
            )

    def test_native_firefox_identity_rejects_missing_and_extra_fields(self):
        browser = firefox_identity()
        self.assertEqual(compatibility._stable_browser_identity({"identity": browser}), browser)
        for identity in (
            None,
            {**browser, "unknown": "value"},
            {k: v for k, v in browser.items() if k != "build"},
            _browser_manifest_identity(),
        ):
            with self.subTest(identity=identity), self.assertRaises(WebShellCompatibilityError):
                compatibility._stable_browser_identity({"identity": identity})

    def test_constructor_derives_canonical_record_and_requires_public_artifact(self) -> None:
        lock, archive, contract, expected, dependency_node_modules = _fixture_values()

        first = create_web_shell_compatibility_record_bytes(
            compatibility_lock_bytes=lock,
            shell_archive_bytes=archive,
            integration_contract_bytes=contract,
            browser_runtime_coordinates=_browser_runtime_coordinates(),
            **dependency_node_modules.as_kwargs(),
        )
        second = create_web_shell_compatibility_record_bytes(
            compatibility_lock_bytes=lock,
            shell_archive_bytes=archive,
            integration_contract_bytes=contract,
            browser_runtime_coordinates=_browser_runtime_coordinates(),
            **dependency_node_modules.as_kwargs(),
        )

        self.assertEqual(first, canonical_json_bytes(expected))
        self.assertEqual(second, first)
        with tempfile.TemporaryDirectory() as temporary:
            core_commit = expected["core"]["source_commit"]
            nonpublic_archive, *_ = _artifact_fixture(
                core_commit,
                root=Path(temporary).resolve(),
                public=False,
            )
        with self.assertRaisesRegex(WebShellCompatibilityError, "inputs are invalid"):
            create_web_shell_compatibility_record_bytes(
                compatibility_lock_bytes=lock,
                shell_archive_bytes=nonpublic_archive,
                integration_contract_bytes=contract,
                browser_runtime_coordinates=_browser_runtime_coordinates(),
                **dependency_node_modules.as_kwargs(),
            )
        with self.assertRaisesRegex(WebShellCompatibilityError, "canonical v2 bundle"):
            create_web_shell_compatibility_record_bytes(
                compatibility_lock_bytes=lock,
                shell_archive_bytes=archive,
                integration_contract_bytes=b"",
                browser_runtime_coordinates=_browser_runtime_coordinates(),
                **dependency_node_modules.as_kwargs(),
            )

    def test_publication_is_private_recoverable_no_replace_and_revalidated(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            files = _write_fixture(root)
            output = root / "published-web-shell-compatibility.json"

            result = publish_web_shell_compatibility_record(
                output,
                compatibility_lock_path=_fixture_path(files, "compatibility_lock_path"),
                shell_archive_path=_fixture_path(files, "shell_archive_path"),
                integration_contract_path=_fixture_path(files, "integration_contract_path"),
                browser_runtime_coordinates=_browser_runtime_coordinates(),
                dependency_npm_cache=_fixture_path(files, "dependency_npm_cache"),
                dependency_node_modules=_fixture_path(files, "dependency_node_modules"),
                _project_legal_policy=files["_project_legal_policy"],
            )

            self.assertEqual(output.read_bytes(), result.canonical_bytes)
            self.assertEqual(result.sha256, _digest(output.read_bytes()))
            self.assertEqual(output.stat().st_mode & 0o777, 0o600)
            self.assertFalse((root / f".{output.name}.pending").exists())

            recovered = publish_web_shell_compatibility_record(
                output,
                compatibility_lock_path=_fixture_path(files, "compatibility_lock_path"),
                shell_archive_path=_fixture_path(files, "shell_archive_path"),
                integration_contract_path=_fixture_path(files, "integration_contract_path"),
                browser_runtime_coordinates=_browser_runtime_coordinates(),
                dependency_npm_cache=_fixture_path(files, "dependency_npm_cache"),
                dependency_node_modules=_fixture_path(files, "dependency_node_modules"),
                _project_legal_policy=files["_project_legal_policy"],
            )
            self.assertEqual(recovered, result)

            interrupted_output = root / "interrupted-web-shell-compatibility.json"
            interrupted_pending = root / f".{interrupted_output.name}.pending"
            interrupted_pending.write_bytes(result.canonical_bytes)
            interrupted_pending.chmod(0o600)
            resumed = publish_web_shell_compatibility_record(
                interrupted_output,
                compatibility_lock_path=_fixture_path(files, "compatibility_lock_path"),
                shell_archive_path=_fixture_path(files, "shell_archive_path"),
                integration_contract_path=_fixture_path(files, "integration_contract_path"),
                browser_runtime_coordinates=_browser_runtime_coordinates(),
                dependency_npm_cache=_fixture_path(files, "dependency_npm_cache"),
                dependency_node_modules=_fixture_path(files, "dependency_node_modules"),
                _project_legal_policy=files["_project_legal_policy"],
            )
            self.assertEqual(resumed, result)
            self.assertEqual(interrupted_output.read_bytes(), result.canonical_bytes)
            self.assertFalse(interrupted_pending.exists())

            occupied = root / "occupied-web-shell-compatibility.json"
            occupied.write_bytes(b"not a compatibility record")
            occupied.chmod(0o600)
            with self.assertRaisesRegex(WebShellCompatibilityError, "strict JSON"):
                publish_web_shell_compatibility_record(
                    occupied,
                    compatibility_lock_path=_fixture_path(files, "compatibility_lock_path"),
                    shell_archive_path=_fixture_path(files, "shell_archive_path"),
                    integration_contract_path=_fixture_path(files, "integration_contract_path"),
                    browser_runtime_coordinates=_browser_runtime_coordinates(),
                    dependency_npm_cache=_fixture_path(files, "dependency_npm_cache"),
                    dependency_node_modules=_fixture_path(files, "dependency_node_modules"),
                    _project_legal_policy=files["_project_legal_policy"],
                )
            self.assertEqual(occupied.read_bytes(), b"not a compatibility record")

    def test_validates_exact_files_and_returns_external_record_digest(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            files = _write_fixture(Path(temporary).resolve())

            result = load_web_shell_compatibility_record(**files)

            record_bytes = files["record_path"].read_bytes()
            self.assertEqual(result.value["schema_id"], SCHEMA_ID)
            self.assertEqual(result.canonical_bytes, record_bytes)
            self.assertEqual(result.sha256, _digest(record_bytes))
            self.assertNotIn("record_sha256", result.value)
            mutated = result.value
            mutated["schema_id"] = "mutated"
            self.assertEqual(result.value["schema_id"], SCHEMA_ID)

    def test_schema_is_closed_with_only_fixed_path_and_no_self_reference(self) -> None:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(schema["properties"]["schema_id"]["const"], SCHEMA_ID)
        self.assertEqual(
            schema["properties"]["shell"]["properties"]["artifact"]["properties"][
                "manifest_schema_id"
            ]["const"],
            MANIFEST_SCHEMA_ID,
        )
        all_keys = _all_keys(schema)
        self.assertEqual(
            schema["properties"]["integration_contract"]["properties"]["bundle_path"]["const"],
            INTEGRATION_CONTRACT_BUNDLE_PATH,
        )
        self.assertEqual(
            schema["properties"]["integration_contract"]["properties"]["id"]["const"],
            INTEGRATION_CONTRACT_ID,
        )
        self.assertNotIn("path", all_keys - {"bundle_path"})
        self.assertNotIn("record_sha256", all_keys)
        self.assertFalse(any("timestamp" in key or key.endswith("_at") for key in all_keys))

    def test_noncanonical_unknown_duplicate_and_expected_digest_tampering_fail(self) -> None:
        lock, archive, contract, record, dependency_node_modules = _fixture_values()
        with (
            self.subTest("noncanonical"),
            self.assertRaisesRegex(WebShellCompatibilityError, "not canonical JSON"),
        ):
            _validate(
                json.dumps(record, indent=2).encode(),
                lock,
                archive,
                contract,
                dependency_node_modules,
            )

        with self.subTest("unknown"):
            unknown = copy.deepcopy(record)
            unknown["created_at"] = "2026-08-25T00:00:00Z"
            with self.assertRaisesRegex(WebShellCompatibilityError, "unknown release fields"):
                _validate(
                    canonical_json_bytes(unknown),
                    lock,
                    archive,
                    contract,
                    dependency_node_modules,
                )

        with self.subTest("duplicate"):
            raw = canonical_json_bytes(record).replace(
                b'"schema_id":"branespace.web_shell_compatibility.v1"',
                (b'"schema_id":"duplicate","schema_id":"branespace.web_shell_compatibility.v1"'),
                1,
            )
            with self.assertRaisesRegex(WebShellCompatibilityError, "strict JSON"):
                _validate(raw, lock, archive, contract, dependency_node_modules)

        with (
            self.subTest("external record digest"),
            self.assertRaisesRegex(WebShellCompatibilityError, "record digest differs"),
        ):
            _validate(
                canonical_json_bytes(record),
                lock,
                archive,
                contract,
                dependency_node_modules,
                expected_record_sha256="sha256:" + "0" * 64,
            )

    def test_each_bound_file_archive_manifest_and_asset_digest_is_tamper_evident(self) -> None:
        lock, archive, contract, record, dependency_node_modules = _fixture_values()
        cases = {
            "lock": (lock + b"\n", archive, contract, "compatibility-lock"),
            "archive": (lock, archive + b"tampered", contract, "archive"),
            "contract": (lock, archive, contract + b"tampered", "canonical v2 bundle"),
        }
        for name, (case_lock, case_archive, case_contract, message) in cases.items():
            with (
                self.subTest(name=name),
                self.assertRaisesRegex(WebShellCompatibilityError, message),
            ):
                _validate(
                    canonical_json_bytes(record),
                    case_lock,
                    case_archive,
                    case_contract,
                    dependency_node_modules,
                )

        payload = copy.deepcopy(record)
        payload["shell"]["artifact"]["asset_tree_sha256"] = "sha256:" + "0" * 64
        with self.assertRaisesRegex(WebShellCompatibilityError, "asset-tree digest"):
            _validate(
                canonical_json_bytes(payload),
                lock,
                archive,
                contract,
                dependency_node_modules,
            )

        manifest_digest = copy.deepcopy(record)
        manifest_digest["shell"]["artifact"]["manifest_sha256"] = "sha256:" + "0" * 64
        with self.assertRaisesRegex(WebShellCompatibilityError, "manifest digest"):
            _validate(
                canonical_json_bytes(manifest_digest),
                lock,
                archive,
                contract,
                dependency_node_modules,
            )

    def test_core_shell_and_manifest_coordinate_mismatches_fail_closed(self) -> None:
        lock, archive, contract, record, dependency_node_modules = _fixture_values()
        mutations = {
            "Core source": (
                lambda value: value["core"].__setitem__("source_commit", "0" * 40),
                "Core source",
            ),
            "Core and Web Shell": (
                lambda value: value["shell"].__setitem__("source_revision", "0" * 40),
                "Core and Web Shell",
            ),
            "Web Shell version": (
                lambda value: value["shell"].__setitem__("version", "9.9.9"),
                "Web Shell version",
            ),
            "integration id": (
                lambda value: value["integration_contract"].__setitem__(
                    "id", "branespace.web_shell.integration.alternate"
                ),
                "release contract",
            ),
            "integration path": (
                lambda value: value["integration_contract"].__setitem__(
                    "bundle_path", "docs/release/alternate.md"
                ),
                "release contract",
            ),
            "build envelope": (
                lambda value: value["envelope"]["build"].__setitem__(
                    "command_sha256", "sha256:" + "0" * 64
                ),
                "build envelope",
            ),
            "runtime envelope": (
                lambda value: value["envelope"]["runtime"].__setitem__("version", "3.14.4"),
                "runtime envelope",
            ),
            "browser envelope": (
                lambda value: value["envelope"]["browser"].__setitem__("version", "139.0.0.0"),
                "browser envelope",
            ),
            "operating-system envelope": (
                lambda value: value["envelope"]["operating_system"].__setitem__(
                    "version", "26.5.1"
                ),
                "operating-system envelope",
            ),
        }
        for label, (mutate, message) in mutations.items():
            with self.subTest(label=label):
                changed = copy.deepcopy(record)
                mutate(changed)
                with self.assertRaisesRegex(WebShellCompatibilityError, message):
                    _validate(
                        canonical_json_bytes(changed),
                        lock,
                        archive,
                        contract,
                        dependency_node_modules,
                    )

        browser_evidence = _browser_runtime_coordinates()
        browser_evidence["safari_build"] = "21622.1.18.11.8"
        with self.assertRaisesRegex(WebShellCompatibilityError, "browser evidence"):
            _validate(
                canonical_json_bytes(record),
                lock,
                archive,
                contract,
                dependency_node_modules,
                browser_runtime_coordinates=browser_evidence,
            )

    def test_file_api_rejects_relative_ambiguous_overlapping_and_symlink_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            files = _write_fixture(root)

            relative = dict(files)
            relative["record_path"] = Path("record.json")
            with self.assertRaisesRegex(WebShellCompatibilityError, "must be absolute"):
                load_web_shell_compatibility_record(**relative)

            ambiguous = dict(files)
            ambiguous["record_path"] = root / "missing" / ".." / "record.json"
            with self.assertRaisesRegex(WebShellCompatibilityError, "path is ambiguous"):
                load_web_shell_compatibility_record(**ambiguous)

            overlapping = dict(files)
            overlapping["shell_archive_path"] = files["integration_contract_path"]
            with self.assertRaisesRegex(WebShellCompatibilityError, "roles overlap"):
                load_web_shell_compatibility_record(**overlapping)

            symlink = root / "archive-link.tar.gz"
            symlink.symlink_to(files["shell_archive_path"])
            linked = dict(files)
            linked["shell_archive_path"] = symlink
            with self.assertRaisesRegex(WebShellCompatibilityError, "not canonical"):
                load_web_shell_compatibility_record(**linked)

            parent_alias = root / "alias"
            parent_alias.symlink_to(root, target_is_directory=True)
            parent_aliased = dict(files)
            parent_aliased["shell_archive_path"] = parent_alias / files["shell_archive_path"].name
            with self.assertRaisesRegex(WebShellCompatibilityError, "not canonical"):
                load_web_shell_compatibility_record(**parent_aliased)

            hardlink = root / "record-alias.json"
            os.link(files["record_path"], hardlink)
            aliased = dict(files)
            aliased["integration_contract_path"] = hardlink
            with self.assertRaisesRegex(WebShellCompatibilityError, "bounded non-symlink"):
                load_web_shell_compatibility_record(**aliased)


def _write_fixture(root: Path) -> dict[str, object]:
    lock, archive, contract, record, dependency_evidence = _fixture_values()
    paths = {
        "record_path": root / "record.json",
        "compatibility_lock_path": root / "compatibility-lock.json",
        "shell_archive_path": root / "web-shell.tar.gz",
        "integration_contract_path": root / "integration-v2.md",
        "browser_runtime_coordinates": _browser_runtime_coordinates(),
        **dependency_evidence.as_kwargs(),
    }
    for name, contents in (
        ("record_path", canonical_json_bytes(record)),
        ("compatibility_lock_path", lock),
        ("shell_archive_path", archive),
        ("integration_contract_path", contract),
    ):
        path = paths[name]
        if not isinstance(path, Path):
            raise AssertionError("test fixture path is invalid")
        path.write_bytes(contents)
    return paths


def _fixture_values() -> tuple[
    bytes,
    bytes,
    bytes,
    dict[str, object],
    _DependencyEvidence,
]:
    fixture_root = _persistent_fixture_root()
    (
        archive,
        manifest_value,
        manifest_sha256,
        asset_tree_sha256,
        core_commit,
        dependency_evidence,
    ) = _artifact_fixture(None, root=fixture_root)
    lock_value = lock_fixture()
    lock_value["source_pins"]["core"]["commit"] = core_commit
    lock = canonical_json_bytes(lock_value)
    contract = INTEGRATION_CONTRACT_PATH.read_bytes()
    record = {
        "schema_id": SCHEMA_ID,
        "schema_version": 1,
        "core": {
            "compatibility_lock_sha256": _digest(lock),
            "source_repository_id": "branespace",
            "source_commit": core_commit,
        },
        "shell": {
            "version": manifest_value["artifact"]["version"],
            "source_repository_id": "branespace",
            "source_revision": core_commit,
            "artifact": {
                "archive_sha256": _digest(archive),
                "manifest_schema_id": MANIFEST_SCHEMA_ID,
                "manifest_sha256": manifest_sha256,
                "asset_tree_sha256": asset_tree_sha256,
            },
        },
        "integration_contract": {
            **manifest_value["integration_contract"],
            "sha256": _digest(contract),
        },
        "envelope": {
            "build": {
                "package_lock_sha256": manifest_value["build"]["package_lock_sha256"],
                "command_sha256": _digest(canonical_json_bytes(manifest_value["build"]["command"])),
                "node": copy.deepcopy(manifest_value["build"]["node"]),
                "npm": copy.deepcopy(manifest_value["build"]["npm"]),
            },
            "runtime": {
                **copy.deepcopy(manifest_value["server"]["runtime"]),
                "server_tree_sha256": manifest_value["server"]["tree_sha256"],
            },
            "browser": copy.deepcopy(manifest_value["support"]["browsers"][0]),
            "operating_system": copy.deepcopy(manifest_value["support"]["operating_systems"][0]),
        },
    }
    return lock, archive, contract, record, dependency_evidence


def _persistent_fixture_root() -> Path:
    temporary = tempfile.TemporaryDirectory()
    _PERSISTENT_FIXTURE_DIRECTORIES.append(temporary)
    return Path(temporary.name).resolve()


def _artifact_fixture(
    core_commit: str | None,
    *,
    root: Path,
    public: bool = True,
) -> tuple[bytes, dict[str, object], str, str, str, _DependencyEvidence]:
    fixture = WebShellArtifactFixture(root)
    try:
        if public:
            fixture.add_public_legal_files()
        if core_commit is not None and fixture.source_commit != core_commit:
            raise AssertionError("compatibility fixture source commit is not deterministic")
        spec = copy.replace(
            fixture.spec("branespace-web-shell.tar.gz", strict_public=public),
            server_runtime={
                "implementation": "cpython",
                "version": "3.14.5",
                "platform": "darwin",
                "architecture": "arm64",
            },
            operating_systems=({"name": "macos", "version": "26.5.2", "architecture": "arm64"},),
            browsers=(_browser_manifest_identity(),),
        )
        identity = fixture.build_artifact(spec)
        manifest = validate_manifest_bytes(identity.manifest_bytes)
        return (
            identity.path.read_bytes(),
            manifest,
            identity.manifest_sha256,
            identity.asset_tree_sha256,
            fixture.source_commit,
            _DependencyEvidence(
                npm_cache=fixture.npm_cache,
                node_modules=fixture.node_modules,
                project_legal_policy=fixture.project_legal_policy,
            ),
        )
    finally:
        fixture.close()


def _fixture_path(files: dict[str, object], name: str) -> Path:
    value = files[name]
    if not isinstance(value, Path):
        raise AssertionError(f"{name} is not a fixture path")
    return value


def _validate(
    raw: bytes,
    lock: bytes,
    archive: bytes,
    contract: bytes,
    dependency_evidence: _DependencyEvidence,
    *,
    browser_runtime_coordinates: dict[str, object] | None = None,
    expected_record_sha256: str | None = None,
):
    return validate_web_shell_compatibility_record_bytes(
        raw,
        compatibility_lock_bytes=lock,
        shell_archive_bytes=archive,
        integration_contract_bytes=contract,
        **dependency_evidence.as_kwargs(),
        browser_runtime_coordinates=(
            _browser_runtime_coordinates()
            if browser_runtime_coordinates is None
            else browser_runtime_coordinates
        ),
        expected_record_sha256=expected_record_sha256,
    )


def _browser_manifest_identity() -> dict[str, object]:
    coordinates = _browser_runtime_coordinates()
    return {
        "name": "safari",
        "version": coordinates["safari_version"],
        "build": coordinates["safari_build"],
        "bundle_identifier": coordinates["safari_bundle_identifier"],
        "safari_executable_sha256": coordinates["safari_executable_sha256"],
        "safaridriver_version": coordinates["safaridriver_version"],
        "safaridriver_binary_sha256": coordinates["safaridriver_binary_sha256"],
        "safaridriver_version_output_sha256": coordinates["safaridriver_version_output_sha256"],
        "safari_info_plist_sha256": coordinates["safari_info_plist_sha256"],
    }


def _browser_runtime_coordinates() -> dict[str, object]:
    return {
        "safari_version": "26.0",
        "safari_build": "21622.1.18.11.7",
        "safari_bundle_identifier": "com.apple.Safari",
        "safari_executable_sha256": "sha256:" + "1" * 64,
        "safaridriver_version": "Included with Safari 26.0",
        "safaridriver_binary_sha256": "sha256:" + "2" * 64,
        "safaridriver_version_output_sha256": "sha256:" + "3" * 64,
        "safari_info_plist_sha256": "sha256:" + "4" * 64,
    }


def _digest(contents: bytes) -> str:
    return "sha256:" + hashlib.sha256(contents).hexdigest()


def _all_keys(value: object) -> set[str]:
    if type(value) is dict:
        return set(value) | {key for item in value.values() for key in _all_keys(item)}
    if type(value) is list:
        return {key for item in value for key in _all_keys(item)}
    return set()


if __name__ == "__main__":
    unittest.main()


def _desktop_input_fixture(host, *, core_commit="a" * 40, prepared_architecture=None):
    core, dependency_lock = b"captured Core wheel fixture", b"captured dependency lock fixture"
    starter = canonical_json_bytes(
        {
            "schema": "branespace.desktop_starter_inventory.v1",
            "plugins": {"fixture": {"sha256": "b" * 64}},
        }
    )
    preparation = canonical_json_bytes(
        {
            "schema": "branespace.desktop_runtime_preparation.v1",
            "architecture": host.architecture
            if prepared_architecture is None
            else prepared_architecture,
            "dependency_lock_sha256": hashlib.sha256(dependency_lock).hexdigest(),
            "starter_inventory_sha256": hashlib.sha256(starter).hexdigest(),
            "packages": {
                "branespace": {"version": "0.1.0rc1", "sha256": hashlib.sha256(core).hexdigest()}
            },
        }
    )
    return (
        create_desktop_release_inputs(
            core_commit=core_commit,
            core_wheel=core,
            preparation=preparation,
            starter_inventory=starter,
            dependency_lock=dependency_lock,
            observed_host=host,
        ),
        preparation,
        starter,
    )
