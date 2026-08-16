from __future__ import annotations

import copy
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.support.architecture.release_procedure_assertions import (
    assert_acceptance_procedure_registry,
    assert_dependency_wheelhouse_mutations_fail,
    assert_qualified_python_flag_mutations_fail,
)
from tools import compatibility_bundle_inventory as inventory_tool
from tools import compatibility_lock as compatibility_tool
from tools.compatibility_lock import (
    ACCEPTANCE_PROCEDURES_BUNDLE_PATH,
    CHECKSUM_FILENAME,
    LOCK_FILENAME,
    SCHEMA_ID,
    SCHEMA_PATH,
    CompatibilityLockError,
    canonical_json_bytes,
    catalog_tree_sha256,
    load_acceptance_audit,
    load_acceptance_procedures,
    load_compatibility_lock,
    validate_acceptance_evidence,
    verify_bundle,
)
from tools.release_support.bundle import BUNDLE_DOCUMENTS

ACCEPTANCE_AUDIT_SCHEMA_PATH = SCHEMA_PATH.with_name("acceptance-audit-v1.schema.json")
RELEASE_TAG_RECEIPT_SCHEMA_PATH = SCHEMA_PATH.with_name("release-tag-receipt-v1.schema.json")
ACCEPTANCE_AUDIT_BUNDLE_PATH = "docs/release/0.1.0rc1-acceptance-audit.json"
ACCEPTANCE_PROCEDURES_PATH = compatibility_tool.REPOSITORY_ROOT / ACCEPTANCE_PROCEDURES_BUNDLE_PATH
ACCEPTANCE_GATE_NAMES = (
    "architecture_contracts",
    "adr_corpus",
    "contract_package_digests",
    "plugin_boundaries",
    "test_tier_inventory",
    "core_non_live_test_suite",
    "ruff_lint",
    "ruff_format",
    "agentic_engine_test_suite",
    "memory_test_suite",
    "macos_computer_test_suite",
    "external_clean_pins",
    "core_release_validation",
    "core_artifact_build",
    "artifact_install_smoke",
    "installed_loopback_server_smoke",
    "web_shell_presenter_contract",
    "cli_control_matrix",
    "http_control_matrix",
    "approval_authorization_matrix",
    "idempotency_cancellation_matrix",
    "restart_no_resumption_matrix",
    "core_migration_matrix",
    "plugin_migration_matrix",
    "backup_restore_rollback_matrix",
    "local_home_permissions",
    "object_publication_durability",
    "shutdown_settlement",
    "server_sigterm",
    "cli_sigint",
    "sqlite_full_pre_effect",
    "sqlite_full_post_effect",
    "sqlite_crash_recovery",
    "computer_t1_process_crash",
    "computer_two_run_contention",
    "ollama_inference_live",
    "ollama_embedding_source_live",
    "ollama_embedding_target_live",
    "memory_revectorization_live",
    "four_role_cli_live",
    "four_role_http_live",
    "sqlite_integrity_foreign_keys",
    "object_hash_verification",
    "sensitive_content_scan",
    "metadata_only_fresh_process",
    "pre_closeout_clean_source_worktrees",
)


class CompatibilityLockTests(unittest.TestCase):
    def test_bundle_document_paths_preserve_the_v1_operator_roles(self) -> None:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        required_roles = set(schema["properties"]["operator_documents"]["required"])
        paths_by_role = {
            role: (source, destination) for source, (role, destination) in BUNDLE_DOCUMENTS.items()
        }

        self.assertEqual(set(paths_by_role), required_roles)
        self.assertEqual(
            paths_by_role["changelog"],
            (
                "docs/release/0.1.0rc1-release-notes.md",
                "docs/release/0.1.0rc1-release-notes.md",
            ),
        )
        self.assertEqual(
            paths_by_role["security_policy"],
            (".github/SECURITY.md", ".github/SECURITY.md"),
        )
        self.assertEqual(
            paths_by_role["support_policy"],
            (
                "docs/release/0.1.0rc1-support-envelope.md",
                "docs/release/0.1.0rc1-support-envelope.md",
            ),
        )
        self.assertEqual(
            paths_by_role["subgoal4_release_plan"],
            (
                "docs/release/0.1.0rc1-production-release-convergence.md",
                "docs/release/0.1.0rc1-production-release-convergence.md",
            ),
        )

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
        four_role_details = audit_schema["$defs"]["four_role_evidence_details"]
        self.assertIn("ollama_client_executable_path", four_role_details["required"])
        self.assertIn("ollama_client_executable_sha256", four_role_details["required"])
        self.assertEqual(
            four_role_details["properties"]["ollama_client_executable_path"]["const"],
            "/Applications/Ollama.app/Contents/Resources/ollama",
        )
        gates = audit_schema["$defs"]["gates"]
        self.assertEqual(
            set(gates["required"]),
            set(ACCEPTANCE_GATE_NAMES),
        )
        self.assertEqual(set(gates["properties"]), set(ACCEPTANCE_GATE_NAMES))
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
            manifest = root / "catalogs/memory/plugin.json"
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


def _materialize_bundle(root: Path) -> dict[str, object]:
    manifests = {
        "core": ("catalogs/core/provider.ollama/plugin.json", "ai.branespace.provider.ollama"),
        "public_text_link_filter": (
            "catalogs/core/provider.public_text_link_filter/plugin.json",
            "ai.branespace.provider.public_text_link_filter",
        ),
        "agentic_engine": (
            "catalogs/agentic_engine/plugin.json",
            "ai.branespace.core.agentic_engine",
        ),
        "memory": ("catalogs/memory/plugin.json", "ai.branespace.memory.local_vector"),
        "macos_computer_resource": (
            "catalogs/macos_computer_resource/plugin.json",
            "ai.branespace.provider.computer.local_macos",
        ),
    }
    for relative, plugin_id in manifests.values():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(canonical_json_bytes({"id": plugin_id, "version": "test"}))

    material = {
        "locks/pylock.server-macos-arm64-py314.toml": b"server-lock\n",
        "locks/pylock.dev-macos-arm64-py314.toml": b"dev-lock\n",
        "artifacts/branespace-0.1.0rc1-py3-none-any.whl": b"test-wheel\n",
        "artifacts/branespace-0.1.0rc1.tar.gz": b"test-sdist\n",
        **_operator_document_material(),
    }
    for relative, contents in material.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
    _privatize_tree(root)
    lock = _lock_fixture()
    catalog_roots = {
        "core": root / "catalogs/core",
        "agentic_engine": root / "catalogs/agentic_engine",
        "memory": root / "catalogs/memory",
        "macos_computer_resource": root / "catalogs/macos_computer_resource",
    }
    for role, catalog_root in catalog_roots.items():
        lock["catalogs"][role]["tree_sha256"] = catalog_tree_sha256(catalog_root)
    plugin_catalog = {
        "ollama": manifests["core"][0],
        "public_text_link_filter": manifests["public_text_link_filter"][0],
        "agentic_engine": manifests["agentic_engine"][0],
        "memory": manifests["memory"][0],
        "macos_computer_resource": manifests["macos_computer_resource"][0],
    }
    for role, relative in plugin_catalog.items():
        lock["plugins"][role]["source_manifest_sha256"] = _digest((root / relative).read_bytes())
    for section_name in ("dependency_locks", "artifacts", "operator_documents"):
        for record in lock[section_name].values():
            record["sha256"] = _digest((root / record["bundle_path"]).read_bytes())

    (root / LOCK_FILENAME).write_bytes(canonical_json_bytes(lock))
    for name in ACCEPTANCE_GATE_NAMES:
        evidence_path = root / f"evidence/{name}.json"
        evidence_path.parent.mkdir(parents=True, exist_ok=True)
        evidence_path.write_bytes(canonical_json_bytes(_acceptance_evidence(lock, name)))
    audit_path = root / ACCEPTANCE_AUDIT_BUNDLE_PATH
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    audit_path.write_bytes(canonical_json_bytes(_acceptance_audit(lock)))
    _write_checksums(root)
    return lock


def _write_checksums(root: Path) -> None:
    records: list[str] = []
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        relative = path.relative_to(root).as_posix()
        if relative == CHECKSUM_FILENAME:
            continue
        records.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {relative}\n")
    (root / CHECKSUM_FILENAME).write_text("".join(records), encoding="ascii")
    _privatize_tree(root)


def _privatize_tree(root: Path) -> None:
    os.chmod(root, 0o700)
    for path in root.rglob("*"):
        os.chmod(path, 0o700 if path.is_dir() else 0o600)


def _lock_fixture() -> dict[str, object]:
    plugin_ids = {
        "ollama": "ai.branespace.provider.ollama",
        "public_text_link_filter": "ai.branespace.provider.public_text_link_filter",
        "agentic_engine": "ai.branespace.core.agentic_engine",
        "memory": "ai.branespace.memory.local_vector",
        "macos_computer_resource": "ai.branespace.provider.computer.local_macos",
    }
    plugins = {
        role: {
            "plugin_id": plugin_id,
            "plugin_version": "1.0.0",
            "source_manifest_sha256": _digest(f"{role}-manifest".encode()),
            "activated_manifest_digest": _digest(f"{role}-activated".encode()),
            "runtime_artifact_revision": _digest(f"{role}-runtime".encode()),
        }
        for role, plugin_id in plugin_ids.items()
    }
    sidecar_specs = {
        "agent_run": (
            "agentic_engine",
            "agent.run",
            "ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host",
        ),
        "leaf_model_infer": (
            "ollama",
            "model.infer",
            "ai.branespace.provider.ollama.local",
        ),
        "model_embed": (
            "ollama",
            "model.embed",
            "ai.branespace.provider.ollama.embedding",
        ),
        "sequential_response_transform": (
            "public_text_link_filter",
            "agent.run.sequential.response.transform",
            "ai.branespace.provider.public_text_link_filter.default",
        ),
        "memory_recall": (
            "memory",
            "memory.recall",
            "ai.branespace.memory.local_vector.recall",
        ),
        "memory_observe": (
            "memory",
            "memory.observe",
            "ai.branespace.memory.local_vector.observe",
        ),
        "memory_revectorize": (
            "memory",
            "memory.revectorize",
            "ai.branespace.memory.local_vector.revectorize",
        ),
        "computer_execute": (
            "macos_computer_resource",
            "computer.execute",
            "ai.branespace.provider.computer.local_macos.current_user",
        ),
    }
    sidecars = {}
    for role, (plugin_role, capability, provider_id) in sidecar_specs.items():
        plugin = plugins[plugin_role]
        fixed_contract = compatibility_tool.EXPECTED_FIXED_SIDECAR_CONTRACTS.get(role)
        if fixed_contract is None:
            steward_plugin_id = f"steward.{capability}"
            contract_id = f"{capability}.v1"
            contract_digest = _digest(f"{capability}-contract".encode())
        else:
            steward_plugin_id, contract_id, contract_digest = fixed_contract
        sidecars[role] = {
            "provider_id": provider_id,
            "provider_plugin_id": plugin["plugin_id"],
            "capability_name": capability,
            "activated_manifest_digest": plugin["activated_manifest_digest"],
            "runtime_artifact_revision": plugin["runtime_artifact_revision"],
            "steward_plugin_id": steward_plugin_id,
            "contract_id": contract_id,
            "contract_digest": contract_digest,
        }
    lock = {
        "schema_id": SCHEMA_ID,
        "schema_version": 1,
        "release": {
            "product": "branespace",
            "version": "0.1.0rc1",
            "channel": "internal_private_engineering_rc",
            "execution_profile": "agent.run.sequential.trusted_host.v1",
            "support_envelope": "macos_arm64_single_node_loopback.v1",
        },
        "source_pins": {
            "core": {"repository_id": "branespace", "commit": _commit("core")},
            "agentic_engine": {
                "repository_id": "agentic_engine",
                "commit": _commit("agentic-engine"),
            },
            "memory": {"repository_id": "memory", "commit": _commit("memory")},
            "macos_computer_resource": {
                "repository_id": "agentic_computer_resource_local",
                "commit": _commit("computer"),
            },
        },
        "catalogs": {
            "digest_protocol": "branespace.release_catalog_tree.v1",
            "core": {"bundle_path": "catalogs/core", "tree_sha256": _digest(b"core")},
            "agentic_engine": {
                "bundle_path": "catalogs/agentic_engine",
                "tree_sha256": _digest(b"agentic-engine"),
            },
            "memory": {
                "bundle_path": "catalogs/memory",
                "tree_sha256": _digest(b"memory"),
            },
            "macos_computer_resource": {
                "bundle_path": "catalogs/macos_computer_resource",
                "tree_sha256": _digest(b"computer"),
            },
        },
        "plugins": plugins,
        "provider_sidecars": sidecars,
        "memory_candidate_probe": {
            "memory_plugin_id": plugin_ids["memory"],
            "memory_recall_provider_id": sidecars["memory_recall"]["provider_id"],
            "memory_observe_provider_id": sidecars["memory_observe"]["provider_id"],
            "memory_scope_id": "memory.scope.default",
        },
        "dependency_locks": {
            "server_macos_arm64_py314": {
                "bundle_path": "locks/pylock.server-macos-arm64-py314.toml",
                "sha256": _digest(b"server-lock\n"),
            },
            "dev_macos_arm64_py314": {
                "bundle_path": "locks/pylock.dev-macos-arm64-py314.toml",
                "sha256": _digest(b"dev-lock\n"),
            },
        },
        "qualified_host": {
            "operating_system": "macos",
            "operating_system_version": "26.5.2",
            "operating_system_build": "25F84",
            "architecture": "arm64",
            "python_implementation": "CPython",
            "python_version": "3.14.5",
            "pip_version": "26.1.1",
        },
        "ollama": {
            "base_url": "http://127.0.0.1:11434",
            "client_executable_path": "/Applications/Ollama.app/Contents/Resources/ollama",
            "client_executable_sha256": _digest(b"ollama-client"),
            "client_version": "0.32.6",
            "server_version": "0.32.6",
        },
        "models": {
            "inference": {
                "provider_id": sidecars["leaf_model_infer"]["provider_id"],
                "capability_name": "model.infer",
                "model_id": "qwen3.6:27b",
                "manifest_sha256": (
                    "sha256:a50eda8ed977ab48a12431878896b27ffd5cef552c17af3317d9623b939a7f1e"
                ),
            },
            "embedding_source": {
                "provider_id": sidecars["model_embed"]["provider_id"],
                "capability_name": "model.embed",
                "model_id": "qwen3-embedding:4b",
                "manifest_sha256": (
                    "sha256:df5bd2e3c74cd8d069d21dc038f1b359fcdc9458fce1c99bd43c9eb1518ff907"
                ),
                "dimensions": 2048,
            },
            "embedding_target": {
                "provider_id": sidecars["model_embed"]["provider_id"],
                "capability_name": "model.embed",
                "model_id": "qwen3-embedding:0.6b",
                "manifest_sha256": (
                    "sha256:ac6da0dfba84a81fdbfbaf330198c33cd77c4cdfc53e8bc50eb581914a15621d"
                ),
                "dimensions": 1024,
            },
        },
        "artifacts": {
            "core_wheel": {
                "bundle_path": "artifacts/branespace-0.1.0rc1-py3-none-any.whl",
                "sha256": _digest(b"test-wheel\n"),
            },
            "core_sdist": {
                "bundle_path": "artifacts/branespace-0.1.0rc1.tar.gz",
                "sha256": _digest(b"test-sdist\n"),
            },
        },
    }
    operator_documents = {
        "changelog": "docs/release/0.1.0rc1-release-notes.md",
        "security_policy": ".github/SECURITY.md",
        "support_policy": "docs/release/0.1.0rc1-support-envelope.md",
        "release_readme": "docs/release/README.md",
        "backup_restore_rollback": "docs/release/0.1.0rc1-backup-restore-rollback.md",
        "compatibility_lock_and_bundle": ("docs/release/0.1.0rc1-compatibility-lock-and-bundle.md"),
        "installation_and_verification": ("docs/release/0.1.0rc1-installation-and-verification.md"),
        "operator_recovery": "docs/release/0.1.0rc1-operator-recovery.md",
        "web_shell_integration": "docs/release/0.1.0rc1-web-shell-integration-v1.md",
        "compatibility_lock_schema": ("docs/release/schemas/compatibility-lock-v1.schema.json"),
        "acceptance_audit_schema": ("docs/release/schemas/acceptance-audit-v1.schema.json"),
        "release_tag_receipt_schema": ("docs/release/schemas/release-tag-receipt-v1.schema.json"),
        "acceptance_procedure_registry": ACCEPTANCE_PROCEDURES_BUNDLE_PATH,
        "subgoal4_release_plan": ("docs/release/0.1.0rc1-production-release-convergence.md"),
        "web_shell_presenter_proof_vector": (
            "tests/fixtures/governance/web_shell_presenter_proof_v1.json"
        ),
    }
    lock["operator_documents"] = {
        role: {
            "bundle_path": relative,
            "sha256": _digest(_operator_document_material()[relative]),
        }
        for role, relative in operator_documents.items()
    }
    return lock


def _operator_document_material() -> dict[str, bytes]:
    paths = (
        "docs/release/0.1.0rc1-release-notes.md",
        ".github/SECURITY.md",
        "docs/release/0.1.0rc1-support-envelope.md",
        "docs/release/README.md",
        "docs/release/0.1.0rc1-backup-restore-rollback.md",
        "docs/release/0.1.0rc1-compatibility-lock-and-bundle.md",
        "docs/release/0.1.0rc1-installation-and-verification.md",
        "docs/release/0.1.0rc1-operator-recovery.md",
        "docs/release/0.1.0rc1-web-shell-integration-v1.md",
        "docs/release/schemas/compatibility-lock-v1.schema.json",
        "docs/release/schemas/acceptance-audit-v1.schema.json",
        "docs/release/schemas/release-tag-receipt-v1.schema.json",
        ACCEPTANCE_PROCEDURES_BUNDLE_PATH,
        "docs/release/0.1.0rc1-production-release-convergence.md",
        "tests/fixtures/governance/web_shell_presenter_proof_v1.json",
    )
    result = {path: f"test operator document: {path}\n".encode() for path in paths}
    result[ACCEPTANCE_PROCEDURES_BUNDLE_PATH] = ACCEPTANCE_PROCEDURES_PATH.read_bytes()
    return result


def _acceptance_audit(lock: dict[str, object]) -> dict[str, object]:
    return {
        "schema_id": "branespace.release_acceptance_audit.v1",
        "schema_version": 1,
        "compatibility_lock_sha256": _digest(canonical_json_bytes(lock)),
        "release": copy.deepcopy(lock["release"]),
        "source_pins": copy.deepcopy(lock["source_pins"]),
        "qualified_host": copy.deepcopy(lock["qualified_host"]),
        "gates": {
            name: {
                "status": "passed",
                "evidence": {
                    "bundle_path": f"evidence/{name}.json",
                    "sha256": _digest(canonical_json_bytes(_acceptance_evidence(lock, name))),
                },
            }
            for name in ACCEPTANCE_GATE_NAMES
        },
    }


def _acceptance_evidence(lock: dict[str, object], gate_name: str) -> dict[str, object]:
    procedures = load_acceptance_procedures(ACCEPTANCE_PROCEDURES_PATH)
    procedure = procedures["procedures"][gate_name]
    final_gate = gate_name == "pre_closeout_clean_source_worktrees"
    evidence = {
        "schema_id": "branespace.release_acceptance_evidence.v1",
        "schema_version": 1,
        "gate_id": gate_name,
        "procedure_id": procedure["procedure_id"],
        "procedure_sha256": _digest(canonical_json_bytes(procedure)),
        "compatibility_lock_sha256": _digest(canonical_json_bytes(lock)),
        "started_at_utc": ("2026-08-08T12:00:00Z" if final_gate else "2026-08-08T11:59:59Z"),
        "completed_at_utc": ("2026-08-08T12:00:01Z" if final_gate else "2026-08-08T12:00:00Z"),
        "result": "passed",
        "exit_code": 0,
        "required_checks_run": 1,
        "required_checks_passed": 1,
        "required_checks_failed": 0,
        "required_checks_skipped": 0,
        "summary": f"test-only evidence for {gate_name}",
    }
    if procedure["details_kind"] == "four_role":
        evidence["four_role_details"] = _four_role_details(
            lock,
            surface="cli" if gate_name == "four_role_cli_live" else "http",
        )
    else:
        details = {
            "schema_id": "branespace.release_generic_gate_details.v1",
            "procedure_id": procedure["procedure_id"],
            "derivation": procedure["evidence_source"],
        }
        if procedure["evidence_source"] == "four_role_derived":
            details["source_cli_evidence_sha256"] = _digest(
                canonical_json_bytes(_acceptance_evidence(lock, "four_role_cli_live"))
            )
            details["source_http_evidence_sha256"] = _digest(
                canonical_json_bytes(_acceptance_evidence(lock, "four_role_http_live"))
            )
        evidence["generic_details"] = details
    return evidence


def _four_role_details(
    lock: dict[str, object],
    *,
    surface: str,
) -> dict[str, object]:
    pins = lock["source_pins"]
    host = lock["qualified_host"]
    ollama = lock["ollama"]
    models = lock["models"]
    catalogs = lock["catalogs"]
    plugins = lock["plugins"]
    sidecars = lock["provider_sidecars"]
    memory = lock["memory_candidate_probe"]
    return {
        "schema_id": "branespace.release_four_role_gate_details.v1",
        "surface": surface,
        "compatibility_lock_sha256": _digest(canonical_json_bytes(lock)),
        "core_commit": pins["core"]["commit"],
        "agentic_engine_commit": pins["agentic_engine"]["commit"],
        "memory_commit": pins["memory"]["commit"],
        "macos_computer_commit": pins["macos_computer_resource"]["commit"],
        **copy.deepcopy(host),
        "ollama_base_url": ollama["base_url"],
        "ollama_client_executable_path": ollama["client_executable_path"],
        "ollama_client_executable_sha256": ollama["client_executable_sha256"],
        "ollama_client_version": ollama["client_version"],
        "ollama_server_version": ollama["server_version"],
        "inference_model_id": models["inference"]["model_id"],
        "inference_model_sha256": models["inference"]["manifest_sha256"],
        "source_embedding_model_id": models["embedding_source"]["model_id"],
        "source_embedding_model_sha256": models["embedding_source"]["manifest_sha256"],
        "source_embedding_dimensions": models["embedding_source"]["dimensions"],
        "target_embedding_model_id": models["embedding_target"]["model_id"],
        "target_embedding_model_sha256": models["embedding_target"]["manifest_sha256"],
        "target_embedding_dimensions": models["embedding_target"]["dimensions"],
        "core_catalog_sha256": catalogs["core"]["tree_sha256"],
        "agentic_engine_catalog_sha256": catalogs["agentic_engine"]["tree_sha256"],
        "memory_catalog_sha256": catalogs["memory"]["tree_sha256"],
        "macos_computer_catalog_sha256": catalogs["macos_computer_resource"]["tree_sha256"],
        "combined_catalog_sha256": _digest(canonical_json_bytes(catalogs)),
        "plugins_sha256": _digest(canonical_json_bytes(plugins)),
        "provider_sidecars_sha256": _digest(canonical_json_bytes(sidecars)),
        "agent_provider_id": sidecars["agent_run"]["provider_id"],
        "model_infer_provider_id": sidecars["leaf_model_infer"]["provider_id"],
        "model_embed_provider_id": sidecars["model_embed"]["provider_id"],
        "memory_plugin_id": memory["memory_plugin_id"],
        "memory_recall_provider_id": memory["memory_recall_provider_id"],
        "memory_observe_provider_id": memory["memory_observe_provider_id"],
        "memory_scope_id": memory["memory_scope_id"],
        "computer_provider_id": sidecars["computer_execute"]["provider_id"],
        "cli_seed_job_id": "job.cli.seed",
        "cli_recall_job_id": "job.cli.recall",
        "http_job_id": "job.http",
        "post_revectorization_job_id": "job.post_revectorization",
        "revectorization_job_id": "job.revectorization",
        "cli_seed_move_count": 2,
        "cli_recall_move_count": 4,
        "http_move_count": 4,
        "post_revectorization_move_count": 4,
        "source_vector_space_digest": _digest(b"source-vector-space"),
        "target_vector_space_digest": _digest(b"target-vector-space"),
        "fact_sha256": _digest(b"private-test-fact"),
        "sqlite_database_count": 3,
        "installed_wheel_runtime": True,
        "repository_pins_clean": True,
        "catalog_custody": True,
        "role_paths_exact": True,
        "memory_fact_retained": True,
        "memory_recall_observed": True,
        "memory_observe_observed": True,
        "revectorization_promoted": True,
        "private_content_absent_from_core": True,
        "http_duplicate_suppression": True,
        "sqlite_integrity": True,
        "metadata_integrity": True,
    }


def _digest(value: bytes) -> str:
    return f"sha256:{hashlib.sha256(value).hexdigest()}"


def _commit(label: str) -> str:
    return hashlib.sha1(label.encode(), usedforsecurity=False).hexdigest()


def _all_schema_keys(value: object) -> set[str]:
    if type(value) is dict:
        return set(value) | {key for item in value.values() for key in _all_schema_keys(item)}
    if type(value) is list:
        return {key for item in value for key in _all_schema_keys(item)}
    return set()


if __name__ == "__main__":
    unittest.main()
