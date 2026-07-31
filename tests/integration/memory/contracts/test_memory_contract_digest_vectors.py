from __future__ import annotations

import ast
import copy
import hashlib
import json
import re
import unittest
from pathlib import Path

import tests.integration.memory.contracts.memory_contract_digest_vector_fixture as independent_oracle
from branespace.kernel.domain.capabilities.contract_encoding import (
    canonical_json_bytes as core_bytes,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    scoped_authority_scope_digest as core_scoped_digest,
)
from tests.integration.memory.contracts.memory_contract_digest_vector_fixture import (
    CANONICAL_DOMAIN_DIGESTS,
    CANONICAL_DOMAIN_VALUE,
    CANONICAL_DOMAIN_VALUE_HEX,
    EXPECTED_BINDING_DIGEST,
    EXPECTED_CHANGED_PAYLOAD_DIGEST,
    EXPECTED_CONTENT_OBJECT_ID,
    EXPECTED_DELIVERY_KEY,
    EXPECTED_DIRECT_AUTHORITY_SCOPE_DIGEST,
    EXPECTED_NO_DOMAIN_DIGEST,
    EXPECTED_NO_NUL_REQUEST_DIGEST,
    EXPECTED_ORDINARY_JSON_REQUEST_DIGEST,
    EXPECTED_PAYLOAD_DIGEST,
    EXPECTED_PROJECT_AUTHORITY_SCOPE_DIGEST,
    EXPECTED_PROPOSAL_DIGEST,
    EXPECTED_REQUEST_DIGEST,
    EXPECTED_REVERSED_SOURCE_PROPOSAL_DIGEST,
    EXPECTED_REVERSED_SOURCE_REQUEST_DIGEST,
    MATERIALIZE_BINDING_DOMAIN,
    MATERIALIZE_CONTRACT_DIGEST,
    MATERIALIZE_DIRECT_AUTHORITY_DOMAIN,
    MATERIALIZE_PROPOSAL_DOMAIN,
    MATERIALIZE_REQUEST_DOMAIN,
    MEMORY_DIGEST_DOMAINS,
    PROJECT_CONTRACT_DIGEST,
    PROJECT_DELIVERY_KEY_DOMAIN,
    PROJECT_PAYLOAD_DOMAIN,
    IndependentCanonicalJsonError,
    build_positive_vector,
    canonical_json_bytes,
    capability_contract_digests,
    capability_contract_package_digest_envelope,
    capability_semantic_profile_digest_envelope,
    content_object_id,
    decode_unique_json,
    memory_domain_digest,
    normalize_capability_contract_schema,
    proposal_with_reversed_sources,
    scoped_authority_scope_digest,
)
from tests.support.capabilities.capability_contract_fixture import (
    MATERIALIZE_DIGESTS,
    MEMORY_STEWARD_PLUGIN_ID,
    PROJECT_DIGESTS,
    memory_capability_contract_package_values,
)
from tools.repository_paths import REPOSITORY_ROOT

_COMPANION_PATH = (
    REPOSITORY_ROOT
    / "docs"
    / "superpowers"
    / "specs"
    / "2026-07-16-plugin-owned-memory-materialization-and-projection-contract.md"
)


class MemoryContractDigestPositiveVectorTests(unittest.TestCase):
    def test_independent_oracle_imports_only_standard_library_modules(self) -> None:
        source_path = Path(independent_oracle.__file__).resolve()
        tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))
        imported_roots = {
            alias.name.partition(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        } | {
            node.module.partition(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module is not None
        }

        self.assertEqual(
            imported_roots,
            {"__future__", "dataclasses", "hashlib", "json", "typing"},
        )

    def test_independent_adr117_oracle_reproduces_both_package_digest_sets(self) -> None:
        materialize_package, project_package = memory_capability_contract_package_values()
        cases = (
            (
                "materialize",
                materialize_package,
                MATERIALIZE_DIGESTS,
                3_986,
                869,
            ),
            ("project", project_package, PROJECT_DIGESTS, 5_525, 849),
        )

        for name, package, expected_digests, semantic_bytes, package_bytes in cases:
            with self.subTest(package=name):
                self.assertEqual(
                    capability_contract_digests(
                        steward_plugin_id=MEMORY_STEWARD_PLUGIN_ID,
                        package=package,
                    ),
                    expected_digests,
                )
                self.assertEqual(
                    len(
                        canonical_json_bytes(
                            capability_semantic_profile_digest_envelope(
                                steward_plugin_id=MEMORY_STEWARD_PLUGIN_ID,
                                package=package,
                            )
                        )
                    ),
                    semantic_bytes,
                )
                self.assertEqual(
                    len(
                        canonical_json_bytes(
                            capability_contract_package_digest_envelope(
                                steward_plugin_id=MEMORY_STEWARD_PLUGIN_ID,
                                package=package,
                            )
                        )
                    ),
                    package_bytes,
                )

        self.assertEqual(MATERIALIZE_DIGESTS["package"], MATERIALIZE_CONTRACT_DIGEST)
        self.assertEqual(PROJECT_DIGESTS["package"], PROJECT_CONTRACT_DIGEST)

    def test_independent_adr117_normalization_sorts_only_required_and_enum(self) -> None:
        value = {
            "required": ["b", "a"],
            "enum": ["z", "a"],
            "ordered": ["z", "a"],
            "nested": [{"required": ["y", "x"], "ordered": ["y", "x"]}],
        }

        self.assertEqual(
            normalize_capability_contract_schema(value),
            {
                "required": ["a", "b"],
                "enum": ["a", "z"],
                "ordered": ["z", "a"],
                "nested": [{"required": ["x", "y"], "ordered": ["y", "x"]}],
            },
        )

    def test_companion_positive_vectors_equal_independent_oracle_bytes(self) -> None:
        document = _COMPANION_PATH.read_text(encoding="utf-8")
        section_marker = "### 9.6 Canonical positive vectors"
        next_section_marker = "### 9.7 Canonical negative vectors"
        self.assertEqual(document.count(section_marker), 1)
        self.assertEqual(document.count(next_section_marker), 1)
        section = document.split(section_marker, 1)[1].split(next_section_marker, 1)[0]
        vector = build_positive_vector()
        labeled_preimages = (
            ("The content object is 125 bytes:", vector.content_object),
            ("The exact propose request is:", vector.propose_request),
            ("The exact proposal record is:", vector.proposal),
            (
                "The exact generic project-authority scope is:",
                vector.project_authority_scope,
            ),
            ("The exact direct-authority scope is:", vector.direct_authority_scope),
            ("The exact complete binding is:", vector.binding),
            ("The exact projection body is:", vector.projection_body),
            ("The exact delivery-key record is:", vector.delivery_key_record),
        )

        all_json_blocks = re.findall(r"```json\n(.*?)\n```", section, flags=re.DOTALL)
        self.assertEqual(len(all_json_blocks), len(labeled_preimages))
        for body in all_json_blocks:
            self.assertNotIn("\n", body)
            self.assertNotIn("\r", body)
            self.assertEqual(body, body.strip())
            self.assertTrue(body.startswith("{") and body.endswith("}"))

        for label, preimage in labeled_preimages:
            with self.subTest(label=label):
                pattern = re.compile(re.escape(label) + r"\n\n```json\n([^\n]+)\n```")
                matches = pattern.findall(section)
                self.assertEqual(len(matches), 1)
                self.assertEqual(
                    matches[0],
                    canonical_json_bytes(preimage).decode("utf-8"),
                )

        expected_literals = {
            *CANONICAL_DOMAIN_DIGESTS.values(),
            CANONICAL_DOMAIN_VALUE_HEX,
            MATERIALIZE_CONTRACT_DIGEST,
            PROJECT_CONTRACT_DIGEST,
            EXPECTED_CONTENT_OBJECT_ID,
            EXPECTED_REQUEST_DIGEST,
            EXPECTED_PROPOSAL_DIGEST,
            EXPECTED_PROJECT_AUTHORITY_SCOPE_DIGEST,
            EXPECTED_DIRECT_AUTHORITY_SCOPE_DIGEST,
            EXPECTED_BINDING_DIGEST,
            EXPECTED_PAYLOAD_DIGEST,
            EXPECTED_DELIVERY_KEY,
        }
        for literal in expected_literals:
            with self.subTest(literal=literal):
                self.assertIn(literal, section)

    def test_companion_negative_vectors_keep_canonical_and_schema_layers_exact(self) -> None:
        document = _COMPANION_PATH.read_text(encoding="utf-8")
        section = document.split("### 9.7 Canonical negative vectors", 1)[1].split(
            "## 10. Decision Acceptance Prerequisites",
            1,
        )[0]
        ordinary_row = next(
            line for line in section.splitlines() if "ordinary JSON newline escape" in line
        )
        canonical_invalid_row = next(
            line for line in section.splitlines() if "lone surrogate, float" in line
        )

        self.assertIn(
            r"ordinary JSON newline escape `\n` instead of canonical `\u000a`",
            ordinary_row,
        )
        self.assertNotIn(r"`\\n`", ordinary_row)
        self.assertIn(EXPECTED_ORDINARY_JSON_REQUEST_DIGEST, ordinary_row)
        self.assertNotIn("boolean", canonical_invalid_row)
        self.assertIn(
            "wrong JSON types including a boolean in an integer\n  field",
            section,
        )

    def test_full_positive_preimages_have_literal_expected_digests(self) -> None:
        vector = build_positive_vector()

        self.assertEqual(content_object_id(vector.content_object), EXPECTED_CONTENT_OBJECT_ID)
        self.assertEqual(len(canonical_json_bytes(vector.content_object)), 125)
        self.assertEqual(
            memory_domain_digest(MATERIALIZE_REQUEST_DOMAIN, vector.propose_request),
            EXPECTED_REQUEST_DIGEST,
        )
        self.assertEqual(
            memory_domain_digest(MATERIALIZE_PROPOSAL_DOMAIN, vector.proposal),
            EXPECTED_PROPOSAL_DIGEST,
        )
        self.assertEqual(
            scoped_authority_scope_digest(vector.project_authority_scope),
            EXPECTED_PROJECT_AUTHORITY_SCOPE_DIGEST,
        )
        self.assertEqual(
            memory_domain_digest(
                MATERIALIZE_DIRECT_AUTHORITY_DOMAIN,
                vector.direct_authority_scope,
            ),
            EXPECTED_DIRECT_AUTHORITY_SCOPE_DIGEST,
        )
        self.assertEqual(
            memory_domain_digest(MATERIALIZE_BINDING_DOMAIN, vector.binding),
            EXPECTED_BINDING_DIGEST,
        )
        self.assertEqual(
            memory_domain_digest(PROJECT_PAYLOAD_DOMAIN, vector.projection_body),
            EXPECTED_PAYLOAD_DIGEST,
        )
        self.assertEqual(
            memory_domain_digest(PROJECT_DELIVERY_KEY_DOMAIN, vector.delivery_key_record),
            EXPECTED_DELIVERY_KEY,
        )

    def test_domain_separation_has_exact_canonical_byte_vector(self) -> None:
        canonical = canonical_json_bytes(CANONICAL_DOMAIN_VALUE)

        self.assertEqual(canonical.hex(), CANONICAL_DOMAIN_VALUE_HEX)
        self.assertEqual(
            canonical.decode("utf-8"),
            '{"schema_version":1,"text":"café\\u000a","z":-2}',
        )
        self.assertEqual(
            {
                domain: memory_domain_digest(domain, CANONICAL_DOMAIN_VALUE)
                for domain in MEMORY_DIGEST_DOMAINS
            },
            CANONICAL_DOMAIN_DIGESTS,
        )
        self.assertEqual(len(set(CANONICAL_DOMAIN_DIGESTS.values())), 6)

    def test_independent_oracle_matches_core_only_at_existing_boundaries(self) -> None:
        vector = build_positive_vector()
        preimages = (
            vector.content_object,
            vector.propose_request,
            vector.proposal,
            vector.project_authority_scope,
            vector.direct_authority_scope,
            vector.binding,
            vector.projection_body,
            vector.delivery_key_record,
        )

        for preimage in preimages:
            with self.subTest(fields=tuple(sorted(preimage))):
                self.assertEqual(canonical_json_bytes(preimage), core_bytes(preimage))
        self.assertEqual(
            scoped_authority_scope_digest(vector.project_authority_scope),
            core_scoped_digest(vector.project_authority_scope),
        )


class MemoryContractDigestMutationVectorTests(unittest.TestCase):
    def test_source_order_changes_request_and_regenerated_proposal_digests(self) -> None:
        vector = build_positive_vector()
        changed_request = copy.deepcopy(vector.propose_request)
        changed_request["sources"].reverse()
        changed_proposal = proposal_with_reversed_sources(vector)

        self.assertEqual(
            memory_domain_digest(MATERIALIZE_REQUEST_DOMAIN, changed_request),
            EXPECTED_REVERSED_SOURCE_REQUEST_DIGEST,
        )
        self.assertEqual(
            memory_domain_digest(MATERIALIZE_PROPOSAL_DOMAIN, changed_proposal),
            EXPECTED_REVERSED_SOURCE_PROPOSAL_DIGEST,
        )
        self.assertNotEqual(EXPECTED_REVERSED_SOURCE_REQUEST_DIGEST, EXPECTED_REQUEST_DIGEST)
        self.assertNotEqual(EXPECTED_REVERSED_SOURCE_PROPOSAL_DIGEST, EXPECTED_PROPOSAL_DIGEST)

    def test_payload_change_changes_payload_digest_but_not_delivery_key(self) -> None:
        vector = build_positive_vector()
        changed_projection = copy.deepcopy(vector.projection_body)
        changed_projection["content"]["text"] = "Remember café!\n"
        changed_projection["content"]["utf8_bytes"] = 16

        self.assertEqual(
            memory_domain_digest(PROJECT_PAYLOAD_DOMAIN, changed_projection),
            EXPECTED_CHANGED_PAYLOAD_DIGEST,
        )
        self.assertNotEqual(EXPECTED_CHANGED_PAYLOAD_DIGEST, EXPECTED_PAYLOAD_DIGEST)
        self.assertEqual(
            memory_domain_digest(PROJECT_DELIVERY_KEY_DOMAIN, vector.delivery_key_record),
            EXPECTED_DELIVERY_KEY,
        )

        invalid_key_shape = copy.deepcopy(vector.delivery_key_record)
        invalid_key_shape["payload_digest"] = EXPECTED_CHANGED_PAYLOAD_DIGEST
        self.assertNotEqual(
            memory_domain_digest(PROJECT_DELIVERY_KEY_DOMAIN, invalid_key_shape),
            EXPECTED_DELIVERY_KEY,
        )

    def test_ordinary_json_missing_domain_and_missing_nul_are_not_admitted(self) -> None:
        canonical = canonical_json_bytes(CANONICAL_DOMAIN_VALUE)
        domain = MATERIALIZE_REQUEST_DOMAIN.encode("utf-8")
        ordinary = json.dumps(
            CANONICAL_DOMAIN_VALUE,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")

        self.assertEqual(
            "sha256:" + hashlib.sha256(canonical).hexdigest(),
            EXPECTED_NO_DOMAIN_DIGEST,
        )
        self.assertEqual(
            "sha256:" + hashlib.sha256(domain + canonical).hexdigest(),
            EXPECTED_NO_NUL_REQUEST_DIGEST,
        )
        self.assertEqual(
            "sha256:" + hashlib.sha256(domain + b"\x00" + ordinary).hexdigest(),
            EXPECTED_ORDINARY_JSON_REQUEST_DIGEST,
        )
        self.assertNotEqual(ordinary, canonical)
        self.assertNotEqual(
            EXPECTED_ORDINARY_JSON_REQUEST_DIGEST,
            CANONICAL_DOMAIN_DIGESTS[MATERIALIZE_REQUEST_DOMAIN],
        )


class MemoryContractIndependentCanonicalNegativeTests(unittest.TestCase):
    def test_rejects_noncanonical_scalar_container_and_cycle_mechanics(self) -> None:
        cyclic: list[object] = []
        cyclic.append(cyclic)
        invalid_values = (
            {"value": "\ud800"},
            {"value": 1.5},
            {"value": 2**63},
            {1: "non-string key"},
            ("tuple",),
            cyclic,
        )

        for value in invalid_values:
            with (
                self.subTest(value=repr(value)[:80]),
                self.assertRaises(IndependentCanonicalJsonError),
            ):
                canonical_json_bytes(value)

    def test_raw_decoder_rejects_duplicate_float_and_overflow_mechanics(self) -> None:
        invalid_documents = (
            '{"a":1,"a":2}',
            '{"value":1.5}',
            '{"value":9223372036854775808}',
            '{"value":NaN}',
        )

        for document in invalid_documents:
            with (
                self.subTest(document=document),
                self.assertRaises(IndependentCanonicalJsonError),
            ):
                decode_unique_json(document)

    def test_rejects_unlisted_domain_instead_of_silently_generalizing(self) -> None:
        with self.assertRaises(IndependentCanonicalJsonError):
            memory_domain_digest(
                "branespace.memory.materialize.request.v2",
                CANONICAL_DOMAIN_VALUE,
            )


if __name__ == "__main__":
    unittest.main()
