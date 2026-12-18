from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.support.release import compatibility_lock_fixtures as fixtures
from tests.unit.release.plugin_source.test_plugin_source_release import _git
from tools.compatibility import compatibility_lock as validation
from tools.compatibility.compatibility_lock import (
    ACCEPTANCE_AUDIT_SCHEMA_PATH,
    SCHEMA_PATH,
    acceptance_gate_names,
)
from tools.compatibility.compatibility_primitives import CompatibilityLockError
from tools.compatibility.operator_documents import (
    BUNDLE_DOCUMENTS,
    HOTFIX5_DOCUMENTS,
    REFERENCED_SCHEMA_ROLES,
    bundle_documents_for,
    require_schema_dependencies,
)
from tools.compatibility.provider_snapshot_provenance import PROVENANCE_RELATIVE_ROOT
from tools.compatibility.schema_documents import HOTFIX5_SCHEMA, load_release_schema
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.source_coordinates import PROJECT_BY_ROLE, SourcePin
from tools.release_lock_creation.git_capture import ExactRepository
from tools.release_lock_creation.orchestration import _capture_operator_documents
from tools.release_support.bundle import BundleRepository, _verify_operator_document_sources
from tools.release_support.identity import BuildProfile
from tools.repository.repository_paths import REPOSITORY_ROOT


class ReleaseSchemaDocumentTests(unittest.TestCase):
    def test_only_closed_local_document_references_are_loaded(self):
        for reference in (
            "https://example.invalid/schema",
            "../source-pins-v1.schema.json",
            "/tmp/source-pins-v1.schema.json",
            "other.schema.json",
            "#/$defs/../x",
            "compatibility-lock-v1.schema.json#/properties/qualified_host",
            "compatibility-lock-v1.schema.json#/properties/release",
        ):
            with self.subTest(reference=reference), tempfile.TemporaryDirectory() as raw:
                for name in ("root.json", HOTFIX5_SCHEMA):
                    path = Path(raw) / name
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
            for relative, (_role, destination) in HOTFIX5_DOCUMENTS.items():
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
            core = ExactRepository("core", "branespace", source, commit)
            # Select the plugin revision independently of the official archive inventory under test.
            provenance = REPOSITORY_ROOT / PROVENANCE_RELATIVE_ROOT / "provider.ollama.json"
            origin = json.loads(provenance.read_bytes())["origin"]
            pins = {
                role: SourcePin(origin["repository_id"], origin["commit"], project).as_dict()
                for role, project in PROJECT_BY_ROLE.items()
                if role != "core"
            }
            pins["core"] = core.source_pin.as_dict()
            documents = _capture_operator_documents(core, pins)
            with self.assertRaisesRegex(CompatibilityLockError, "locked plugin source"):
                _capture_operator_documents(
                    core, {**pins, "memory": {**pins["memory"], "commit": commit}}
                )
            lock = {"source_pins": pins, "operator_documents": documents}
            repositories = {"core": BundleRepository("core", source, commit)}
            _verify_operator_document_sources(bundle, lock=lock, repositories=repositories)
            hotfix = _capture_operator_documents(core, pins, build_profile=BuildProfile.HOTFIX_5)
            self.assertIn("hotfix_lock_schema", hotfix)
            _verify_operator_document_sources(
                bundle, lock={**lock, "operator_documents": hotfix}, repositories=repositories
            )
            for role in REFERENCED_SCHEMA_ROLES:
                retained = documents.pop(role)
                with (
                    self.subTest(role=role),
                    self.assertRaisesRegex(
                        ReleaseValidationError, "schema dependency is not pinned"
                    ),
                ):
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

    def test_complete_evidence_rechecks_inputs_after_the_last_gate(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            lock = fixtures._materialize_bundle(root)
            audit = json.loads((root / fixtures.ACCEPTANCE_AUDIT_BUNDLE_PATH).read_bytes())
            procedures = json.loads(fixtures.ACCEPTANCE_PROCEDURES_PATH.read_bytes())
            records = {p.stem: p.read_bytes() for p in (root / "evidence").iterdir()}
            schema = root / ACCEPTANCE_AUDIT_SCHEMA_PATH.name
            for source in ACCEPTANCE_AUDIT_SCHEMA_PATH.parent.glob("*.schema.json"):
                shutil.copyfile(source, root / source.name)
            sibling = root / "source-pins-v1.schema.json"
            original = validation._validate_evidence_details
            last = acceptance_gate_names()[-1]
            for changed in ("lock", "schema"):

                def check(*args, changed=changed, **kwargs):
                    original(*args, **kwargs)
                    if kwargs["gate_id"] == last:
                        if changed == "lock":
                            kwargs["lock"]["schema_version"] += 1
                        else:
                            sibling.write_bytes(sibling.read_bytes() + b" ")

                with (
                    self.subTest(changed=changed),
                    patch.object(validation, "ACCEPTANCE_AUDIT_SCHEMA_PATH", schema),
                    patch.object(validation, "_validate_evidence_details", check),
                    self.assertRaisesRegex(CompatibilityLockError, f"{changed} changed"),
                ):
                    validation.validate_final_evidence(
                        records, lock=lock.copy(), audit=audit, procedures=procedures
                    )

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
