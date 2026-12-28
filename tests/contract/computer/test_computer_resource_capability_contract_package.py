from __future__ import annotations

import unittest

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
    COMPUTER_EXECUTE_RESPONSE_SCHEMA_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_SEMANTIC_PROFILE_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_SEMANTIC_PROFILE_ID,
)
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

PLUGIN_ROOT = PROJECT_ROOT / "plugins"

POSIX_SEMANTIC_DIGEST = "sha256:220bd9894b463504aee3f1c1ac9d1dfcf9d76ce7318cadc1921156bfa5c4c457"
WINDOWS_SEMANTIC_DIGEST = "sha256:05d87eb127300cf8baa1f75ccf274ec3d6b647aa1034e660d84fbb18647d15c7"
SHARED_REQUEST_SCHEMA_DIGEST = (
    "sha256:d5a8f87863469cc40047d51c43f1e825213f9dee05199ac5a26d88c4ff1f3214"
)
SHARED_RESPONSE_SCHEMA_DIGEST = (
    "sha256:86243725169c7596633a212ce8bfb16c8e2d24862f0734bcf50b77b52bea4f2b"
)


class ComputerResourceCapabilityContractPackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.discovery = discover_source_plugins([PLUGIN_ROOT])
        cls.catalog = DeclaredCapabilityContractCatalog.from_source_records(
            cls.discovery.records,
        )
        cls.packages = {
            package.contract_id: package
            for package in cls.catalog.packages()
            if package.declared_steward_plugin_id == COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID
        }
        cls.posix = cls.packages[COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID]
        cls.windows = cls.packages[COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID]

    def test_steward_declares_exactly_two_literal_package_identities(self) -> None:
        """The two published computer.execute identities remain distinct from acquisition."""
        self.assertEqual(self.discovery.errors, ())
        self.assertEqual(self.discovery.conflicts, ())
        self.assertEqual(
            frozenset(
                package.contract_id
                for package in self.packages.values()
                if package.capability_name == COMPUTER_EXECUTE_CAPABILITY_NAME
            ),
            frozenset(
                (
                    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
                    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
                )
            ),
        )
        self.assertEqual(self.posix.capability_name, COMPUTER_EXECUTE_CAPABILITY_NAME)
        self.assertEqual(self.windows.capability_name, COMPUTER_EXECUTE_CAPABILITY_NAME)
        self.assertEqual(
            self.posix.contract_digest,
            COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
        )
        self.assertEqual(
            self.windows.contract_digest,
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST,
        )

    def test_semantic_and_schema_component_digests_are_literal_and_stable(self) -> None:
        self.assertEqual(
            (
                self.posix.profile_id,
                self.posix.semantic_profile_digest,
                self.posix.request_schema_digest,
                self.posix.response_schema_digest,
            ),
            (
                COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_SEMANTIC_PROFILE_ID,
                POSIX_SEMANTIC_DIGEST,
                SHARED_REQUEST_SCHEMA_DIGEST,
                SHARED_RESPONSE_SCHEMA_DIGEST,
            ),
        )
        self.assertEqual(
            (
                self.windows.profile_id,
                self.windows.semantic_profile_digest,
                self.windows.request_schema_digest,
                self.windows.response_schema_digest,
            ),
            (
                COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_SEMANTIC_PROFILE_ID,
                WINDOWS_SEMANTIC_DIGEST,
                SHARED_REQUEST_SCHEMA_DIGEST,
                SHARED_RESPONSE_SCHEMA_DIGEST,
            ),
        )
        self.assertEqual(self.posix.request_schema_id, COMPUTER_EXECUTE_REQUEST_SCHEMA_ID)
        self.assertEqual(self.windows.request_schema_id, COMPUTER_EXECUTE_REQUEST_SCHEMA_ID)
        self.assertEqual(self.posix.response_schema_id, COMPUTER_EXECUTE_RESPONSE_SCHEMA_ID)
        self.assertEqual(self.windows.response_schema_id, COMPUTER_EXECUTE_RESPONSE_SCHEMA_ID)
        self.assertEqual(self.posix.request_schema, self.windows.request_schema)
        self.assertEqual(self.posix.response_schema, self.windows.response_schema)

    def test_request_schema_is_closed_and_matches_the_shared_bounded_shape(self) -> None:
        schema = self.posix.request_schema
        self.assertEqual(
            frozenset(schema["properties"]),
            frozenset(("schema_version", "executable", "arguments", "cwd")),
        )
        self.assertEqual(
            frozenset(schema["required"]),
            frozenset(("schema_version", "executable", "arguments", "cwd")),
        )
        self.assertIs(schema["additionalProperties"], False)
        self.assertEqual(schema["properties"]["executable"]["maxLength"], 4_096)
        self.assertEqual(schema["properties"]["cwd"]["maxLength"], 4_096)
        self.assertEqual(schema["properties"]["arguments"]["maxItems"], 128)
        self.assertEqual(
            schema["properties"]["arguments"]["items"]["maxLength"],
            8_192,
        )

    def test_response_schema_is_closed_bounded_and_excludes_host_unknown(self) -> None:
        schema = self.posix.response_schema
        properties = schema["properties"]
        self.assertEqual(
            frozenset(properties),
            frozenset(("schema_version", "outcome", "termination", "stdout", "stderr")),
        )
        self.assertEqual(
            frozenset(schema["required"]),
            frozenset(("schema_version", "outcome")),
        )
        self.assertIs(schema["additionalProperties"], False)
        self.assertEqual(
            frozenset(properties["outcome"]["enum"]),
            frozenset(
                (
                    "completed",
                    "launch_failed",
                    "cancelled",
                    "deadline_exceeded",
                    "output_limit_exceeded",
                )
            ),
        )
        self.assertNotIn("outcome_unknown", properties["outcome"]["enum"])
        for stream_name in ("stdout", "stderr"):
            self.assertEqual(
                properties[stream_name]["properties"]["data_base64"]["maxLength"],
                1_048_576,
            )
            self.assertEqual(
                properties[stream_name]["properties"]["byte_count"]["maximum"],
                786_432,
            )

    def test_stream_semantics_commit_to_ordered_prefix_and_eof_completeness(self) -> None:
        required_clauses = (
            "preserve byte order independently",
            "exact retained prefix starting at byte zero",
            "complete=true means EOF was observed and every byte before EOF was retained",
            "complete=false means EOF or full retention was not established",
            "makes no claim that an omitted suffix remains available",
        )

        for package in (self.posix, self.windows):
            for clause in required_clauses:
                with self.subTest(contract_id=package.contract_id, clause=clause):
                    self.assertIn(clause, package.semantic_profile_document)

    def test_posix_semantics_distinguish_native_shebang_from_provider_shell_selection(
        self,
    ) -> None:
        document = self.posix.semantic_profile_document

        self.assertIn("no provider-selected command string or shell", document)
        self.assertIn("native executable-format semantics", document)
        self.assertIn("shebang interpreter declared by a script", document)
        self.assertIn("not selected or substituted by the provider", document)

    def test_launch_failure_means_the_requested_payload_did_not_begin(self) -> None:
        for package in (self.posix, self.windows):
            with self.subTest(contract_id=package.contract_id):
                self.assertIn(
                    "launch_failed proves the requested executable payload did not begin",
                    package.semantic_profile_document,
                )
                self.assertIn(
                    "cancelled and deadline_exceeded either prove the requested executable "
                    "payload did not begin",
                    package.semantic_profile_document,
                )


if __name__ == "__main__":
    unittest.main()
