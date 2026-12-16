from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import subprocess
import tarfile
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path, PurePosixPath
from unittest.mock import patch

from tests.unit.release.four_role.four_role_lock_fixture import (
    lock_fixture,
)
from tests.unit.release.plugin_source.plugin_source_release_archive_fixtures import (
    archive_files as _archive_files,
)
from tests.unit.release.plugin_source.plugin_source_release_archive_fixtures import (
    archive_sha256 as _archive_sha256,
)
from tests.unit.release.plugin_source.plugin_source_release_archive_fixtures import (
    archive_with_link as _archive_with_link,
)
from tests.unit.release.plugin_source.plugin_source_release_archive_fixtures import (
    archive_with_regular_member as _archive_with_regular_member,
)
from tests.unit.release.plugin_source.plugin_source_release_archive_fixtures import (
    rewrite_archive_file as _rewrite_archive_file,
)
from tests.unit.release.plugin_source.plugin_source_release_archive_fixtures import (
    rewrite_manifest as _rewrite_manifest,
)
from tests.unit.release.plugin_source.plugin_source_release_archive_fixtures import (
    runtime_dependency_manifest_mutations as _runtime_dependency_manifest_mutations,
)
from tools.compatibility.compatibility_primitives import canonical_json_bytes
from tools.plugin_source_release import (
    ROLE_NAMES,
    UNSET_STRICT_PUBLIC_POLICY,
    PluginSourceReleaseError,
    PluginSourceReleasePolicy,
    PluginSourceReleaseSpec,
    PluginSourceRepository,
    build_plugin_source_artifact,
    validate_plugin_source_artifact,
)
from tools.plugin_source_release.capture import (
    catalog_tree_sha256_from_files,
    derive_catalog_from_source,
)
from tools.plugin_source_release.model import (
    AGPL_3_ONLY_LICENSE_SHA256,
    ROLE_BY_NAME,
    SOURCE_DATE_EPOCH,
    CapturedFile,
)
from tools.release_foundation.repository import (
    verify_exact_pinned_worktree as _real_verify_exact_pinned_worktree,
)
from tools.repository.repository_paths import REPOSITORY_ROOT

AGPL_3_ONLY_LICENSE = REPOSITORY_ROOT / "LICENSE"
NOTICE_BYTES = b"Copyright 2026 Branespace contributors\n"


class PluginSourceReleaseTests(unittest.TestCase):
    def test_reproducible_closed_archive_and_public_projection(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = _fixture(Path(raw))
            first = build_plugin_source_artifact(fixture.spec)
            clones = _clone_repositories(fixture)
            second_spec = replace(
                fixture.spec,
                output=fixture.root / "candidate-b.tar.gz",
                repositories=tuple(clones[role] for role in ROLE_NAMES),
            )
            second = build_plugin_source_artifact(second_spec)

            self.assertEqual(first.archive_sha256, second.archive_sha256)
            self.assertEqual(fixture.spec.output.read_bytes(), second_spec.output.read_bytes())
            self.assertEqual(
                first,
                validate_plugin_source_artifact(
                    fixture.spec.output,
                    expected_archive_sha256=first.archive_sha256,
                    compatibility_lock=fixture.lock_path,
                    policy=fixture.policy,
                ),
            )

            files = _archive_files(fixture.spec.output)
            manifest = json.loads(files["manifest.json"])
            projection = json.loads(files["compatibility-projection.json"])
            full_lock = json.loads(fixture.lock_path.read_bytes())
            self.assertEqual(
                [record["role"] for record in manifest["repositories"]], list(ROLE_NAMES)
            )
            self.assertNotIn("plugin_id", manifest)
            self.assertNotIn("plugin_version", manifest)
            self.assertEqual(
                set(projection),
                {
                    "schema_id",
                    "schema_version",
                    "full_compatibility_lock_sha256",
                    "release",
                    "source_pins",
                    "catalogs",
                    "plugins",
                    "provider_sidecars",
                },
            )
            for private_name in (
                "qualified_host",
                "ollama",
                "models",
                "operator_documents",
                "acceptance",
                "evidence",
            ):
                self.assertNotIn(private_name, projection)
            by_role = {record["role"]: record for record in manifest["repositories"]}
            self.assertTrue(all("public_url" not in record for record in by_role.values()))
            for record in by_role.values():
                runtime = record["runtime_dependencies"]
                self.assertEqual(
                    runtime["declaration"]["declared_external_python_distributions"],
                    [],
                )
                self.assertEqual(
                    runtime["declaration"]["declared_external_python_import_roots"],
                    [],
                )
                self.assertEqual(
                    runtime["declaration"]["host_provided_python_import_roots"],
                    ["branespace"],
                )
                self.assertEqual(
                    runtime["static_corroboration"]["result"],
                    "no_undeclared_external_import_syntax_observed",
                )
                self.assertEqual(
                    runtime["qualification_binding"]["status"],
                    "required_external_evidence",
                )
                binding = runtime["qualification_binding"]
                self.assertEqual(
                    binding["qualification_authority"],
                    "held_full_compatibility_lock_release_procedure",
                )
                self.assertEqual(binding["descriptive_verifier_path"], "scripts/verify.py")
                self.assertEqual(binding["repository_commit"], record["commit"])
                self.assertEqual(binding["git_tree_sha1"], record["git_tree_sha1"])
                self.assertEqual(binding["source_tree_sha256"], record["source_tree_sha256"])
                self.assertEqual(
                    binding["runtime_artifact_revision"],
                    projection["plugins"][record["plugin_key"]]["runtime_artifact_revision"],
                )
                self.assertEqual(
                    binding["static_corroboration_sha256"],
                    runtime["static_corroboration"]["record_sha256"],
                )
                self.assertEqual(
                    binding["host_provided_core_wheel"],
                    full_lock["artifacts"]["core_wheel"],
                )
            self.assertEqual(
                {item["id"] for item in by_role["ollama_provider"]["external_prerequisites"]},
                {"ollama_service_and_models"},
            )
            self.assertEqual(
                {item["id"] for item in by_role["openai_provider"]["external_prerequisites"]},
                {"openai_api"},
            )
            self.assertEqual(
                {
                    item["id"]
                    for item in by_role["macos_computer_resource"]["external_prerequisites"]
                },
                {"macos_host"},
            )
            self.assertIn(b'"spdxVersion":"SPDX-2.3"', files["legal/sbom.spdx.json"])
            spdx = json.loads(files["legal/sbom.spdx.json"])
            self.assertTrue(
                all(
                    package["licenseDeclared"] == "AGPL-3.0-only"
                    and package["licenseConcluded"] == "AGPL-3.0-only"
                    for package in spdx["packages"]
                )
            )
            self.assertEqual(manifest["legal"]["license_expression"], "AGPL-3.0-only")
            self.assertTrue(
                all(package["downloadLocation"] == "NOASSERTION" for package in spdx["packages"])
            )
            self.assertEqual(manifest["source_date_epoch"], SOURCE_DATE_EPOCH)
            raw_archive = fixture.spec.output.read_bytes()
            self.assertEqual(int.from_bytes(raw_archive[4:8], "little"), SOURCE_DATE_EPOCH)
            with tarfile.open(
                fileobj=io.BytesIO(gzip.decompress(raw_archive)),
                mode="r:",
            ) as archive:
                self.assertTrue(
                    all(member.mtime == SOURCE_DATE_EPOCH for member in archive.getmembers())
                )
            self.assertIn(
                manifest["compatibility"]["full_lock_sha256"].removeprefix("sha256:"),
                manifest["legal"]["spdx_document_namespace"],
            )
            self.assertIn(b"not included in this archive", files["legal/THIRD_PARTY_NOTICES.txt"])

    def test_strict_default_policy_and_unapproved_owner_inputs_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = _fixture(Path(raw))
            unset = replace(fixture.spec, output=fixture.root / "unset.tar.gz")
            unset = replace(unset, policy=UNSET_STRICT_PUBLIC_POLICY)
            with self.assertRaisesRegex(PluginSourceReleaseError, "LICENSE policy is unset"):
                build_plugin_source_artifact(unset)

            wrong_notice = PluginSourceReleasePolicy(
                approved_notice_sha256="sha256:" + "0" * 64,
                approved_license_sha256=AGPL_3_ONLY_LICENSE_SHA256,
                approved_license_expression="AGPL-3.0-only",
            )
            with self.assertRaisesRegex(PluginSourceReleaseError, "NOTICE differs"):
                build_plugin_source_artifact(
                    replace(
                        fixture.spec,
                        output=fixture.root / "wrong-notice.tar.gz",
                        policy=wrong_notice,
                    )
                )

    def test_external_python_runtime_dependency_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = _fixture(Path(raw))
            contract = ROLE_BY_NAME["memory"]
            files = list(_source_files(fixture.repositories["memory"].root))
            runtime_index = next(
                index for index, file in enumerate(files) if file.relative == "runtime.py"
            )
            files[runtime_index] = CapturedFile(
                relative="runtime.py",
                mode=0o644,
                contents=b"import requests\n",
            )
            with self.assertRaisesRegex(PluginSourceReleaseError, "undeclared external"):
                derive_catalog_from_source(contract, tuple(files))

    def test_relative_closure_is_corroborated_and_dynamic_imports_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = _fixture(Path(raw))
            contract = ROLE_BY_NAME["memory"]
            files = _runtime_variant(
                _source_files(fixture.repositories["memory"].root),
                {
                    "runtime_pkg/__init__.py": b"",
                    "runtime_pkg/helper.py": b"VALUE = 1\n",
                    "runtime_pkg/runtime.py": b"from .helper import VALUE\n",
                },
            )
            _catalog, _plugin, corroboration = derive_catalog_from_source(contract, files)
            self.assertEqual(
                corroboration["result"],
                "no_undeclared_external_import_syntax_observed",
            )

            unresolved_sources = (
                b"from .missing import VALUE\n",
                b"from . import missing\n",
                b"import runtime_pkg.missing\n",
            )
            for unresolved_source in unresolved_sources:
                with self.subTest(unresolved_source=unresolved_source):
                    unresolved = _runtime_variant(
                        _source_files(fixture.repositories["memory"].root),
                        {
                            "runtime_pkg/__init__.py": b"",
                            "runtime_pkg/runtime.py": unresolved_source,
                        },
                    )
                    with self.assertRaisesRegex(
                        PluginSourceReleaseError,
                        "relative.*closure|local.*closure",
                    ):
                        derive_catalog_from_source(contract, unresolved)

            dynamic_sources = (
                b'import importlib as loader\nloader.import_module("requests")\n',
                b'from importlib import import_module as load\nload("requests")\n',
                b'import builtins as runtime_builtins\nruntime_builtins.__import__("requests")\n',
                b'import importlib\ngetattr(importlib, "import_module")("requests")\n',
                b'import importlib\nname = "requests"\nimportlib.import_module(name)\n',
                b'exec("import requests")\n',
            )
            source = _source_files(fixture.repositories["memory"].root)
            for dynamic_source in dynamic_sources:
                with self.subTest(dynamic_source=dynamic_source):
                    variant = _replace_source_file(source, "runtime.py", dynamic_source)
                    with self.assertRaisesRegex(
                        PluginSourceReleaseError,
                        "dynamic import|code generation",
                    ):
                        derive_catalog_from_source(contract, variant)

    def test_stale_lock_dirty_tree_and_index_flags_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = _fixture(Path(raw))
            stale = json.loads(fixture.lock_path.read_bytes())
            stale["source_pins"]["memory"]["commit"] = "a" * 40
            fixture.lock_path.write_bytes(canonical_json_bytes(stale))
            with self.assertRaisesRegex(PluginSourceReleaseError, "coordinate differs"):
                build_plugin_source_artifact(fixture.spec)

        with tempfile.TemporaryDirectory() as raw:
            fixture = _fixture(Path(raw))
            memory = fixture.repositories["memory"].root
            (memory / ".cache").mkdir()
            (memory / ".cache/ignored.txt").write_text("ignored\n", encoding="utf-8")
            with self.assertRaisesRegex(PluginSourceReleaseError, "exact source verification"):
                build_plugin_source_artifact(fixture.spec)

        with tempfile.TemporaryDirectory() as raw:
            fixture = _fixture(Path(raw))
            memory = fixture.repositories["memory"].root
            _git(memory, "update-index", "--assume-unchanged", "runtime.py")
            with self.assertRaisesRegex(PluginSourceReleaseError, "exact source verification"):
                build_plugin_source_artifact(fixture.spec)

        with tempfile.TemporaryDirectory() as raw:
            fixture = _fixture(Path(raw))
            original = fixture.repositories["memory"]
            _git(
                original.root,
                "update-index",
                "--add",
                "--cacheinfo",
                f"160000,{original.commit},vendor",
            )
            _git(
                original.root,
                "-c",
                "commit.gpgsign=false",
                "commit",
                "--quiet",
                "-m",
                "unsupported gitlink",
            )
            commit = _git(original.root, "rev-parse", "HEAD").stdout.strip()
            replacement = replace(original, commit=commit)
            lock = json.loads(fixture.lock_path.read_bytes())
            lock["source_pins"]["memory"]["commit"] = commit
            fixture.lock_path.write_bytes(canonical_json_bytes(lock))
            repositories = tuple(
                replacement if repository.role == "memory" else repository
                for repository in fixture.spec.repositories
            )
            with self.assertRaisesRegex(PluginSourceReleaseError, "exact source verification"):
                build_plugin_source_artifact(
                    replace(
                        fixture.spec,
                        output=fixture.root / "submodule.tar.gz",
                        repositories=repositories,
                    )
                )

    def test_archive_trailing_stream_links_and_substitution_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = _fixture(Path(raw))
            identity = build_plugin_source_artifact(fixture.spec)

            with self.assertRaisesRegex(PluginSourceReleaseError, "authenticated outer digest"):
                validate_plugin_source_artifact(
                    fixture.spec.output,
                    expected_archive_sha256="sha256:" + "0" * 64,
                    compatibility_lock=fixture.root / "missing-lock.json",
                    policy=fixture.policy,
                )

            trailing = fixture.root / "trailing.tar.gz"
            trailing.write_bytes(fixture.spec.output.read_bytes() + b"trailing")
            with self.assertRaisesRegex(PluginSourceReleaseError, "trailing"):
                validate_plugin_source_artifact(
                    trailing,
                    expected_archive_sha256=_archive_sha256(trailing),
                    compatibility_lock=fixture.lock_path,
                    policy=fixture.policy,
                )

            linked = fixture.root / "linked.tar.gz"
            linked.write_bytes(_archive_with_link(fixture.spec.output.read_bytes()))
            with self.assertRaisesRegex(PluginSourceReleaseError, "unsupported|link or special"):
                validate_plugin_source_artifact(
                    linked,
                    expected_archive_sha256=_archive_sha256(linked),
                    compatibility_lock=fixture.lock_path,
                    policy=fixture.policy,
                )

            extra = fixture.root / "extra.tar.gz"
            extra.write_bytes(
                _archive_with_regular_member(
                    fixture.spec.output.read_bytes(),
                    "branespace-first-party-plugin-sources/undeclared.txt",
                )
            )
            with self.assertRaisesRegex(PluginSourceReleaseError, "undeclared material"):
                validate_plugin_source_artifact(
                    extra,
                    expected_archive_sha256=_archive_sha256(extra),
                    compatibility_lock=fixture.lock_path,
                    policy=fixture.policy,
                )

            traversal = fixture.root / "traversal.tar.gz"
            traversal.write_bytes(
                _archive_with_regular_member(
                    fixture.spec.output.read_bytes(),
                    "branespace-first-party-plugin-sources/../escape.txt",
                )
            )
            with self.assertRaisesRegex(PluginSourceReleaseError, "unsafe"):
                validate_plugin_source_artifact(
                    traversal,
                    expected_archive_sha256=_archive_sha256(traversal),
                    compatibility_lock=fixture.lock_path,
                    policy=fixture.policy,
                )

            substituted = fixture.root / "substituted.tar.gz"
            raw_bytes = bytearray(fixture.spec.output.read_bytes())
            raw_bytes[len(raw_bytes) // 2] ^= 1
            substituted.write_bytes(raw_bytes)
            with self.assertRaises(PluginSourceReleaseError):
                validate_plugin_source_artifact(
                    substituted,
                    expected_archive_sha256=_archive_sha256(substituted),
                    compatibility_lock=fixture.lock_path,
                    policy=fixture.policy,
                )

            alternate_lock = json.loads(fixture.lock_path.read_bytes())
            alternate_lock["source_pins"]["core"]["commit"] = "b" * 40
            alternate_path = fixture.root / "alternate-lock.json"
            alternate_path.write_bytes(canonical_json_bytes(alternate_lock))
            with self.assertRaisesRegex(PluginSourceReleaseError, "coordinate is invalid"):
                validate_plugin_source_artifact(
                    fixture.spec.output,
                    expected_archive_sha256=identity.archive_sha256,
                    compatibility_lock=alternate_path,
                    policy=fixture.policy,
                )

    def test_noncatalog_source_epoch_and_namespace_mutations_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = _fixture(Path(raw))
            build_plugin_source_artifact(fixture.spec)
            original = fixture.spec.output.read_bytes()

            source_mutation = fixture.root / "source-mutation.tar.gz"
            source_mutation.write_bytes(
                _rewrite_archive_file(
                    original,
                    "sources/memory/README.md",
                    b"# altered noncatalog source under unchanged commit\n",
                )
            )
            with self.assertRaisesRegex(
                PluginSourceReleaseError,
                "source files record|source tree inventory",
            ):
                validate_plugin_source_artifact(
                    source_mutation,
                    expected_archive_sha256=_archive_sha256(source_mutation),
                    compatibility_lock=fixture.lock_path,
                    policy=fixture.policy,
                )

            epoch_mutation = fixture.root / "epoch-mutation.tar.gz"
            epoch_mutation.write_bytes(
                _rewrite_manifest(
                    original,
                    lambda manifest: manifest.__setitem__(
                        "source_date_epoch",
                        SOURCE_DATE_EPOCH - 1,
                    ),
                )
            )
            with self.assertRaisesRegex(PluginSourceReleaseError, "release epoch"):
                validate_plugin_source_artifact(
                    epoch_mutation,
                    expected_archive_sha256=_archive_sha256(epoch_mutation),
                    compatibility_lock=fixture.lock_path,
                    policy=fixture.policy,
                )

            namespace_mutation = fixture.root / "namespace-mutation.tar.gz"
            namespace_mutation.write_bytes(
                _rewrite_manifest(
                    original,
                    lambda manifest: manifest["legal"].__setitem__(
                        "spdx_document_namespace",
                        "https://branespace.ai/spdx/attacker-selected",
                    ),
                )
            )
            with self.assertRaisesRegex(PluginSourceReleaseError, "release-derived"):
                validate_plugin_source_artifact(
                    namespace_mutation,
                    expected_archive_sha256=_archive_sha256(namespace_mutation),
                    compatibility_lock=fixture.lock_path,
                    policy=fixture.policy,
                )

            for label, mutated_bytes in _runtime_dependency_manifest_mutations(original).items():
                with self.subTest(label=label):
                    mutation = fixture.root / f"{label}-mutation.tar.gz"
                    mutation.write_bytes(mutated_bytes)
                    with self.assertRaisesRegex(
                        PluginSourceReleaseError,
                        "dependency declaration or qualification binding",
                    ):
                        validate_plugin_source_artifact(
                            mutation,
                            expected_archive_sha256=_archive_sha256(mutation),
                            compatibility_lock=fixture.lock_path,
                            policy=fixture.policy,
                        )

    def test_source_link_and_publication_race_fail_without_output(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = _fixture(Path(raw))
            memory = fixture.repositories["memory"].root
            (memory / "runtime.py").unlink()
            (memory / "runtime.py").symlink_to("README.md")
            with self.assertRaisesRegex(PluginSourceReleaseError, "exact source verification"):
                build_plugin_source_artifact(fixture.spec)
            self.assertFalse(fixture.spec.output.exists())

        with tempfile.TemporaryDirectory() as raw:
            fixture = _fixture(Path(raw))
            with (
                patch(
                    "tools.plugin_source_release.artifact.validate_plugin_source_artifact",
                    side_effect=PluginSourceReleaseError("simulated replay failure"),
                ),
                self.assertRaisesRegex(PluginSourceReleaseError, "simulated replay failure"),
            ):
                build_plugin_source_artifact(fixture.spec)
            self.assertFalse(fixture.spec.output.exists())

        with tempfile.TemporaryDirectory() as raw:
            fixture = _fixture(Path(raw))
            calls = 0

            def fail_post_publication_currentness(*args: object, **kwargs: object) -> Path:
                nonlocal calls
                calls += 1
                if calls == len(ROLE_NAMES) + 1:
                    raise PluginSourceReleaseError("simulated post-publication source race")
                return _real_verify_exact_pinned_worktree(*args, **kwargs)

            with (
                patch(
                    "tools.plugin_source_release.artifact.verify_exact_pinned_worktree",
                    side_effect=fail_post_publication_currentness,
                ),
                self.assertRaisesRegex(PluginSourceReleaseError, "during published candidate"),
            ):
                build_plugin_source_artifact(fixture.spec)
            self.assertFalse(fixture.spec.output.exists())

        with tempfile.TemporaryDirectory() as raw:
            fixture = _fixture(Path(raw))
            replacement = fixture.root / "replacement.bin"
            replacement.write_bytes(b"user replacement\n")

            def replace_then_fail(path: Path, **_kwargs: object) -> object:
                os.replace(replacement, path)
                raise PluginSourceReleaseError("simulated replay substitution")

            with (
                patch(
                    "tools.plugin_source_release.artifact.validate_plugin_source_artifact",
                    side_effect=replace_then_fail,
                ),
                self.assertRaisesRegex(PluginSourceReleaseError, "exact-inode rollback"),
            ):
                build_plugin_source_artifact(fixture.spec)
            self.assertEqual(fixture.spec.output.read_bytes(), b"user replacement\n")

        with tempfile.TemporaryDirectory() as raw:
            fixture = _fixture(Path(raw))
            fixture.spec.output.write_bytes(b"user-owned-output\n")
            with self.assertRaisesRegex(PluginSourceReleaseError, "output already exists"):
                build_plugin_source_artifact(fixture.spec)
            self.assertEqual(fixture.spec.output.read_bytes(), b"user-owned-output\n")

        with tempfile.TemporaryDirectory() as raw:
            fixture = _fixture(Path(raw))
            with (
                patch(
                    "tools.plugin_source_release.artifact.verify_exact_pinned_worktree",
                    side_effect=PluginSourceReleaseError("simulated final source race"),
                ),
                self.assertRaisesRegex(PluginSourceReleaseError, "changed before"),
            ):
                build_plugin_source_artifact(fixture.spec)
            self.assertFalse(fixture.spec.output.exists())


class _Fixture:
    def __init__(
        self,
        *,
        root: Path,
        spec: PluginSourceReleaseSpec,
        repositories: dict[str, PluginSourceRepository],
        lock_path: Path,
        policy: PluginSourceReleasePolicy,
    ) -> None:
        self.root = root
        self.spec = spec
        self.repositories = repositories
        self.lock_path = lock_path
        self.policy = policy


def _fixture(root: Path) -> _Fixture:
    root = root.resolve(strict=True)
    license_path = root / "LICENSE"
    license_path.write_bytes(AGPL_3_ONLY_LICENSE.read_bytes())
    notice_path = root / "NOTICE"
    notice_path.write_bytes(NOTICE_BYTES)
    repositories: dict[str, PluginSourceRepository] = {}
    for role in ROLE_NAMES:
        contract = ROLE_BY_NAME[role]
        repository_root = root / "repositories" / role
        plugin_root = (
            repository_root
            if contract.source_root == PurePosixPath(".")
            else repository_root.joinpath(*contract.source_root.parts)
        )
        plugin_root.mkdir(parents=True)
        manifest = {
            "id": contract.plugin_id,
            "name": f"Fixture {role}",
            "version": "1.0.0",
            "type": "provider",
            "entrypoints": {"python": "runtime:register"},
            "runtime_artifacts": ["runtime.py"],
            "capabilities": {"contracts": [], "provides": [], "requires": []},
            "brane_types": [],
            "relation_types": [],
            "event_types": [],
            "projections": [],
            "streams": [],
            "migrations": [],
            "settings_schema": {},
        }
        (plugin_root / "plugin.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        (plugin_root / "runtime.py").write_text(
            "def register(*_args, **_kwargs):\n    return None\n",
            encoding="utf-8",
        )
        (repository_root / "README.md").write_text(f"# {role}\n", encoding="utf-8")
        (repository_root / ".gitignore").write_text(".cache/\n", encoding="utf-8")
        _git(repository_root, "init", "--quiet")
        _git(repository_root, "config", "user.name", "Release Fixture")
        _git(repository_root, "config", "user.email", "release-fixture@example.invalid")
        _git(repository_root, "add", "--all")
        _git(
            repository_root,
            "-c",
            "commit.gpgsign=false",
            "commit",
            "--quiet",
            "-m",
            "fixture",
        )
        commit = _git(repository_root, "rev-parse", "HEAD").stdout.strip()
        repositories[role] = PluginSourceRepository(
            role=role,
            repository_id=contract.repository_id,
            root=repository_root,
            commit=commit,
        )

    lock = lock_fixture()
    for role, repository in repositories.items():
        contract = ROLE_BY_NAME[role]
        lock["source_pins"][role] = {
            "repository_id": repository.repository_id,
            "commit": repository.commit,
        }
        source_files = _source_files(repository.root)
        catalog_files, plugin_record, _corroboration = derive_catalog_from_source(
            contract,
            source_files,
        )
        lock["plugins"][contract.plugin_key] = dict(plugin_record)
        lock["catalogs"][role]["tree_sha256"] = catalog_tree_sha256_from_files(catalog_files)

    plugin_by_id = {record["plugin_id"]: record for record in lock["plugins"].values()}
    for sidecar in lock["provider_sidecars"].values():
        plugin = plugin_by_id[sidecar["provider_plugin_id"]]
        sidecar["activated_manifest_digest"] = plugin["activated_manifest_digest"]
        sidecar["runtime_artifact_revision"] = plugin["runtime_artifact_revision"]
    lock_path = root / "compatibility-lock.json"
    lock_path.write_bytes(canonical_json_bytes(lock))
    policy = PluginSourceReleasePolicy(
        approved_notice_sha256="sha256:" + hashlib.sha256(NOTICE_BYTES).hexdigest(),
        approved_license_sha256=AGPL_3_ONLY_LICENSE_SHA256,
        approved_license_expression="AGPL-3.0-only",
    )
    spec = PluginSourceReleaseSpec(
        output=root / "candidate-a.tar.gz",
        compatibility_lock=lock_path,
        repositories=tuple(repositories[role] for role in reversed(ROLE_NAMES)),
        shared_license=license_path,
        shared_notice=notice_path,
        policy=policy,
    )
    return _Fixture(
        root=root,
        spec=spec,
        repositories=repositories,
        lock_path=lock_path,
        policy=policy,
    )


def _source_files(root: Path) -> tuple[CapturedFile, ...]:
    files: list[CapturedFile] = []
    listing = _git(root, "ls-tree", "-r", "--name-only", "HEAD").stdout.splitlines()
    for relative in listing:
        path = root / relative
        mode = 0o755 if os.access(path, os.X_OK) else 0o644
        files.append(CapturedFile(relative=relative, mode=mode, contents=path.read_bytes()))
    return tuple(sorted(files, key=lambda file: file.relative))


def _replace_source_file(
    files: tuple[CapturedFile, ...],
    relative: str,
    contents: bytes,
) -> tuple[CapturedFile, ...]:
    replaced = False
    result: list[CapturedFile] = []
    for file in files:
        if file.relative == relative:
            result.append(CapturedFile(relative=relative, mode=file.mode, contents=contents))
            replaced = True
        else:
            result.append(file)
    if not replaced:
        result.append(CapturedFile(relative=relative, mode=0o644, contents=contents))
    return tuple(sorted(result, key=lambda file: file.relative))


def _runtime_variant(
    files: tuple[CapturedFile, ...],
    runtime_files: dict[str, bytes],
) -> tuple[CapturedFile, ...]:
    by_path = {file.relative: file for file in files}
    manifest = json.loads(by_path["plugin.json"].contents)
    manifest["runtime_artifacts"] = list(runtime_files)
    manifest["entrypoints"] = {"python": "runtime_pkg.runtime:register"}
    result = _replace_source_file(files, "plugin.json", canonical_json_bytes(manifest))
    for relative, contents in runtime_files.items():
        result = _replace_source_file(result, relative, contents)
    return result


def _clone_repositories(fixture: _Fixture) -> dict[str, PluginSourceRepository]:
    clones: dict[str, PluginSourceRepository] = {}
    for role in ROLE_NAMES:
        source = fixture.repositories[role]
        target = fixture.root / "clones" / role
        target.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ("git", "clone", "--quiet", "--no-hardlinks", str(source.root), str(target)),
            check=True,
            capture_output=True,
            text=True,
            timeout=20,
        )
        _git(target, "checkout", "--quiet", "--detach", source.commit)
        clones[role] = replace(source, root=target)
    return clones


def _git(root: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ("git", "-C", str(root), "-c", "maintenance.auto=false", *arguments),
        check=True,
        capture_output=True,
        text=True,
        timeout=20,
    )


if __name__ == "__main__":
    unittest.main()
