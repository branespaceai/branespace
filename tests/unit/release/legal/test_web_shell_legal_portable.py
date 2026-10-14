"""Exact legal evidence for platform-optional production dependency trees."""

from __future__ import annotations

import copy
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from tests.unit.release.legal.test_web_shell_legal import (
    _MIT,
    _add_package,
    _finish_fixture,
    _fixture_directories,
    _json,
    _write_source,
)
from tools.web_shell.legal.web_shell_legal import (
    LegalInputError,
    build_legal_bundle,
    validate_legal_bundle,
)
from tools.web_shell.legal.web_shell_legal_inventory import load_lock
from tools.web_shell.legal.web_shell_legal_scope import (
    classify_materialization,
    portable_build_target,
    validate_build_target,
    validate_coordinate_records,
    validate_materialization_graph,
)
from tools.web_shell.legal.web_shell_legal_support import canonical_json_bytes


def _portable_fixture(
    root: Path,
    *,
    required: bool = False,
    shared: bool = False,
    installed_binary: bool = False,
    binary_os: str = "win32",
    binary_cpu: str = "x64",
    binary_libc: str | None = None,
):
    source, cache, modules, dist = _fixture_directories(root)
    entries = {}
    caches = {}
    alpha_required = {"platform-binary": "2.0.0"} if required else {}
    if shared:
        alpha_required["wasm-helper"] = "3.0.0"
    for name, version, options in (
        (
            "alpha",
            "1.0.0",
            {
                "dependencies": alpha_required,
                "optional_dependencies": {} if required else {"platform-binary": "2.0.0"},
            },
        ),
        (
            "platform-binary",
            "2.0.0",
            {
                "dependencies": {"wasm-helper": "3.0.0"},
                "optional": True,
                "os_restrictions": [binary_os],
                "cpu_restrictions": [binary_cpu],
                "install": installed_binary,
                "cache": installed_binary,
            },
        ),
        (
            "wasm-helper",
            "3.0.0",
            {
                "optional": not shared,
                "install": shared or installed_binary,
                "cache": shared or installed_binary,
            },
        ),
    ):
        added = _add_package(
            cache,
            modules,
            name=name,
            version=version,
            license_id="MIT",
            files={"LICENSE": _MIT},
            **options,
        )
        entries[f"node_modules/{name}"] = added["entry"]
        caches[name] = added["cache_path"]
    if binary_libc is not None:
        entries["node_modules/platform-binary"]["libc"] = [binary_libc]
    package, lock = _write_source(
        source, entries, dependencies={"alpha": "1.0.0"}, dev_dependencies={}
    )
    return _finish_fixture(root, source, cache, modules, dist, package, lock, caches)


class PortableLegalMaterializationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.target = portable_build_target(platform="darwin", architecture="arm64", libc=None)

    def test_optional_production_exclusions_round_trip_with_exact_sources(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _portable_fixture(Path(temporary).resolve())
            with self.assertRaisesRegex(LegalInputError, "not optional build-only"):
                build_legal_bundle(fixture.spec(), _project_legal_policy=fixture.project_policy)
            identity = build_legal_bundle(
                replace(fixture.spec(), build_target=self.target),
                _project_legal_policy=fixture.project_policy,
            )
            self.assertEqual(
                validate_legal_bundle(identity.path, **fixture.exact_validation()), identity
            )
            self.assertEqual(identity.full_lock_package_count, 3)
            self.assertEqual(identity.authenticated_installed_package_count, 1)
            self.assertEqual(identity.lock_only_excluded_optional_package_count, 2)
            self.assertTrue(identity.authenticated_cache)
            manifest = _json(identity.path / "manifest.json")
            self.assertEqual(manifest["inputs"]["build_target"], self.target)
            inventory = manifest["lock_inventory"]
            self.assertEqual(inventory["schema_id"], "branespace.npm_lock_materialization.v2")
            self.assertEqual(inventory["root"]["required_dependencies"], ["node_modules/alpha"])
            coordinates = {item["name"]: item for item in inventory["coordinates"]}
            self.assertEqual(coordinates["platform-binary"]["scope"], "production")
            self.assertEqual(
                coordinates["wasm-helper"]["exclusion_roots"], ["node_modules/platform-binary"]
            )
            self.assertFalse(fixture.cache_files["platform-binary"].exists())
            self.assertEqual([item["name"] for item in inventory["packages"]], ["alpha"])

    def test_required_edge_cannot_be_hidden_by_optional_package_flag(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _portable_fixture(Path(temporary).resolve(), required=True)
            with self.assertRaisesRegex(LegalInputError, "omit a required dependency"):
                classify_materialization(
                    load_lock(fixture.package_lock, fixture.package_json),
                    fixture.node_modules,
                    build_target=self.target,
                )

    def test_shared_mandatory_descendant_is_retained(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _portable_fixture(Path(temporary).resolve(), shared=True)
            scope = classify_materialization(
                load_lock(fixture.package_lock, fixture.package_json),
                fixture.node_modules,
                build_target=self.target,
            )
            self.assertEqual(scope.excluded_paths, ("node_modules/platform-binary",))
            self.assertIn("node_modules/wasm-helper", scope.authenticated_paths)

    def test_applicable_optional_missing_and_incompatible_installed_are_rejected(self) -> None:
        for options, message in (
            ({"binary_os": "darwin", "binary_cpu": "arm64"}, "host-applicable"),
            ({"installed_binary": True}, "incompatible with the exact build target"),
        ):
            with self.subTest(options=options), tempfile.TemporaryDirectory() as temporary:
                fixture = _portable_fixture(Path(temporary).resolve(), **options)
                with self.assertRaisesRegex(LegalInputError, message):
                    classify_materialization(
                        load_lock(fixture.package_lock, fixture.package_json),
                        fixture.node_modules,
                        build_target=self.target,
                    )

    def test_linux_libc_and_windows_cpu_select_exact_optional_nodes(self) -> None:
        for platform, architecture, libc, options in (
            (
                "linux",
                "arm64",
                "glibc",
                {"binary_os": "linux", "binary_cpu": "arm64", "binary_libc": "musl"},
            ),
            (
                "linux",
                "x64",
                "musl",
                {"binary_os": "linux", "binary_cpu": "x64", "binary_libc": "glibc"},
            ),
            ("win32", "arm64", None, {"binary_os": "win32", "binary_cpu": "x64"}),
        ):
            with (
                self.subTest(platform=platform, libc=libc),
                tempfile.TemporaryDirectory() as temporary,
            ):
                fixture = _portable_fixture(Path(temporary).resolve(), **options)
                scope = classify_materialization(
                    load_lock(fixture.package_lock, fixture.package_json),
                    fixture.node_modules,
                    build_target=portable_build_target(
                        platform=platform, architecture=architecture, libc=libc
                    ),
                )
                self.assertEqual(scope.authenticated_paths, ("node_modules/alpha",))

    def test_closed_target_rejects_missing_unknown_and_invalid_coordinates(self) -> None:
        variants = (
            {**self.target, "platform": "linux"},
            {**self.target, "libc": "glibc"},
            {**self.target, "architecture": "aarch64"},
            {**self.target, "node_version": "24.16.1"},
            {**self.target, "extra": True},
            {key: value for key, value in self.target.items() if key != "libc"},
        )
        for target in variants:
            with self.subTest(target=target), self.assertRaises(LegalInputError):
                validate_build_target(target)

    def test_serialized_graph_cannot_omit_a_required_root_or_edge(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _portable_fixture(Path(temporary).resolve())
            scope = classify_materialization(
                load_lock(fixture.package_lock, fixture.package_json),
                fixture.node_modules,
                build_target=self.target,
            )
            coordinates = list(scope.coordinates)
            for root_required, edge_required in (
                (["node_modules/alpha", "node_modules/platform-binary"], False),
                (["node_modules/alpha"], True),
            ):
                records = copy.deepcopy(coordinates)
                if edge_required:
                    records[0]["required_dependencies"] = ["node_modules/platform-binary"]
                records = validate_coordinate_records(records, build_target=self.target)
                with self.assertRaisesRegex(LegalInputError, "omit a required dependency"):
                    validate_materialization_graph(
                        records,
                        root_production_dependencies=["node_modules/alpha"],
                        root_build_dependencies=[],
                        root_required_dependencies=root_required,
                    )

    def test_exact_replay_rejects_forged_target_and_v1_relabelling(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _portable_fixture(Path(temporary).resolve())
            identity = build_legal_bundle(
                replace(fixture.spec(), build_target=self.target),
                _project_legal_policy=fixture.project_policy,
            )
            path = identity.path / "manifest.json"
            original = _json(path)
            for mutate in (
                lambda manifest: manifest["inputs"]["build_target"].update(architecture="x64"),
                lambda manifest: manifest["lock_inventory"].update(
                    schema_id="branespace.npm_lock_materialization.v1"
                ),
            ):
                changed = copy.deepcopy(original)
                mutate(changed)
                path.write_bytes(canonical_json_bytes(changed))
                with self.assertRaises(LegalInputError):
                    validate_legal_bundle(identity.path, **fixture.exact_validation())

    def test_dist_containing_excluded_identity_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _portable_fixture(Path(temporary).resolve())
            (fixture.dist / "assets/app.js").write_bytes(b"console.log('platform-binary');\n")
            with self.assertRaisesRegex(LegalInputError, "identity appears in browser dist"):
                build_legal_bundle(
                    replace(fixture.spec(), build_target=self.target),
                    _project_legal_policy=fixture.project_policy,
                )
            self.assertFalse(fixture.output.exists())
