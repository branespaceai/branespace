from __future__ import annotations

import copy
import json
import os
import posixpath
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.support.architecture.release_procedure_assertions import (
    assert_acceptance_procedure_registry,
    assert_dependency_wheelhouse_mutations_fail,
    assert_qualified_python_flag_mutations_fail,
)
from tests.support.release.compatibility_lock_fixtures import (
    ACCEPTANCE_AUDIT_BUNDLE_PATH,
    ACCEPTANCE_AUDIT_SCHEMA_PATH,
    ACCEPTANCE_GATE_NAMES,
    ACCEPTANCE_PROCEDURES_PATH,
    RELEASE_TAG_RECEIPT_SCHEMA_PATH,
    _acceptance_audit,
    _acceptance_evidence,
    _all_schema_keys,
    _commit,
    _digest,
    _four_role_details,
    _lock_fixture,
    _materialize_bundle,
    _write_checksums,
)
from tools.compatibility import compatibility_bundle_inventory as inventory_tool
from tools.compatibility import compatibility_lock as compatibility_tool
from tools.compatibility.compatibility_lock import (
    LOCK_FILENAME,
    SCHEMA_ID,
    SCHEMA_PATH,
    CompatibilityLockError,
    canonical_json_bytes,
    load_acceptance_audit,
    load_acceptance_procedures,
    load_compatibility_lock,
    validate_acceptance_evidence,
    verify_bundle,
)
from tools.compatibility.operator_documents import BUNDLE_DOCUMENTS, validate_official_inventory
from tools.release_foundation.source_coordinates import PROJECT_BY_ROLE
from tools.release_support.bundle import CLOSEOUT_DOCUMENT


class CompatibilityLockTests(unittest.TestCase):
    def test_stable_inventory_rejects_a_different_source_pin_a_duplicate_and_the_held_plugin(
        self,
    ) -> None:
        contents = (
            compatibility_tool.REPOSITORY_ROOT
            / "docs/release/locks/0.1.0/official-plugin-archives.json"
        ).read_bytes()
        original = json.loads(contents)
        pins = {
            role: {
                "repository_id": "branespace_plugins",
                "source_subpath": project,
                "commit": original["pluginCommit"],
            }
            for role, project in PROJECT_BY_ROLE.items()
            if role != "core"
        }
        validate_official_inventory(contents, pins)
        with self.assertRaisesRegex(CompatibilityLockError, "locked plugin source"):
            validate_official_inventory(
                contents, {**pins, "memory": {**pins["memory"], "commit": "f" * 40}}
            )
        for replacement in (original["packages"][1]["id"], original["held"][0]):
            mutated = copy.deepcopy(original)
            mutated["packages"][0]["id"] = replacement
            with self.subTest(id=replacement), self.assertRaises(CompatibilityLockError):
                validate_official_inventory(canonical_json_bytes(mutated), pins)

    def test_bundle_document_paths_preserve_the_v1_operator_roles(self) -> None:
        schema = json.loads(
            (SCHEMA_PATH.parent / "0.1.0" / SCHEMA_PATH.name).read_text(encoding="utf-8")
        )
        required_roles = set(schema["properties"]["operator_documents"]["required"])
        paths_by_role = {
            role: (source, destination) for source, (role, destination) in BUNDLE_DOCUMENTS.items()
        }

        self.assertEqual(
            set(paths_by_role),
            required_roles | {"source_pins_schema", "four_role_evidence_schema"},
        )
        self.assertEqual(
            paths_by_role["changelog"],
            (
                "docs/release/runbooks/0.1.0-release-notes.md",
                "docs/release/0.1.0-release-notes.md",
            ),
        )
        self.assertEqual(
            paths_by_role["security_policy"],
            (".github/SECURITY.md", ".github/SECURITY.md"),
        )
        self.assertEqual(
            paths_by_role["support_policy"],
            (
                "docs/release/runbooks/0.1.0-support-envelope.md",
                "docs/release/0.1.0-support-envelope.md",
            ),
        )
        self.assertEqual(
            paths_by_role["subgoal4_release_plan"],
            (
                "docs/release/qualification/0.1.0-production-release-convergence.md",
                "docs/release/0.1.0-production-release-convergence.md",
            ),
        )

        self.assertEqual(
            CLOSEOUT_DOCUMENT,
            (
                "docs/release/qualification/0.1.0-acceptance-audit.json",
                "docs/release/0.1.0-acceptance-audit.json",
            ),
        )
        repository = compatibility_tool.REPOSITORY_ROOT
        bundle_members = {destination for _role, destination in BUNDLE_DOCUMENTS.values()}
        frozen_web_shell_contracts = frozenset(
            {
                "docs/release/0.1.0-web-shell-integration-v2.md",
                "docs/release/0.1.0rc1-web-shell-integration-v1.md",
                "docs/release/0.1.0rc1-web-shell-integration-v2.md",
            }
        )
        frozen_rc1_web_shell_contracts = (
            "docs/release/0.1.0rc1-web-shell-integration-v1.md",
            "docs/release/0.1.0rc1-web-shell-integration-v2.md",
        )
        pre_cutover_adr_baseline = "d880a9dddc3efe3ed6d01c2a036ba4aafcf2361f"

        def assert_pinned_pre_cutover_adr_blob(source_target: str) -> None:
            git_object = subprocess.run(
                (
                    "git",
                    "cat-file",
                    "-t",
                    f"{pre_cutover_adr_baseline}:{source_target}",
                ),
                cwd=repository,
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(git_object.returncode, 0, source_target)
            self.assertEqual(git_object.stdout.strip(), "blob", source_target)

        for source, (_role, destination) in BUNDLE_DOCUMENTS.items():
            with self.subTest(source=source):
                self.assertTrue((repository / source).is_file())
            if not source.endswith(".md"):
                continue
            markdown = (repository / source).read_text(encoding="utf-8")
            for label, target in re.findall(r"\[([^\]]+)\]\(([^)]+)\)", markdown):
                if re.match(r"^[a-zA-Z][\w+.-]*:", target) or target.startswith("#"):
                    continue
                relative = target.split("#", 1)[0]
                with self.subTest(source=source, label=label, target=target):
                    if label != "Bundle":
                        source_target = posixpath.normpath(
                            posixpath.join(posixpath.dirname(source), relative)
                        )
                        if (
                            source in frozen_web_shell_contracts
                            and (label == "Source" or label.endswith("Source only"))
                            and source_target.startswith("docs/adr/")
                        ):
                            assert_pinned_pre_cutover_adr_blob(source_target)
                        else:
                            self.assertTrue((repository / source_target).is_file())
                    if label != "Source" and not label.endswith("Source only"):
                        bundle_target = posixpath.normpath(
                            posixpath.join(posixpath.dirname(destination), relative)
                        )
                        self.assertIn(bundle_target, bundle_members)

        for source in frozen_rc1_web_shell_contracts:
            with self.subTest(source=source):
                self.assertTrue((repository / source).is_file())
            markdown = (repository / source).read_text(encoding="utf-8")
            for label, target in re.findall(r"\[([^\]]+)\]\(([^)]+)\)", markdown):
                if re.match(r"^[a-zA-Z][\w+.-]*:", target) or target.startswith("#"):
                    continue
                relative = target.split("#", 1)[0]
                source_target = posixpath.normpath(
                    posixpath.join(posixpath.dirname(source), relative)
                )
                with self.subTest(source=source, label=label, target=target):
                    if source_target.startswith("docs/adr/"):
                        assert_pinned_pre_cutover_adr_blob(source_target)
                    else:
                        self.assertTrue((repository / source_target).is_file())

    def test_schema_is_closed_parseable_and_contains_no_fabricated_defaults(self) -> None:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

        self.assertEqual(schema["properties"]["schema_id"]["const"], SCHEMA_ID)
        self.assertFalse(schema["additionalProperties"])
        operator_documents = schema["properties"]["operator_documents"]
        self.assertNotIn("acceptance_audit", operator_documents["required"])
        self.assertIn("changelog", operator_documents["required"])
        self.assertIn("security_policy", operator_documents["required"])
        self.assertIn("support_policy", operator_documents["required"])
        self.assertIn("acceptance_audit_schema", operator_documents["required"])
        self.assertIn("release_tag_receipt_schema", operator_documents["required"])
        self.assertIn("acceptance_procedure_registry", operator_documents["required"])
        self.assertEqual(
            schema["$defs"]["memory_candidate_probe"]["properties"]["memory_scope_id"]["const"],
            "memory.scope.default",
        )
        ollama = schema["$defs"]["ollama"]
        self.assertIn("client_executable_path", ollama["required"])
        self.assertIn("client_executable_sha256", ollama["required"])
        self.assertEqual(
            ollama["properties"]["client_executable_path"]["const"],
            "/Applications/Ollama.app/Contents/Resources/ollama",
        )

        audit_schema = json.loads(ACCEPTANCE_AUDIT_SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertFalse(audit_schema["additionalProperties"])
        self.assertIn("compatibility_lock_sha256", audit_schema["properties"])
        self.assertNotIn("closeout", audit_schema["properties"])
        details_reference = audit_schema["$defs"]["four_role_evidence_details"]["$ref"]
        four_role_details = json.loads(
            (ACCEPTANCE_AUDIT_SCHEMA_PATH.parent / details_reference).read_text()
        )
        self.assertIn("ollama_client_executable_path", four_role_details["required"])
        self.assertIn("ollama_client_executable_sha256", four_role_details["required"])
        self.assertEqual(
            four_role_details["properties"]["ollama_client_executable_path"]["const"],
            "/Applications/Ollama.app/Contents/Resources/ollama",
        )
        gates = audit_schema["$defs"]["gates"]
        self.assertEqual(len(ACCEPTANCE_GATE_NAMES), 48)
        self.assertEqual(
            set(gates["required"]),
            set(ACCEPTANCE_GATE_NAMES),
        )
        self.assertEqual(set(gates["properties"]), set(ACCEPTANCE_GATE_NAMES))
        self.assertFalse(
            any("openai" in field.lower() for field in four_role_details["properties"])
        )
        self.assertNotIn("default", _all_schema_keys(schema))
        self.assertNotIn("examples", _all_schema_keys(schema))
        self.assertNotIn("default", _all_schema_keys(audit_schema))
        self.assertNotIn("examples", _all_schema_keys(audit_schema))

        receipt_schema = json.loads(RELEASE_TAG_RECEIPT_SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertFalse(receipt_schema["additionalProperties"])
        self.assertEqual(
            receipt_schema["properties"]["schema_id"]["const"],
            "branespace.release_tag_receipt.v1",
        )
        self.assertIn("compatibility_lock_sha256", receipt_schema["required"])
        self.assertIn("acceptance_audit_sha256", receipt_schema["required"])
        self.assertIn("bundle_checksums_sha256", receipt_schema["required"])
        self.assertNotIn("default", _all_schema_keys(receipt_schema))
        self.assertNotIn("examples", _all_schema_keys(receipt_schema))

    def test_acceptance_procedure_registry_is_closed_and_executable(self) -> None:
        assert_acceptance_procedure_registry(self)

    def test_openai_release_coordinate_remains_outside_four_role_topology(self) -> None:
        lock = _lock_fixture()
        openai_plugin_id = lock["plugins"]["openai"]["plugin_id"]
        details = _four_role_details(lock, surface="cli")

        self.assertFalse(any("openai" in field.lower() for field in details))
        self.assertNotIn(
            openai_plugin_id,
            {sidecar["provider_plugin_id"] for sidecar in lock["provider_sidecars"].values()},
        )

    def test_qualified_procedures_reject_ambient_or_partial_python_flags(self) -> None:
        assert_qualified_python_flag_mutations_fail(self)

    def test_dependency_wheelhouse_procedure_inventory_fails_closed(self) -> None:
        assert_dependency_wheelhouse_mutations_fail(self)

    def test_canonical_lock_validates(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / LOCK_FILENAME
            path.write_bytes(canonical_json_bytes(_lock_fixture()))

            loaded = load_compatibility_lock(path)

        self.assertEqual(loaded["schema_id"], SCHEMA_ID)

    def test_direct_cli_runs_isolated_help_and_validation_without_pythonpath(self) -> None:
        script = Path(compatibility_tool.__file__).resolve()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            lock = root / LOCK_FILENAME
            lock.write_bytes(canonical_json_bytes(_lock_fixture()))
            cases = (
                (("--help",), "Validate one canonical SG4 compatibility lock"),
                (("validate", str(lock)), "compatibility lock valid:"),
            )
            for arguments, expected in cases:
                completed = subprocess.run(
                    (sys.executable, "-I", "-S", "-B", str(script), *arguments),
                    cwd=root,
                    env={"PYTHONPATH": str(root / "untrusted")},
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                with self.subTest(arguments=arguments):
                    self.assertEqual(completed.returncode, 0, completed.stderr)
                    self.assertIn(expected, completed.stdout)

    def test_noncanonical_unknown_and_duplicate_fields_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            lock = _lock_fixture()
            path = root / LOCK_FILENAME

            path.write_text(json.dumps(lock, indent=2), encoding="utf-8")
            with self.assertRaisesRegex(CompatibilityLockError, "not canonical"):
                load_compatibility_lock(path)

            unknown = copy.deepcopy(lock)
            unknown["private_extension"] = "forbidden"
            path.write_bytes(canonical_json_bytes(unknown))
            with self.assertRaisesRegex(CompatibilityLockError, "unknown release fields"):
                load_compatibility_lock(path)

            canonical = canonical_json_bytes(lock)
            duplicate = canonical.replace(
                b'"schema_id":"branespace.release_compatibility_lock.v1"',
                (b'"schema_id":"duplicate","schema_id":"branespace.release_compatibility_lock.v1"'),
                1,
            )
            path.write_bytes(duplicate)
            with self.assertRaisesRegex(CompatibilityLockError, "strict JSON"):
                load_compatibility_lock(path)

    def test_memory_probe_rejects_an_alternate_provider_without_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / LOCK_FILENAME
            lock = _lock_fixture()
            lock["memory_candidate_probe"]["memory_scope_id"] = "scope.default"
            lock["memory_candidate_probe"]["memory_recall_provider_id"] = "memory.fallback.recall"
            path.write_bytes(canonical_json_bytes(lock))

            with self.assertRaisesRegex(CompatibilityLockError, "release contract"):
                load_compatibility_lock(path)

    def test_acceptance_audit_and_required_gate_evidence_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            lock = _lock_fixture()
            audit = _acceptance_audit(lock)
            audit_path = root / "audit.json"
            audit_path.write_bytes(canonical_json_bytes(audit))

            loaded = load_acceptance_audit(audit_path, lock=lock)
            self.assertEqual(loaded, audit)

            evidence_path = root / "evidence.json"
            gate_id = ACCEPTANCE_GATE_NAMES[0]
            evidence = _acceptance_evidence(lock, gate_id)
            evidence_path.write_bytes(canonical_json_bytes(evidence))
            procedures = load_acceptance_procedures(ACCEPTANCE_PROCEDURES_PATH)
            loaded_evidence = validate_acceptance_evidence(
                evidence_path,
                lock=lock,
                audit=audit,
                procedures=procedures,
                gate_id=gate_id,
            )
            self.assertEqual(loaded_evidence, evidence)

            reversed_time = copy.deepcopy(evidence)
            reversed_time["started_at_utc"] = "2026-08-08T12:00:01Z"
            reversed_bytes = canonical_json_bytes(reversed_time)
            evidence_path.write_bytes(reversed_bytes)
            reversed_audit = copy.deepcopy(audit)
            reversed_audit["gates"][gate_id]["evidence"]["sha256"] = _digest(reversed_bytes)
            with self.assertRaisesRegex(CompatibilityLockError, "does not match"):
                validate_acceptance_evidence(
                    evidence_path,
                    lock=lock,
                    audit=reversed_audit,
                    procedures=procedures,
                    gate_id=gate_id,
                )

            skipped = copy.deepcopy(evidence)
            skipped["required_checks_skipped"] = 1
            evidence_path.write_bytes(canonical_json_bytes(skipped))
            with self.assertRaisesRegex(CompatibilityLockError, "release contract"):
                validate_acceptance_evidence(
                    evidence_path,
                    lock=lock,
                    audit=audit,
                    procedures=procedures,
                    gate_id=gate_id,
                )

            mismatched = copy.deepcopy(audit)
            mismatched["source_pins"]["memory"]["commit"] = _commit("other-memory")
            audit_path.write_bytes(canonical_json_bytes(mismatched))
            with self.assertRaisesRegex(CompatibilityLockError, "does not match"):
                load_acceptance_audit(audit_path, lock=lock)

    def test_exact_bundle_checksum_catalog_and_manifest_inventory_verifies(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            lock = _materialize_bundle(root)

            loaded = verify_bundle(root)

        self.assertEqual(loaded, lock)

    def test_four_role_executable_and_combined_catalog_correlations_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            lock = _lock_fixture()
            audit = _acceptance_audit(lock)
            procedures = load_acceptance_procedures(ACCEPTANCE_PROCEDURES_PATH)
            gate_id = "four_role_cli_live"
            evidence = _acceptance_evidence(lock, gate_id)
            evidence["four_role_details"]["ollama_client_executable_sha256"] = _digest(
                b"unrelated executable"
            )
            raw = canonical_json_bytes(evidence)
            path = root / "evidence.json"
            path.write_bytes(raw)
            audit["gates"][gate_id]["evidence"]["sha256"] = _digest(raw)

            with self.assertRaisesRegex(CompatibilityLockError, "differ from the release lock"):
                validate_acceptance_evidence(
                    path,
                    lock=lock,
                    audit=audit,
                    procedures=procedures,
                    gate_id=gate_id,
                )

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            _materialize_bundle(root)
            audit_path = root / ACCEPTANCE_AUDIT_BUNDLE_PATH
            audit = json.loads(audit_path.read_text(encoding="utf-8"))
            http_path = root / "evidence/four_role_http_live.json"
            http = json.loads(http_path.read_text(encoding="utf-8"))
            http["four_role_details"]["combined_catalog_sha256"] = _digest(
                b"unrelated runtime catalog"
            )
            http_raw = canonical_json_bytes(http)
            http_path.write_bytes(http_raw)
            http_digest = _digest(http_raw)
            audit["gates"]["four_role_http_live"]["evidence"]["sha256"] = http_digest

            procedures = load_acceptance_procedures(ACCEPTANCE_PROCEDURES_PATH)
            for gate_id, procedure in procedures["procedures"].items():
                if procedure["evidence_source"] != "four_role_derived":
                    continue
                evidence_path = root / f"evidence/{gate_id}.json"
                evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
                evidence["generic_details"]["source_http_evidence_sha256"] = http_digest
                evidence_raw = canonical_json_bytes(evidence)
                evidence_path.write_bytes(evidence_raw)
                audit["gates"][gate_id]["evidence"]["sha256"] = _digest(evidence_raw)
            audit_path.write_bytes(canonical_json_bytes(audit))
            _write_checksums(root)

            with self.assertRaisesRegex(CompatibilityLockError, "combined catalog"):
                verify_bundle(root)

    def test_web_shell_evidence_coordinates_fail_closed(self) -> None:
        lock = _lock_fixture()
        procedures = load_acceptance_procedures(ACCEPTANCE_PROCEDURES_PATH)
        gate_id = "web_shell_presenter_contract"
        mutations = []
        wrong_lock = _acceptance_evidence(lock, gate_id)
        wrong_lock["web_shell_details"]["core_compatibility_lock_sha256"] = _digest(
            b"different lock"
        )
        mutations.append(wrong_lock)
        wrong_pin = _acceptance_evidence(lock, gate_id)
        wrong_pin["web_shell_details"]["source_pins"]["memory"]["commit"] = _commit(
            "different memory"
        )
        mutations.append(wrong_pin)

        with tempfile.TemporaryDirectory() as temporary:
            evidence_path = Path(temporary) / "evidence.json"
            for evidence in mutations:
                raw = canonical_json_bytes(evidence)
                evidence_path.write_bytes(raw)
                audit = _acceptance_audit(lock)
                audit["gates"][gate_id]["evidence"]["sha256"] = _digest(raw)
                with (
                    self.subTest(evidence=evidence),
                    self.assertRaisesRegex(CompatibilityLockError, "Web Shell evidence differs"),
                ):
                    validate_acceptance_evidence(
                        evidence_path,
                        lock=lock,
                        audit=audit,
                        procedures=procedures,
                        gate_id=gate_id,
                    )

    def test_bundle_extra_file_and_catalog_byte_drift_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            _materialize_bundle(root)
            unexpected = root / "unexpected.txt"
            unexpected.write_text("unexpected", encoding="utf-8")
            os.chmod(unexpected, 0o600)

            with self.assertRaisesRegex(CompatibilityLockError, "exact bundle"):
                verify_bundle(root)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            _materialize_bundle(root)
            (root / "unexpected.txt").write_text("unexpected", encoding="utf-8")
            _write_checksums(root)

            with self.assertRaisesRegex(CompatibilityLockError, "declared by the lock"):
                verify_bundle(root)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            _materialize_bundle(root)
            (root / "docs/release/0.1.0rc1-support-envelope.md").write_text(
                "rewritten support envelope\n",
                encoding="utf-8",
            )
            _write_checksums(root)

            with self.assertRaisesRegex(CompatibilityLockError, "operator_documents"):
                verify_bundle(root)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            _materialize_bundle(root)
            manifest = root / "catalogs/memory/memory/plugin.json"
            manifest.write_bytes(manifest.read_bytes() + b" ")
            _write_checksums(root)

            with self.assertRaisesRegex(CompatibilityLockError, "catalog digest"):
                verify_bundle(root)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            _materialize_bundle(root)
            (root / "empty-extra-directory").mkdir(mode=0o700)

            with self.assertRaisesRegex(CompatibilityLockError, "unaccounted directory"):
                verify_bundle(root)

    def test_acceptance_evidence_drift_fails_with_regenerated_checksums(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            _materialize_bundle(root)
            evidence = root / f"evidence/{ACCEPTANCE_GATE_NAMES[0]}.json"
            value = json.loads(evidence.read_text(encoding="utf-8"))
            value["summary"] = "attacker-rewritten evidence"
            evidence.write_bytes(canonical_json_bytes(value))
            _write_checksums(root)

            with self.assertRaisesRegex(CompatibilityLockError, "coordinates"):
                verify_bundle(root)

    def test_second_checksum_snapshot_detects_in_place_byte_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            _materialize_bundle(root)
            original = compatibility_tool._verified_checksum_snapshot
            calls = 0

            def mutate_before_second_snapshot(
                path: Path,
            ) -> tuple[tuple[str, ...], dict[str, str]]:
                nonlocal calls
                calls += 1
                if calls == 2:
                    (root / "docs/release/0.1.0rc1-support-envelope.md").write_bytes(
                        b"raced support envelope\n"
                    )
                return original(path)

            with (
                patch.object(
                    compatibility_tool,
                    "_verified_checksum_snapshot",
                    side_effect=mutate_before_second_snapshot,
                ),
                self.assertRaisesRegex(CompatibilityLockError, "SHA256SUMS"),
            ):
                verify_bundle(root)

    def test_descriptor_scan_detects_late_root_and_nested_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            _materialize_bundle(root)
            root_inode = root.stat().st_ino
            original = inventory_tool._directory_names
            root_lists = 0

            def insert_after_final_root_list(descriptor: int) -> tuple[str, ...]:
                nonlocal root_lists
                names = original(descriptor)
                if os.fstat(descriptor).st_ino == root_inode:
                    root_lists += 1
                    if root_lists == 4:
                        late = root / "late-root-file"
                        late.write_bytes(b"late\n")
                        os.chmod(late, 0o600)
                return names

            with (
                patch.object(
                    inventory_tool,
                    "_directory_names",
                    side_effect=insert_after_final_root_list,
                ),
                self.assertRaisesRegex(CompatibilityLockError, "changed"),
            ):
                verify_bundle(root)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            _materialize_bundle(root)
            nested = root / "catalogs/memory"
            nested_inode = nested.stat().st_ino
            original = inventory_tool._directory_names
            nested_lists = 0

            def insert_after_nested_relist(descriptor: int) -> tuple[str, ...]:
                nonlocal nested_lists
                names = original(descriptor)
                if os.fstat(descriptor).st_ino == nested_inode:
                    nested_lists += 1
                    if nested_lists == 2:
                        late = nested / "late-nested-file"
                        late.write_bytes(b"late\n")
                        os.chmod(late, 0o600)
                return names

            with (
                patch.object(
                    inventory_tool,
                    "_directory_names",
                    side_effect=insert_after_nested_relist,
                ),
                self.assertRaisesRegex(CompatibilityLockError, "changed"),
            ):
                verify_bundle(root)


if __name__ == "__main__":
    unittest.main()
