from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tests.unit.release.plugin_source.test_plugin_source_release import _git
from tools.compatibility.compatibility_lock import (
    ACCEPTANCE_AUDIT_SCHEMA_PATH,
    SCHEMA_PATH,
    acceptance_gate_names,
)
from tools.compatibility.compatibility_primitives import CompatibilityLockError
from tools.compatibility.operator_documents import (
    BUNDLE_DOCUMENTS,
    REFERENCED_SCHEMA_ROLES,
    bundle_documents_for,
    require_schema_dependencies,
)
from tools.compatibility.schema_documents import load_release_schema
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.source_coordinates import SourcePin
from tools.release_lock_creation.git_capture import ExactRepository
from tools.release_lock_creation.orchestration import _capture_operator_documents
from tools.release_support.bundle import BundleRepository, _verify_operator_document_sources
from tools.repository.repository_paths import REPOSITORY_ROOT


class ReleaseSchemaDocumentTests(unittest.TestCase):
    def test_only_closed_local_document_references_are_loaded(self):
        for reference in (
            "https://example.invalid/schema",
            "../source-pins-v1.schema.json",
            "/tmp/source-pins-v1.schema.json",
            "other.schema.json",
            "#/$defs/../x",
        ):
            with self.subTest(reference=reference), tempfile.TemporaryDirectory() as raw:
                path = Path(raw) / "root.json"
                path.write_text(json.dumps({"$ref": reference}))
                with self.assertRaises(CompatibilityLockError):
                    load_release_schema(path)

    def test_references_are_required_in_bundle_and_old_inline_schemas_still_work(self):
        records = {role: {} for role, _destination in BUNDLE_DOCUMENTS.values()}
        legacy = {
            role: value for role, value in records.items() if role not in REFERENCED_SCHEMA_ROLES
        }
        self.assertEqual(len(bundle_documents_for(records)), len(records))
        self.assertEqual(len(bundle_documents_for(legacy)), len(legacy))
        require_schema_dependencies("compatibility_lock_schema", b'{"type":"object"}', legacy)
        for role, path in (
            ("compatibility_lock_schema", SCHEMA_PATH),
            ("acceptance_audit_schema", ACCEPTANCE_AUDIT_SCHEMA_PATH),
        ):
            require_schema_dependencies(role, path.read_bytes(), records)
            with self.assertRaises(ReleaseValidationError):
                require_schema_dependencies(role, path.read_bytes(), legacy)
        with self.assertRaises(ReleaseValidationError):
            bundle_documents_for(records | {"unadmitted": {}})

    def test_git_pinned_bundle_round_trip_requires_the_imported_schemas(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            source = root / "source"
            bundle = root / "bundle"
            source.mkdir()
            bundle.mkdir()
            for relative, (_role, destination) in BUNDLE_DOCUMENTS.items():
                contents = (REPOSITORY_ROOT / relative).read_bytes()
                for path in (source / relative, bundle / destination):
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(contents)
            _git(source, "init", "--quiet")
            _git(source, "config", "user.name", "Release Fixture")
            _git(source, "config", "user.email", "release-fixture@example.invalid")
            _git(source, "add", "--all")
            _git(source, "-c", "commit.gpgsign=false", "commit", "--quiet", "-m", "operator docs")
            commit = _git(source, "rev-parse", "HEAD").stdout.strip()
            documents = _capture_operator_documents(
                ExactRepository("core", "branespace", source, commit)
            )
            lock = {"operator_documents": documents}
            repositories = {"core": BundleRepository("core", source, commit)}
            _verify_operator_document_sources(bundle, lock=lock, repositories=repositories)
            for role in REFERENCED_SCHEMA_ROLES:
                retained = documents.pop(role)
                with self.subTest(role=role), self.assertRaises(ReleaseValidationError):
                    _verify_operator_document_sources(bundle, lock=lock, repositories=repositories)
                documents[role] = retained

    def test_loaded_schema_retains_gate_inventory_and_cannot_silently_omit_imports(self):
        self.assertEqual(len(acceptance_gate_names()), 48)
        schema = load_release_schema(ACCEPTANCE_AUDIT_SCHEMA_PATH)
        self.assertEqual(set(schema["$defs"]["gates"]["properties"]), set(acceptance_gate_names()))
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / SCHEMA_PATH.name
            path.write_bytes(SCHEMA_PATH.read_bytes())
            with self.assertRaises((CompatibilityLockError, OSError)):
                load_release_schema(path)

    def test_project_path_uses_locked_location_and_does_not_search_parents(self):
        pin = SourcePin.parse(
            "memory",
            {
                "repository_id": "branespace_plugins",
                "commit": "a" * 40,
                "source_subpath": "memory",
            },
        )
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            project = root / "memory"
            project.mkdir()
            self.assertEqual(pin.repository_root(project), root)
            with self.assertRaises(ReleaseValidationError):
                pin.repository_root(root)
            alias = root / "alias"
            alias.symlink_to(project, target_is_directory=True)
            with self.assertRaises(ReleaseValidationError):
                pin.repository_root(alias)


if __name__ == "__main__":
    unittest.main()
