from __future__ import annotations

import hashlib
import hmac
import re
import subprocess
import tomllib
import unittest
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ADR_DIRECTORY = PROJECT_ROOT / "docs" / "adr"
ADR_LEGACY_MAP = ADR_DIRECTORY / "LEGACY-MAP.md"
SUPPORTING_DIRECTORY = PROJECT_ROOT / "docs" / "superpowers"
ADR_FILENAME_PATTERN = re.compile(r"ADR-(?P<number>\d{3})-.+\.md\Z")
ADR_TITLE_PATTERN = re.compile(r"^# ADR-(?P<number>\d{3}): .+$", re.MULTILINE)
ADR_REFERENCE_PATTERN = re.compile(r"\bADR-(?P<number>\d{3})\b")
ADR_AMENDMENT_DECLARATION_PATTERN = re.compile(
    r"^Amends: (?P<targets>ADR-\d{3}(?:, ADR-\d{3})*)$",
    re.MULTILINE,
)
ADR_COMPANION_DECLARATION_PATTERN = re.compile(
    r"^Normative companion: "
    r"(?P<path>docs/superpowers/(?:specs|plans)/[a-z0-9][a-z0-9._/-]*\.md)$",
    re.MULTILINE,
)
COMPANION_STATUS_PATTERN = re.compile(
    r"^Status: (?P<status>Proposed|Accepted|Superseded|Rejected) "
    r"normative companion to ADR-(?P<number>\d{3})$",
    re.MULTILINE,
)
COMPANION_CLAIM_PATTERN = re.compile(
    r"normative companion to ADR-(?P<number>\d{3})",
    re.IGNORECASE,
)
ADR_ALLOWED_STATUSES = frozenset(("Proposed", "Accepted", "Superseded", "Rejected"))
CURRENT_ADR_NUMBERS = frozenset(
    (
        "001",
        "002",
        "003",
        "004",
        "005",
        "006",
        "007",
        "008",
        "010",
        "012",
        "013",
        "016",
        "023",
        "028",
        "034",
        "040",
        "042",
        "064",
        "065",
        "071",
        "074",
        "079",
        "081",
        "088",
        "095",
        "097",
        "103",
        "105",
        "115",
        "116",
        "117",
        "118",
        "120",
        "121",
        "122",
    )
)
ADR_BASELINE_TAG = "adr-baseline-2026-07-12"
ADR_BASELINE_COMMIT = "86a44c6432199c0c9d1a909e9f02d132ace6ff60"
LEGACY_ROW_PATTERN = re.compile(
    r"^\| ADR-(?P<number>\d{3}) \| (?P<title>[^|]+) \| "
    r"(?P<disposition>Absorbed|Evidence|Rejected) \| "
    r"(?P<anchors>ADR-\d{3}(?: and ADR-\d{3})?|None) \|$",
    re.MULTILINE,
)


class ProjectMetadataTests(unittest.TestCase):
    def load_pyproject(self) -> dict[str, object]:
        return tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    def test_project_requires_python_314(self) -> None:
        pyproject = (PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8")

        self.assertIn('requires-python = ">=3.14,<3.15"', pyproject)

    def test_dev_dependencies_include_ruff(self) -> None:
        pyproject = self.load_pyproject()

        project = pyproject["project"]
        dev_dependencies = project["optional-dependencies"]["dev"]

        self.assertIn("ruff", dev_dependencies)

    def test_http_server_dependencies_are_optional_and_testable_in_dev(self) -> None:
        pyproject = self.load_pyproject()

        project = pyproject["project"]
        optional_dependencies = project["optional-dependencies"]
        server_dependencies = optional_dependencies["server"]
        dev_dependencies = optional_dependencies["dev"]

        self.assertIn("fastapi", server_dependencies)
        self.assertIn("uvicorn", server_dependencies)
        self.assertIn("httpx2", dev_dependencies)
        for dependency in server_dependencies:
            self.assertIn(dependency, dev_dependencies)

    def test_ruff_targets_python_314_with_project_line_lengths(self) -> None:
        pyproject = self.load_pyproject()

        ruff = pyproject["tool"]["ruff"]
        lint = ruff["lint"]
        pycodestyle = lint["pycodestyle"]

        self.assertEqual(ruff["line-length"], 100)
        self.assertEqual(ruff["target-version"], "py314")
        self.assertEqual(pycodestyle["max-line-length"], 120)

    def test_ruff_uses_project_lint_and_format_conventions(self) -> None:
        pyproject = self.load_pyproject()

        ruff = pyproject["tool"]["ruff"]
        lint = ruff["lint"]
        formatter = ruff["format"]

        self.assertEqual(lint["select"], ["E", "F", "I", "B", "UP", "SIM"])
        self.assertEqual(lint["ignore"], ["E111", "E114", "E117"])
        self.assertEqual(formatter["quote-style"], "double")
        self.assertEqual(formatter["indent-style"], "space")
        self.assertEqual(formatter["line-ending"], "auto")
        self.assertTrue(formatter["docstring-code-format"])

    def test_python_version_file_selects_latest_patch_series(self) -> None:
        python_version = (PROJECT_ROOT / ".python-version").read_text(encoding="utf-8").strip()

        self.assertEqual(python_version, "3.14.5")

    def test_migration_adr_matches_current_trigger_based_baseline(self) -> None:
        adr = (PROJECT_ROOT / "docs/adr/ADR-001-sqlite-migrations.md").read_text(encoding="utf-8")

        self.assertNotIn("trigger-heavy SQL scripts", adr)

    def test_plugin_activation_policy_documents_inert_migration_file_checks(self) -> None:
        blueprint = (PROJECT_ROOT / "BRANESPACE_PROJECT_BLUEPRINT.md").read_text(encoding="utf-8")
        adr = (PROJECT_ROOT / "docs/adr/ADR-008-durable-plugin-lifecycle-registry.md").read_text(
            encoding="utf-8"
        )

        for document in (blueprint, adr):
            normalized_document = " ".join(document.split())
            self.assertIn("migration file presence", normalized_document)
            self.assertIn("read migration contents", normalized_document)

    def test_plugin_activation_adr_rejects_phase_status_table_and_runtime_loading(
        self,
    ) -> None:
        adr = (
            PROJECT_ROOT / "docs/adr/ADR-012-plugin-activation-is-separate-from-runtime-loading.md"
        ).read_text(encoding="utf-8")
        normalized_adr = " ".join(adr.split())

        self.assertIn("must not add a physical `plugin_phase_status` table", normalized_adr)
        self.assertIn("must not execute against the branespace kernel database", normalized_adr)
        self.assertIn("must not be populated during source discovery", normalized_adr)

    def test_plugin_owned_migration_adr_preserves_activation_and_storage_boundaries(
        self,
    ) -> None:
        adr = (
            PROJECT_ROOT
            / "docs/adr/ADR-013-plugin-activation-orchestrates-plugin-owned-migrations.md"
        ).read_text(encoding="utf-8")
        normalized_adr = " ".join(adr.split())

        self.assertIn(
            "The user-facing activation command may orchestrate a plugin-owned migration phase",
            normalized_adr,
        )
        self.assertIn("Plugin-owned SQLite storage is optional", normalized_adr)
        self.assertIn("must never execute against the branespace kernel database", normalized_adr)
        self.assertIn(
            "Shared application data must not be modeled through common plugin DDL",
            normalized_adr,
        )
        self.assertIn("memory.provider_database.transaction.v1", normalized_adr)
        self.assertIn(
            "authoritative only inside the exact selected plugin's typed",
            normalized_adr,
        )
        self.assertIn("must not share truth through common DDL", normalized_adr)

    def test_accepted_memory_adr_closes_identity_and_amendment_gate(self) -> None:
        path = (
            PROJECT_ROOT
            / "docs/adr/ADR-121-plugin-owned-memory-observation-recall-private-corpus-and-vector-space-boundary.md"
        )
        adr = path.read_text(encoding="utf-8")
        normalized_adr = " ".join(adr.split())

        self.assertEqual(adr_status(adr), "Accepted")
        self.assertEqual(
            adr_declared_amendment_targets(adr),
            {"013", "040", "064", "071", "074", "079", "081", "116"},
        )
        self.assertNotIn("Normative companion:", markdown_section(adr, "Status"))
        self.assertNotIn("Before acceptance", adr)
        self.assertNotIn("Acceptance must atomically", adr)

        required_identities = (
            "ai.branespace.core.models",
            "ai.branespace.core.memory",
            "ai.branespace.core.settings",
            "ai.branespace.core.agent_runtime",
            "model.embed.v1",
            "model.embed.semantics.v1",
            "model.embed.request.v1",
            "model.embed.response.v1",
            "model.embed.vector_space.v1",
            "memory.observe.v1",
            "memory.observe.semantics.v1",
            "memory.observe.request.v1",
            "memory.observe.response.v1",
            "memory.recall.v1",
            "memory.recall.semantics.v1",
            "memory.recall.request.v1",
            "memory.recall.response.v1",
            "memory.revectorize.v1",
            "memory.revectorize.semantics.v1",
            "memory.revectorize.request.v1",
            "memory.revectorize.response.v1",
            "model.provider_options.v1",
            "memory.provider_database.transaction.v1",
            "x-branespace-options",
            "plugin.settings.capability_model_options.v1",
            "plugin.settings.action.v1",
            "model.embed.binding.v1",
            "model.embed.authority_scope.v1",
            "memory.observe.binding.v1",
            "memory.observe.authority_scope.v1",
            "memory.recall.binding.v1",
            "memory.recall.authority_scope.v1",
            "memory.revectorize.binding.v1",
            "memory.revectorize.authority_scope.v1",
            "agent.run.single_move.memory_aware.v1",
            "agent.run.memory_aware.binding.v1",
            "agent.run.memory_aware.runtime_requirement.v1",
            "agent.run.memory_aware.authority_scope.v1",
            "agent.run.memory_recall_provider",
            "agent.run.memory_observe_provider",
            "agent.run.memory_aware.job_metadata.v1",
            "agent.run.memory_aware.move_metadata.v1",
            "agent.run.memory_aware.model_inference_intent.v1",
            "agent.run.memory_aware.failure_closure.v1",
            "kernel.model_embedding.invoke",
            "kernel.model_embedding.authority.grant",
            "kernel.model_embedding.authority.revoke",
            "kernel.memory_operations.authority.grant",
            "kernel.memory_operations.authority.revoke",
            "kernel.plugin_settings.replace",
            "kernel.memory_revectorizations.start",
            "kernel.memory_revectorizations.cancel",
            "kernel.model.embedding",
            "kernel.model.embedding.started",
            "kernel.model.embedding.completed",
            "kernel.model.embedding.failed",
            "kernel.model.embedding.response_invalid",
            "kernel.memory.operation",
            "memory.revectorize.job_authorization.v1",
            "memory.revectorize.job_metadata.v1",
            "kernel.memory.operation.intent_recorded",
            "kernel.memory.operation.outcome_recorded",
            "kernel.agent.runtime",
            "ai.branespace.provider.openai.embedding",
            "ai.branespace.provider.ollama.embedding",
            "kernel.agent.move.memory_selection.recorded",
            "memory.revectorize.v1",
            "kernel.job.created",
            "kernel.job.state_changed",
        )
        for identity in required_identities:
            self.assertIn(identity, adr)

        self.assertIn("without changing their meanings", normalized_adr)
        self.assertIn("content-blind idempotency", normalized_adr)
        self.assertIn("analogous to ADR-115's dual-subject invariant", normalized_adr)
        self.assertIn("not shared, portable, or editable branespace truth", normalized_adr)

        reciprocal_identity_checks = {
            "ADR-013-plugin-activation-orchestrates-plugin-owned-migrations.md": (
                "memory.provider_database.transaction.v1",
            ),
            "ADR-040-local-http-command-authority-and-bounded-idempotency-registry.md": (
                "kernel.plugin_settings.replace",
                "kernel.memory_revectorizations.start",
                "kernel.memory_revectorizations.cancel",
            ),
            "ADR-064-plugin-contract-vocabulary-boundary.md": (
                "plugin.settings.capability_model_options.v1",
                "plugin.settings.action.v1",
            ),
            "ADR-071-model-inference-capability-and-provider-boundary.md": (
                "model.embed.v1",
                "model.provider_options.v1",
            ),
            "ADR-074-connection-settings-and-secret-vault-boundary.md": (
                "model target/options query",
                "ProviderInvocationContext",
            ),
            "ADR-079-provider-model-scoped-invocation-authority-boundary.md": (
                "model.embed.authority_scope.v1",
                "kernel.model.embedding.response_invalid",
            ),
            "ADR-081-official-model-provider-runtime-boundary.md": (
                "ai.branespace.provider.openai.embedding",
                "ai.branespace.provider.ollama.embedding",
            ),
            "ADR-116-distinct-bounded-agent-run-capability-and-durable-single-move-boundary.md": (
                "agent.run.single_move.memory_aware.v1",
                "agent.run.memory_aware.runtime_requirement.v1",
                "agent.run.memory_aware.authority_scope.v1",
                "kernel.agent.move.memory_selection.recorded",
            ),
        }
        for filename, identities in reciprocal_identity_checks.items():
            reciprocal = (ADR_DIRECTORY / filename).read_text(encoding="utf-8")
            for identity in identities:
                self.assertIn(identity, reciprocal, filename)

    def test_accepted_computer_execution_adr_closes_identity_and_amendment_gate(
        self,
    ) -> None:
        path = (
            PROJECT_ROOT
            / "docs/adr/ADR-122-plugin-owned-computer-execution-trusted-host-authority-and-resource-binding-boundary.md"
        )
        adr = path.read_text(encoding="utf-8")
        normalized_adr = " ".join(adr.split())

        self.assertEqual(adr_status(adr), "Accepted")
        self.assertEqual(adr_declared_amendment_targets(adr), {"034", "040"})
        companion_relative_path = (
            "docs/superpowers/specs/2026-07-22-direct-supervised-computer-execution-contract.md"
        )
        self.assertIn(
            f"Normative companion: {companion_relative_path}",
            markdown_section(adr, "Status"),
        )
        companion = (PROJECT_ROOT / companion_relative_path).read_text(encoding="utf-8")
        normalized_companion = " ".join(companion.split())

        required_identities = (
            "ai.branespace.core.computer_resources",
            "computer.execute",
            "computer.execute.trusted_host.posix_argv.v1",
            "computer.execute.semantics.trusted_host.posix_argv.v1",
            "computer.execute.trusted_host.windows_create_process.v1",
            "computer.execute.semantics.trusted_host.windows_create_process.v1",
            "computer.execute.request.trusted_host.v1",
            "computer.execute.response.trusted_host.v1",
            "computer.execute.windows_command_line.msvcrt.v1",
        )
        for identity in required_identities:
            self.assertIn(identity, adr)

        required_digests = (
            "sha256:220bd9894b463504aee3f1c1ac9d1dfcf9d76ce7318cadc1921156bfa5c4c457",
            "sha256:05d87eb127300cf8baa1f75ccf274ec3d6b647aa1034e660d84fbb18647d15c7",
            "sha256:d5a8f87863469cc40047d51c43f1e825213f9dee05199ac5a26d88c4ff1f3214",
            "sha256:86243725169c7596633a212ce8bfb16c8e2d24862f0734bcf50b77b52bea4f2b",
            "sha256:5f3e7cc852e6b57e0b670d3bb3b52aaac0d50364a1ef3c06c7618f07617c267c",
            "sha256:fe203dd7519ca4a26a861f6bfbe87d69a69d6a602e5afee5e232d135290d531b",
        )
        for digest in required_digests:
            self.assertIn(digest, adr)

        self.assertIn("critical-risk capability family", normalized_adr)
        self.assertIn("containment=none", normalized_adr)
        self.assertIn("can never downgrade", normalized_adr)
        self.assertIn("different semantic contract", normalized_adr)
        self.assertIn("must never redispatch an uncertain effect", normalized_adr)
        self.assertIn("direct-supervised profile only", normalized_adr)

        companion_identities = (
            "computer.execute.direct_supervised.v1",
            "computer.resource.declaration.trusted_host.v1",
            "computer.resource.descriptor.trusted_host.v1",
            "computer.resource.inspect_record.v1",
            "computer.resource.resolver.trusted_host.v1",
            "computer.execute.binding.trusted_host.v1",
            "computer.execute.plan.direct_supervised.v1",
            "computer.execute.supervised_challenge.v1",
            "computer.execute.supervised_authority.v1",
            "computer.execute.operation_record.v1",
            "computer.execute.operation_inspection.v1",
            "computer.execute.prepare_request.direct_supervised.v1",
            "computer.execute.challenge_packet.direct_supervised.v1",
            "computer.execute.prepare_result.direct_supervised.v1",
            "computer.execute.provider_context.v1",
            "computer.execute.direct_result.v1",
            "computer.execute.callback.trusted_host.v1",
            "computer.execute.presenter.local_cli_controlling_tty.v1",
            "computer.execute.resource_quarantine.v1",
            "computer.execute.intent.v1",
            "computer.execute.terminal.v1",
            "kernel.computer_executions.prepare_supervised",
            "kernel.computer_executions.approve_supervised",
            "kernel.computer_executions.execute_supervised",
            "kernel.computer_executions.inspect",
            "kernel.computer.execution.intent_recorded",
            "kernel.computer.execution.terminal_recorded",
        )
        for identity in companion_identities:
            self.assertIn(identity, companion)

        self.assertIn("prepared -> approved -> consumed", normalized_companion)
        self.assertIn("There is no HTTP approval route", normalized_companion)
        self.assertIn("never persisted, hashed separately", normalized_companion)
        self.assertIn(
            "WARNING: This command will run with your current user account on this "
            "trusted host. It can read, change, or delete files and use the network. "
            "Branespace does not isolate it or guarantee that child processes or "
            "side effects stop. Review every field before approving.",
            companion,
        )
        self.assertIn("ASCII-only renderer", companion)
        self.assertIn("U+1F600 to `\\uD83D\\uDE00`", companion)
        self.assertIn("not a fourth durable table", normalized_companion)
        self.assertIn(
            "The exact challenge packet—without a separate execute or approval "
            "variant—is both the HTTP execute body and the controlling-terminal "
            "approval packet.",
            normalized_companion,
        )
        self.assertIn(
            "maximum active prepared-or-approved challenges database-wide 256",
            normalized_companion,
        )
        self.assertIn("code `replaced`", normalized_companion)
        self.assertIn(
            "Operational unavailability without identity drift leaves the approved "
            "challenge unchanged until expiry.",
            normalized_companion,
        )
        self.assertIn(
            "Worker generation is never a plan, authority, durable binding, event, "
            "or database input.",
            normalized_companion,
        )
        self.assertIn(
            "Cancellation and cleanup mechanics are immutable semantics of the "
            "accepted contract and exact provider artifact.",
            normalized_companion,
        )
        sensitive_dto_schema = """computer.execute.prepare_request.direct_supervised.v1
  schema_id
  resource_reference
  request: exact computer.execute.request.trusted_host.v1

computer.execute.challenge_packet.direct_supervised.v1
  schema_id
  challenge_id
  challenge_token
  resource_reference
  request: exact computer.execute.request.trusted_host.v1

computer.execute.prepare_result.direct_supervised.v1
  schema_id
  challenge_packet: exact challenge-packet DTO above
  plan: exact closed computer.execute.plan.direct_supervised.v1 object
  plan_commitment
  fingerprint"""
        self.assertIn(sensitive_dto_schema, companion)
        event_payload_schemas = """`computer.execute.intent.v1` contains exactly:

```text
schema_id
operation_id, profile_id
command_name: kernel.computer_executions.execute_supervised
actor_id: local.node.operator
command_origin, authority_scope
challenge_id, authority_id, authority_digest
binding: full computer.execute.binding.trusted_host.v1 record
policy: full computer.execute.policy.direct_supervised.v1 record
limits: full computer.execute.limits.direct_supervised.v1 record
plan_commitment, physical_resource_lock_id
request_schema_id, warning_id
http_idempotency_request_digest: sha256 digest | null
request_content_persisted: false
response_content_persisted: false
recorded_at
```

`computer.execute.terminal.v1` contains exactly:

```text
schema_id
operation_id, intent_event_id
authority_id, authority_digest
binding_digest, policy_digest, limits_digest
provider_outcome
streams_present
termination_kind: exit_code | signal | null
termination_code: integer | null
stdout_retained_byte_count: integer | null
stdout_complete: Boolean | null
stderr_retained_byte_count: integer | null
stderr_complete: Boolean | null
request_content_persisted: false
response_content_persisted: false
recorded_at
```"""
        self.assertIn(event_payload_schemas, companion)
        companion_invariants = (
            "binding: full computer.execute.binding.trusted_host.v1 record",
            "policy: full computer.execute.policy.direct_supervised.v1 record",
            "limits: full computer.execute.limits.direct_supervised.v1 record",
            "closed `limits`, nullable closed `quarantine`, and Boolean `terminal_present`",
            "The operation's `intent_event_id` must identify the exact canonical intent event",
            "When the operation has a `terminal_event_id`, it must identify the exact "
            "canonical terminal event",
            "host_generation_id, resource_reference physical_resource_lock_id",
            "maximum active challenges per authority-scope/physical-resource 1",
            "A partial unique constraint permits at most one active challenge for that tuple",
            "A packet is structurally parsed and its challenge identity, token MAC, "
            "resource reference, and request are verified before it can access "
            "mutable challenge state",
            "Every exact identified challenge access then first compares one host UTC "
            "instant with `expires_at`",
            "Every `expired` and `invalidated` row is retained for at least 24 hours",
            "while either its authority or operation exists—whichever is longer",
            "Policy and limits are immutable within one mounted generation",
            "never advertised, overridden by a request, or included in `limits_digest`",
            "This v1 profile has no independently mutable supervised-authority revocation state",
            "Supervisor discovery before T1 is readiness only",
            "After T1, another worker cannot substitute",
            "never copied into a descriptor, binding, digest, event, database row, or inspection",
            "matching `^[a-z][a-z0-9_]*(?:\\.[a-z][a-z0-9_]*)*$`",
            "occupying 1 through 8,192 UTF-8 bytes",
            "without widening, clamping, substitution, or negotiation",
            "`aggregate_argument_bytes` from `argument_bytes` through the lesser of "
            "65,536 and `argument_count * argument_bytes`",
            "`approved_at` and `consumed_at` equal their respective transition's "
            "`state_changed_at`",
            "must be greater than or equal to the prior value",
            "two transitions may legitimately share that second",
            "`^[a-z][a-z0-9_]{0,63}$`",
            "The independently host-derived `principal_digest` is the complete "
            "durable principal binding",
            "The initial first-party local provider declares `deadline_milliseconds=120000`",
        )
        for invariant in companion_invariants:
            self.assertIn(invariant, normalized_companion)
        self.assertNotIn("provider_principal_revision_digest", companion)

        self.assertIn(
            "A change to safe planning facts—OS/platform facts, shell executable "
            "revision, affordances, or advertised limits—rotates the safe descriptor "
            "revision.",
            normalized_adr,
        )
        self.assertIn(
            "For the second authority form, Run-delegation revocation serializes with admission.",
            normalized_adr,
        )
        self.assertIn(
            "The first direct-supervised profile has no independently mutable "
            "authority-revocation state",
            normalized_adr,
        )
        self.assertIn(
            "A change to private principal, policy, selected provider, activated "
            "manifest or runtime artifact, or another private binding fact rotates "
            "the binding or mounted generation as applicable.",
            normalized_adr,
        )
        self.assertIn("execute c2445d3a30cca3f9", companion)
        self.assertIn(
            "hmac-sha256:c2445d3a30cca3f9f8eed74c30e6bab26060a160a9d7c2ff4ecc72dfe9011221",
            companion,
        )
        vector_match = re.search(
            r"The exact canonical plan bytes are:\n\n```json\n(?P<bytes>\{.*\})\n```",
            companion,
        )
        self.assertIsNotNone(vector_match)
        vector_mac = hmac.new(
            bytes(range(32)),
            vector_match.group("bytes").encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        self.assertEqual(
            vector_mac,
            "c2445d3a30cca3f9f8eed74c30e6bab26060a160a9d7c2ff4ecc72dfe9011221",
        )
        self.assertIn("Only HTTP execute uses idempotency", normalized_companion)
        self.assertIn("dedicated, single-purpose provider supervisor process", companion)

        reciprocal_identity_checks = {
            "ADR-034-first-local-capability-provider-invocation.md": (
                "computer.execute",
                "one-attempt execution",
            ),
            "ADR-040-local-http-command-authority-and-bounded-idempotency-registry.md": (
                "computer.execute",
                "Dedicated Computer Execution",
                "Run-bound delegation",
            ),
        }
        for filename, identities in reciprocal_identity_checks.items():
            reciprocal = (ADR_DIRECTORY / filename).read_text(encoding="utf-8")
            for identity in identities:
                self.assertIn(identity, reciprocal, filename)

    def test_adr_numbers_are_unique_and_match_titles(self) -> None:
        records = adr_records()
        numbers = [number for number, _, _ in records]

        self.assertEqual(len(numbers), len(set(numbers)))
        for number, path, contents in records:
            title_match = ADR_TITLE_PATTERN.search(contents)

            self.assertIsNotNone(title_match, path)
            self.assertEqual(title_match.group("number"), number, path)

    def test_current_and_legacy_adr_identities_are_complete_and_reserved(self) -> None:
        current_numbers = {number for number, _, _ in adr_records()}
        legacy = legacy_records()
        legacy_numbers = [number for number, _, _, _ in legacy]
        expected_reserved_numbers = {f"{number:03}" for number in range(1, 123)}
        legacy_map = ADR_LEGACY_MAP.read_text(encoding="utf-8")

        self.assertEqual(current_numbers, CURRENT_ADR_NUMBERS)
        self.assertEqual(len(legacy_numbers), 87)
        self.assertEqual(len(legacy_numbers), len(set(legacy_numbers)))
        self.assertEqual(current_numbers & set(legacy_numbers), set())
        self.assertEqual(current_numbers | set(legacy_numbers), expected_reserved_numbers)
        self.assertIn(ADR_BASELINE_TAG, legacy_map)
        self.assertIn(ADR_BASELINE_COMMIT, legacy_map)
        self.assertIn("The next eligible\nnumber is `123`", legacy_map)

        for number, title, disposition, anchors in legacy:
            self.assertTrue(title.strip(), number)
            anchor_numbers = set(ADR_REFERENCE_PATTERN.findall(anchors))
            if disposition == "Rejected":
                self.assertEqual(anchors, "None", number)
            else:
                self.assertGreater(len(anchor_numbers), 0, number)
                self.assertEqual(anchor_numbers - current_numbers, set(), number)

    def test_legacy_baseline_tag_is_annotated_and_matches_map(self) -> None:
        self.assertTrue((PROJECT_ROOT / ".git").exists())
        self.assertEqual(git_output("cat-file", "-t", ADR_BASELINE_TAG).strip(), "tag")
        self.assertEqual(
            git_output("rev-parse", f"{ADR_BASELINE_TAG}^{{}}").strip(),
            ADR_BASELINE_COMMIT,
        )

        title_output = git_output("grep", "-h", "^# ADR-", ADR_BASELINE_TAG, "--", "docs/adr")
        title_matches = list(ADR_TITLE_PATTERN.finditer(title_output))
        baseline_titles = {
            match.group("number"): match.group().split(": ", 1)[1] for match in title_matches
        }
        expected_numbers = {f"{number:03}" for number in range(1, 120)}

        self.assertEqual(len(title_matches), 119)
        self.assertEqual(set(baseline_titles), expected_numbers)
        for number, title, _, _ in legacy_records():
            self.assertEqual(title, baseline_titles[number], number)

    def test_adrs_have_valid_dates_core_sections_and_statuses(self) -> None:
        for _, path, contents in adr_records():
            date_lines = re.findall(r"^Date: (\d{4}-\d{2}-\d{2})$", contents, re.MULTILINE)

            self.assertEqual(len(date_lines), 1, path)
            date.fromisoformat(date_lines[0])
            for heading in ("Status", "Context", "Decision"):
                self.assertEqual(contents.count(f"## {heading}\n"), 1, path)
            self.assertIn(adr_status(contents), ADR_ALLOWED_STATUSES, path)

    def test_adr_references_resolve(self) -> None:
        records = adr_records()
        known_numbers = {number for number, _, _ in records}
        documents = [contents for _, _, contents in records]
        documents.append((ADR_DIRECTORY / "README.md").read_text(encoding="utf-8"))

        referenced_numbers = {
            match.group("number")
            for contents in documents
            for match in ADR_REFERENCE_PATTERN.finditer(contents)
        }

        self.assertEqual(referenced_numbers - known_numbers, set())

    def test_current_decision_spine_contains_only_accepted_adrs(self) -> None:
        records = adr_records()
        statuses = {number: adr_status(contents) for number, _, contents in records}
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        spine = markdown_section(register, "Current Decision Spine")

        spine_numbers = {match.group("number") for match in ADR_REFERENCE_PATTERN.finditer(spine)}

        self.assertGreater(len(spine_numbers), 0)
        self.assertEqual(
            {
                number: statuses[number]
                for number in spine_numbers
                if statuses[number] != "Accepted"
            },
            {},
        )

    def test_current_decision_spine_is_the_complete_accepted_corpus(self) -> None:
        records = adr_records()
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        spine = markdown_section(register, "Current Decision Spine")
        spine_numbers = set(ADR_REFERENCE_PATTERN.findall(spine))
        accepted_numbers = {
            number for number, _, contents in records if adr_status(contents) == "Accepted"
        }

        self.assertEqual(spine_numbers, accepted_numbers)

    def test_proposed_decision_register_matches_proposed_adrs(self) -> None:
        records = adr_records()
        proposed_numbers = {
            number for number, _, contents in records if adr_status(contents) == "Proposed"
        }
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        proposals = markdown_section(register, "Proposed Decisions")
        registered_numbers = set(re.findall(r"^- ADR-(\d{3}):", proposals, re.MULTILINE))

        self.assertEqual(registered_numbers, proposed_numbers)

    def test_accepted_status_metadata_does_not_reference_proposed_adrs(self) -> None:
        records = adr_records()
        statuses = {number: adr_status(contents) for number, _, contents in records}

        for _, path, contents in records:
            if adr_status(contents) != "Accepted":
                continue
            status_section = markdown_section(contents, "Status")
            proposed_references = {
                number
                for number in ADR_REFERENCE_PATTERN.findall(status_section)
                if statuses.get(number) == "Proposed"
            }

            self.assertEqual(proposed_references, set(), path)

    def test_cross_adr_amendments_have_reciprocal_metadata(self) -> None:
        records = adr_records()
        contents_by_number = {number: contents for number, _, contents in records}
        paths_by_number = {number: path for number, path, _ in records}
        declared_targets = {
            number: adr_declared_amendment_targets(contents) for number, _, contents in records
        }

        for source, path, contents in records:
            status_section = markdown_section(contents, "Status")
            declarations = list(ADR_AMENDMENT_DECLARATION_PATTERN.finditer(status_section))
            self.assertLessEqual(len(declarations), 1, path)
            amenders = set(re.findall(r"^Amended by ADR-(\d{3})\b", status_section, re.MULTILINE))
            for amender in amenders:
                self.assertIn(amender, declared_targets, path)
                self.assertIn(source, declared_targets.get(amender, set()), path)

        for amender, targets in declared_targets.items():
            for target in targets:
                self.assertIn(target, contents_by_number, paths_by_number[amender])
                target_status = markdown_section(contents_by_number.get(target, ""), "Status")
                self.assertRegex(
                    target_status,
                    rf"(?m)^Amended by ADR-{amender}\b",
                    paths_by_number[target],
                )

    def test_normative_companions_are_exact_single_layer_and_status_bound(self) -> None:
        records = adr_records()
        contents_by_number = {number: contents for number, _, contents in records}
        paths_by_number = {number: path for number, path, _ in records}
        claims: dict[str, tuple[str, str]] = {}

        for number, path, contents in records:
            status_section = markdown_section(contents, "Status")
            declarations = list(ADR_COMPANION_DECLARATION_PATTERN.finditer(status_section))

            self.assertLessEqual(len(declarations), 1, path)
            if not declarations:
                continue
            relative_path = declarations[0].group("path")
            self.assertNotIn("..", Path(relative_path).parts, path)
            self.assertNotIn(number, claims, path)
            claims[number] = (relative_path, adr_status(contents))

        companions: dict[str, tuple[str, str, Path, str]] = {}
        for path in sorted(SUPPORTING_DIRECTORY.rglob("*.md")):
            contents = path.read_text(encoding="utf-8")
            matches = list(COMPANION_STATUS_PATTERN.finditer(contents))
            claim_matches = list(COMPANION_CLAIM_PATTERN.finditer(contents))
            if not matches:
                self.assertEqual(claim_matches, [], path)
                continue

            self.assertEqual(len(matches), 1, path)
            self.assertEqual(len(claim_matches), 1, path)
            self.assertEqual(claim_matches[0].group("number"), matches[0].group("number"), path)
            relative_path = path.relative_to(PROJECT_ROOT).as_posix()
            self.assertNotIn(relative_path, companions, path)
            match = matches[0]
            companions[relative_path] = (
                match.group("number"),
                match.group("status"),
                path,
                contents,
            )

        self.assertGreater(len(claims), 0)
        self.assertEqual(
            {relative_path for relative_path, _ in claims.values()},
            set(companions),
        )

        for owner, (relative_path, status) in claims.items():
            companion_owner, companion_status, path, contents = companions[relative_path]
            self.assertIn(owner, contents_by_number, path)
            self.assertEqual(companion_owner, owner, path)
            self.assertEqual(companion_status, status, path)
            for other_path in companions:
                if other_path != relative_path:
                    self.assertNotIn(other_path, contents, path)

        self.assertEqual(set(claims), {owner for owner, _, _, _ in companions.values()})
        for owner in claims:
            self.assertIn(owner, paths_by_number)

    def test_superseded_adrs_have_reciprocal_metadata(self) -> None:
        records = adr_records()
        contents_by_number = {number: contents for number, _, contents in records}

        for number, path, contents in records:
            if adr_status(contents) != "Superseded":
                continue
            targets = re.findall(r"\bSuperseded by ADR-(\d{3})\b", contents)

            self.assertEqual(len(targets), 1, path)
            target = targets[0]
            self.assertNotEqual(target, number, path)
            self.assertIn(target, contents_by_number, path)
            self.assertIn(f"Supersedes ADR-{number}", contents_by_number[target])


def adr_records() -> tuple[tuple[str, Path, str], ...]:
    records: list[tuple[str, Path, str]] = []
    for path in sorted(ADR_DIRECTORY.glob("ADR-*.md")):
        filename_match = ADR_FILENAME_PATTERN.fullmatch(path.name)
        if filename_match is None:
            raise AssertionError(f"ADR filename is invalid: {path}")
        records.append(
            (
                filename_match.group("number"),
                path,
                path.read_text(encoding="utf-8"),
            )
        )
    return tuple(records)


def legacy_records() -> tuple[tuple[str, str, str, str], ...]:
    contents = ADR_LEGACY_MAP.read_text(encoding="utf-8")
    return tuple(
        (
            match.group("number"),
            match.group("title").strip(),
            match.group("disposition"),
            match.group("anchors"),
        )
        for match in LEGACY_ROW_PATTERN.finditer(contents)
    )


def git_output(*arguments: str) -> str:
    completed = subprocess.run(
        ("git", *arguments),
        cwd=PROJECT_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout


def adr_status(contents: str) -> str:
    status_section = markdown_section(contents, "Status")
    for line in status_section.splitlines():
        if line.strip():
            return line.strip()
    raise AssertionError("ADR Status section is empty.")


def adr_declared_amendment_targets(contents: str) -> set[str]:
    status_section = markdown_section(contents, "Status")
    return {
        reference.group("number")
        for clause in ADR_AMENDMENT_DECLARATION_PATTERN.finditer(status_section)
        for reference in ADR_REFERENCE_PATTERN.finditer(clause.group("targets"))
    }


def markdown_section(contents: str, heading: str) -> str:
    marker = f"## {heading}\n"
    if contents.count(marker) != 1:
        raise AssertionError(f"Markdown section must occur exactly once: {heading}")
    section = contents.split(marker, 1)[1]
    return section.split("\n## ", 1)[0]


if __name__ == "__main__":
    unittest.main()
