from __future__ import annotations

import hashlib
import hmac
import json
import re
import unittest

from branespace.app.services.extensions.runtime.mounted.onboarding_expansion import (
    ONBOARDING_RUNTIME_PLUGIN_IDS,
)
from tests.support.architecture.adr_corpus import (
    ADR_DIRECTORY,
    adr_declared_amendment_targets,
    adr_records,
    adr_status,
    markdown_section,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT


class ProjectMetadataTests(unittest.TestCase):
    def test_stock_homebrew_handoff_keeps_existing_authority_owners(self):
        adr = next(contents for number, _, contents in adr_records() if number == "162")
        self.assertEqual(adr_status(adr), "Accepted")
        section = " ".join(
            markdown_section(
                adr, "Stock Homebrew removal/install handoff (2026-10-26 amendment)"
            ).split()
        )
        for requirement in (
            "There is no dependency on modifying Homebrew",
            "temporary handoff is a reference, never authority by itself",
            "starts only previously running instances",
            "Package-manager rollback callbacks cannot select an older generation",
            "proof that storage has not advanced",
            "Ordinary start, login and reboot do not clear this hold",
            "elevated package hooks never read private databases",
        ):
            self.assertIn(requirement, section)

    def test_ollama_setup_authority_is_separate_from_ordinary_inference(self):
        adr = next(contents for number, _, contents in adr_records() if number == "081")
        self.assertEqual(adr_status(adr), "Accepted")
        amendment = " ".join(
            markdown_section(
                adr, "2026-10-25 Provider Onboarding And Ollama Setup Amendment"
            ).split()
        )
        for requirement in (
            "Connection forms project the selected plugin's inert declarations",
            "Generic capability invocation excludes both setup and inspection",
            "A durable operation records the exact plan before effects",
            "Only the newest unexpired review in canonical event order may be approved",
            "a stale review cannot bypass that acknowledgement",
            "it does not grant inference, embedding or data egress",
        ):
            self.assertIn(requirement, amendment)

    def test_onboarding_expansion_keeps_its_exact_closed_runtime_set(self):
        adr_133_path = ADR_DIRECTORY / (
            "decisions/surfaces/ADR-133-bounded-onboarding-runtime-generation-expansion.md"
        )
        adr_133 = adr_133_path.read_text(encoding="utf-8")
        self.assertIn("Amended by ADR-140 on 2026-08-26", adr_133)
        closed_runtime_match = re.search(
            r"The operation may add only these first-party onboarding runtimes\n"
            r"\(including `ai\.branespace\.scheduler\.local`, added by ADR-172\):\n\n"
            r"```text\n(?P<plugin_ids>.*?)\n```",
            adr_133,
            re.DOTALL,
        )
        self.assertIsNotNone(closed_runtime_match, adr_133_path)
        expected_registration_only_plugin_ids = frozenset(
            {
                "ai.branespace.core.agentic_engine",
                "ai.branespace.context.compaction",
                "ai.branespace.provider.openai",
                "ai.branespace.provider.ollama",
                "ai.branespace.provider.vllm",
                "ai.branespace.provider.gemini",
                "ai.branespace.provider.bedrock",
                "ai.branespace.provider.azure",
                "ai.branespace.provider.vertex",
                "ai.branespace.provider.cloudflare",
                "ai.branespace.provider.deepseek",
                "ai.branespace.provider.groq",
                "ai.branespace.provider.lmstudio",
                "ai.branespace.provider.mistral",
                "ai.branespace.provider.openrouter",
                "ai.branespace.provider.xai",
                "ai.branespace.provider.anthropic",
                "ai.branespace.relevance.local_vector",
                "ai.branespace.scheduler.local",
            }
        )
        self.assertEqual(
            frozenset(closed_runtime_match.group("plugin_ids").splitlines()),
            expected_registration_only_plugin_ids,
        )
        self.assertEqual(
            ONBOARDING_RUNTIME_PLUGIN_IDS,
            expected_registration_only_plugin_ids
            | {
                "ai.branespace.memory.local_vector",
                "ai.branespace.provider.computer.local_macos",
                "ai.branespace.provider.computer.local_windows",
                "ai.branespace.provider.computer.local_linux",
            },
        )
        normalized_133 = " ".join(adr_133.split())
        for required in (
            "exact **delta boundary**",
            "candidate loaded-plugin set minus the current loaded-plugin set",
            "exact requested onboarding runtimes",
            "normalized non-callable contribution projection",
            "complete loaded-plugin set remains a subset of the closed onboarding set",
            "failure reported for an unrequested, non-loaded plugin",
            "Before any runtime entrypoint import",
            "exact union of current loaded-plugin IDs and requested onboarding IDs",
            "cannot execute an activated outside-set entrypoint",
        ):
            self.assertIn(required, normalized_133, adr_133_path)
        adr_146_path = (
            ADR_DIRECTORY
            / "decisions/surfaces/ADR-146-standard-agentic-foundation-onboarding-boundary.md"
        )
        adr_146 = adr_146_path.read_text(encoding="utf-8")
        foundation_match = re.search(
            r"selected above:\n\n```text\n(?P<plugin_ids>.*?)\n```", adr_146, re.DOTALL
        )
        self.assertIsNotNone(foundation_match, adr_146_path)
        self.assertEqual(
            frozenset(foundation_match.group("plugin_ids").splitlines()),
            expected_registration_only_plugin_ids | {"ai.branespace.memory.local_vector"},
        )
        normalized_146 = " ".join(adr_146.split())
        for required in (
            "closed foundation-addition set",
            "Fresh-instance onboarding installs, enables and activates",
            "managed Basic Inference and Agent Profiles",
            "Selection and installation grant no source retention, summarization or model egress authority",
            "summaries use the selected instance database under ADR-175",
            "unrelated registration-only runtimes already mounted by Core may coexist",
            "exact local Memory resolvers may already be present",
            "settings snapshot matches the exact activated Memory plugin version and manifest digest",
            "exact unchanged selector values",
        ):
            self.assertIn(required, normalized_146, adr_146_path)

    def test_history_composition_defers_to_current_budget_and_compaction_owners(self):
        adr = (
            ADR_DIRECTORY / "ADR-138-plugin-owned-durable-session-context-composition-boundary.md"
        ).read_text()
        normalized = " ".join(adr.split())
        self.assertIn("shared model-aware compaction", markdown_section(adr, "Status"))
        for requirement in (
            "Pre-public model-aware replacement (2026-10-25)",
            "ADR-095's shared compaction amendment replaces this document's fixed "
            "candidate/turn/character selection and prohibition of derived context",
            "ADR-071 owns effective model-budget facts and configured fallback precedence",
            "No old grant implicitly authorizes a new compaction provider or summarizer destination",
            "The current selection identity is `conversation.turn.context_selection.v3`",
            "Storage page sizes remain I/O batching, never history selection policy",
            "The old bounded selection identities cannot authorize this disclosure after "
            "the pre-public cutover",
        ):
            self.assertIn(requirement, normalized)

    def test_setup_tab_renewal_does_not_expand_ordinary_browser_binding_authority(self):
        adr = next(contents for number, _, contents in adr_records() if number == "162")
        status = " ".join(markdown_section(adr, "Status").split())
        for requirement in (
            "Amended by ADR-175 on 2026-10-24",
            "an already-authorized setup tab may explicitly renew through separate memory-only proof",
            "within the original four-hour native session",
            "setup-only delegation",
            "ordinary browser bindings, open and renewal still grant no setup authority",
        ):
            self.assertIn(requirement, status)

    def test_accepted_memory_adr_closes_identity_and_amendment_gate(self) -> None:
        path = PROJECT_ROOT / (
            "docs/adr/decisions/memory/"
            "ADR-121-plugin-owned-memory-observation-recall-private-corpus-and-vector-space-boundary.md"
        )
        adr = path.read_text(encoding="utf-8")
        normalized_adr = " ".join(adr.split())

        self.assertEqual(adr_status(adr), "Accepted")
        self.assertEqual(
            adr_declared_amendment_targets(adr),
            {"013", "040", "064", "071", "074", "079", "081", "116", "118"},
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
            "decisions/extensions/ADR-013-plugin-activation-orchestrates-plugin-owned-migrations.md": (
                "memory.provider_database.transaction.v1",
            ),
            "decisions/surfaces/ADR-040-local-http-command-authority-and-bounded-idempotency-registry.md": (
                "kernel.plugin_settings.replace",
                "kernel.memory_revectorizations.start",
                "kernel.memory_revectorizations.cancel",
            ),
            "decisions/extensions/ADR-064-plugin-contract-vocabulary-boundary.md": (
                "plugin.settings.capability_model_options.v1",
                "plugin.settings.action.v1",
            ),
            "decisions/models/ADR-071-model-inference-capability-and-provider-boundary.md": (
                "model.embed.v1",
                "model.provider_options.v1",
            ),
            "decisions/governance/ADR-074-connection-settings-and-secret-vault-boundary.md": (
                "model target/options query",
                "ProviderInvocationContext",
            ),
            "decisions/governance/ADR-079-provider-model-scoped-invocation-authority-boundary.md": (
                "model.embed.authority_scope.v1",
                "kernel.model.embedding.response_invalid",
            ),
            "decisions/models/ADR-081-official-model-provider-runtime-boundary.md": (
                "ai.branespace.provider.openai.embedding",
                "ai.branespace.provider.ollama.embedding",
            ),
            "decisions/agents/ADR-116-distinct-bounded-agent-run-capability-and-durable-single-move-boundary.md": (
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
        path = PROJECT_ROOT / (
            "docs/adr/decisions/computer/"
            "ADR-122-plugin-owned-computer-execution-trusted-host-authority-and-resource-binding-boundary.md"
        )
        adr = path.read_text(encoding="utf-8")
        normalized_adr = " ".join(adr.split())

        self.assertEqual(adr_status(adr), "Accepted")
        self.assertEqual(adr_declared_amendment_targets(adr), {"034", "040"})
        companion_relative_path = (
            "docs/adr/companions/2026-07-22-direct-supervised-computer-execution-contract.md"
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
            "decisions/governance/ADR-034-first-local-capability-provider-invocation.md": (
                "computer.execute",
                "one-attempt execution",
            ),
            "decisions/surfaces/ADR-040-local-http-command-authority-and-bounded-idempotency-registry.md": (
                "computer.execute",
                "Dedicated Computer Execution",
                "Run-bound delegation",
            ),
        }
        for filename, identities in reciprocal_identity_checks.items():
            reciprocal = (ADR_DIRECTORY / filename).read_text(encoding="utf-8")
            for identity in identities:
                self.assertIn(identity, reciprocal, filename)

    def test_accepted_dynamic_sequential_agent_contract_is_reproducible(
        self,
    ) -> None:
        from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

        path = (
            ADR_DIRECTORY
            / "decisions/agents/ADR-123-dynamic-sequential-agent-run-memory-computer-and-run-delegation-boundary.md"
        )
        adr = path.read_text(encoding="utf-8")
        companion_relative_path = (
            "docs/adr/companions/"
            "2026-07-26-dynamic-sequential-agent-run-and-computer-delegation-contract.md"
        )
        companion = (PROJECT_ROOT / companion_relative_path).read_text(encoding="utf-8")

        self.assertIn("cancellation-authority amendment", companion)
        self.assertIn("After the delegation CAS", markdown_section(adr, "Status"))
        self.assertIn(
            "cancellation-authority amendment",
            (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8"),
        )
        self.assertEqual(adr_status(adr), "Accepted")
        self.assertEqual(
            adr_declared_amendment_targets(adr),
            {"016", "040", "116", "121", "122"},
        )
        self.assertIn(
            f"Normative companion: {companion_relative_path}",
            markdown_section(adr, "Status"),
        )
        self.assertIn(
            "Status: Accepted normative companion to ADR-123",
            companion,
        )
        self.assertIn("agent.run.sequential.trusted_host.v1", companion)
        self.assertNotIn("agent.run.sequential.model_memory_trusted_host.v1", companion)
        for identity in (
            "agent.run.request.sequential_conversation.v2",
            "agent.run.request.sequential_conversation_contextual.v3",
            "agent.run.request.sequential_conversation_contextual.v2",
            "agent.run.sequential.conversation_tools_trusted_host.v4",
            "agent.run.sequential.conversation_contextual_tools_trusted_host.v5",
            "agent.run.sequential.conversation_contextual_tools_trusted_host.v4",
            "agent.run.semantics.sequential.conversation_tools_trusted_host.v4",
            "agent.run.semantics.sequential.conversation_contextual_tools_trusted_host.v5",
            "agent.run.semantics.sequential.conversation_contextual_tools_trusted_host.v4",
            "agent.run.composition_preset.sequential_trusted_host.v4",
        ):
            with self.subTest(current_conversation_identity=identity):
                self.assertIn(identity, companion)
        for historical_digest in (
            "sha256:06c45e94ea6184ffc5fe8a48133146ce8a3e9de226927d9879bc390caab67930",
            "sha256:e0b5a8b65f430b197b6339aa15d677bee3fc652c6ff6cc4d9f239878bc71b325",
            "sha256:b9f67a21fd4dae695c1416aecab918ac528cb55bf45ac5cf8ca27da221068674",
            "sha256:61687a247881f59763a81516659c5f6718245f7c0261bc07f5b4a6c7a416ad02",
            "sha256:76715e6209aca4b6c4132f6b656fed4abe070503d18232db658e39e6bc6f5a95",
            "sha256:9f7a07d03e644194ac774cbefeeed2cd8243bdc89c659b344af050c2e3881c9d",
            "sha256:bf11d6b8a127ea292282b397fa13f9d5aaf1cd723a03860db92ec199c25798b8",
            "sha256:0c26e10f178613d8fa2fb0f187b3d33ae3246ea614e0ec6887cced530f3d2782",
            "sha256:de6d765cc45977e8eb5a8ef00baef8b9c4b8ba42115b94f00e152064d9b84afb",
        ):
            with self.subTest(historical_conversation_digest=historical_digest):
                self.assertIn(historical_digest, companion)
        self.assertIn(
            "Historical recognition is read-only",
            " ".join(companion.split()),
        )
        self.assertIn(
            "separate generic sequential/contextual v1 packages remain live and exact",
            " ".join(companion.split()),
        )
        self.assertIn(
            "A deterministic managed-default upgrade is one canonical "
            "compare-and-swap event sequence after all exact bound providers "
            "are current and ready",
            " ".join(companion.split()),
        )
        self.assertIn("memory_modes: [disabled, bound]", companion)
        self.assertIn(
            "memory_participant_correlation: disabled_zero_or_bound_exact_pair",
            companion,
        )
        self.assertIn("observation_lane_state=disabled", companion)
        self.assertIn(
            "Core semantic Move-count ceiling                                   none",
            companion,
        )
        self.assertIn(
            "agent_worker_containment: none",
            companion,
        )
        self.assertIn(
            "computer.output_to_agent_bound_model_and_local_operator.v1",
            companion,
        )
        self.assertIn("agent.run.presenter.local_web_shell.v1", companion)
        self.assertIn("agent.run.web_shell_presenter_proof.v1", companion)
        self.assertIn("`presenter_session_key` as one fresh canonical", companion)
        self.assertIn(
            "Both the presenter handoff code and later "
            "`presenter_session_key` encode their 32 CSPRNG bytes once as "
            "canonical unpadded RFC 4648 base64url",
            " ".join(companion.split()),
        )
        self.assertIn(
            "max(presenter_session.issued_at, target.issued_at)",
            companion,
        )
        self.assertIn("Raw `confirmed`, `approved`, or", adr)
        self.assertIn(
            "records terminal provenance, completes its Move, clears the active "
            "operation, and is strictly read back",
            " ".join(adr.split()),
        )
        self.assertIn(
            "only while the same callback owner and worker remain live and unfrozen",
            " ".join(adr.split()),
        )
        self.assertIn(
            "task/subtask result evaluation, semantic verification",
            " ".join(companion.split()),
        )
        self.assertIn("activity_available", companion)
        self.assertIn("emit_activity(kind, payload, /)", companion)
        self.assertIn(
            "status             {message}\n"
            "reasoning_summary  {summary}\n"
            "tool_started       {tool_name, summary}\n"
            "tool_progress      {tool_name, summary}\n"
            "tool_completed     {tool_name, summary}\n"
            "tool_failed        {tool_name, summary}",
            companion,
        )
        normalized_companion = " ".join(companion.split())
        self.assertIn(
            "`output_text_delta` is not admitted from this sequential-agent context",
            normalized_companion,
        )
        self.assertIn(
            "The complete canonical JSON activity envelope—`kind` plus "
            "`payload`—is limited to 16 KiB.",
            normalized_companion,
        )
        self.assertIn(
            "An absent observer, unavailable activity callback, interrupted stream, "
            "or throwing presentation sink is acknowledged and dropped without "
            "changing Run execution or terminal semantics.",
            normalized_companion,
        )
        self.assertIn(
            "This additive ADR-137 sideband changes no `agent.run` capability "
            "request/result package bytes or digest.",
            normalized_companion,
        )
        self.assertIn(
            "does not make the profile production-eligible",
            companion,
        )
        adr_117 = (
            ADR_DIRECTORY
            / (
                "decisions/extensions/"
                "ADR-117-versioned-capability-contract-package-and-declared-compatibility-reference-boundary.md"
            )
        ).read_text(encoding="utf-8")
        normalized_adr_117 = " ".join(adr_117.split())
        self.assertIn(
            "ADR-123 accepts one exact dynamic sequential agent profile but does "
            "not publish its ADR-117 capability-contract package.",
            normalized_adr_117,
        )
        self.assertIn(
            "Amended in place on 2026-07-31 for the exact `agent.run` provider membrane.",
            normalized_adr_117,
        )
        self.assertIn(
            "The sole accepted exception is:",
            normalized_adr_117,
        )
        self.assertIn(
            "This is one exact identity, not a general `.provider_result.*` namespace",
            normalized_adr_117,
        )
        adr_117_companion = (
            PROJECT_ROOT / "docs/adr/companions/"
            "2026-07-11-capability-contract-package-and-declared-compatibility-reference-boundary.md"
        ).read_text(encoding="utf-8")
        normalized_adr_117_companion = " ".join(adr_117_companion.split())
        self.assertIn(
            "This exception matches by all three exact values.",
            normalized_adr_117_companion,
        )
        self.assertIn(
            "The schema and package digest protocols do not gain a provider-result "
            "role or a new envelope field.",
            normalized_adr_117_companion,
        )
        self.assertIn(
            "ADR-117 was amended in place on 2026-07-31 to admit the exact "
            "`agent.run.provider_result.v1` provider return",
            " ".join(adr.split()),
        )
        decision_register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        self.assertIn(
            "It creates no general provider-result namespace and the amendment itself "
            "publishes no package or digest.",
            " ".join(decision_register.split()),
        )
        for digest in (
            "sha256:fd5db7a7677f9583533356b0f91fb7523ab7894408b7a91b1859aa3bc8664a30",
            "sha256:b02da89f694c594b3849398eb1e2f42baa95e9e7f3b629cb3bb7cf419bb7672e",
            "sha256:90b957e4e57683ab7a47983d34e295988913642f4e01d333a5acc19c6ad28d70",
            "sha256:883ffc246d1113340401a1b9c247f646a09d92690706aeab518eb538b6d02bf6",
        ):
            with self.subTest(agent_run_package_digest=digest):
                self.assertIn(digest, adr_117)
                self.assertIn(digest, adr_117_companion)
                self.assertIn(digest, companion)
        self.assertIn(
            "The field is mandatory even when null; the host never chooses a "
            "most-recent or sole live session implicitly.",
            " ".join(companion.split()),
        )
        self.assertIn("`Branespace-Presenter-Session-Id`", companion)
        self.assertIn(
            "No two entries may share it; `predicate_ordinal`, "
            "`approval_requirement`, and shell metadata do not distinguish",
            " ".join(companion.split()),
        )
        self.assertIn(
            "`scope.allowance_total - delegation.allowance_reserved`",
            companion,
        )
        self.assertIn(
            "emits neither a success DTO nor a callback-error frame",
            " ".join(companion.split()),
        )

        plan_vector_match = re.search(
            r"### Fixed controlling-TTY vector.*?"
            r"The exact canonical plan bytes are:\n\n```json\n"
            r"(?P<bytes>\{.*?\})\n```",
            companion,
            re.DOTALL,
        )
        self.assertIsNotNone(plan_vector_match)
        plan_vector_bytes = plan_vector_match.group("bytes")
        self.assertEqual(
            canonical_json_bytes(json.loads(plan_vector_bytes)).decode("utf-8"),
            plan_vector_bytes,
        )
        plan_mac = hmac.new(
            bytes(range(32)),
            plan_vector_bytes.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        self.assertEqual(
            plan_mac,
            "785152fd64bebc85c713c969a339f95c64dda4d946df8c5a68b714b7c6edb367",
        )
        self.assertIn("approval phrase  run 785152fd64bebc85", companion)

        operation_vector_match = re.search(
            r"### Fixed per-operation request vector.*?"
            r"the exact canonical operation-request bytes are:\n\n```json\n"
            r"(?P<bytes>\{.*?\})\n```",
            companion,
            re.DOTALL,
        )
        self.assertIsNotNone(operation_vector_match)
        operation_vector_bytes = operation_vector_match.group("bytes")
        self.assertEqual(
            canonical_json_bytes(json.loads(operation_vector_bytes)).decode("utf-8"),
            operation_vector_bytes,
        )
        operation_mac = hmac.new(
            bytes(range(32)),
            operation_vector_bytes.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        self.assertEqual(
            operation_mac,
            "df190e330bdad63d8db1585bc4eb8927de01793d848e9c06e92f399d608dea2c",
        )

        approval_plan_vector_match = re.search(
            r"### Fixed per-operation approval-plan vector.*?"
            r"operation-approval-plan bytes are:\n\n```json\n"
            r"(?P<bytes>\{.*?\})\n```",
            companion,
            re.DOTALL,
        )
        self.assertIsNotNone(approval_plan_vector_match)
        approval_plan_vector_bytes = approval_plan_vector_match.group("bytes")
        self.assertEqual(
            canonical_json_bytes(json.loads(approval_plan_vector_bytes)).decode("utf-8"),
            approval_plan_vector_bytes,
        )
        approval_plan_envelope = json.loads(approval_plan_vector_bytes)
        self.assertEqual(
            set(approval_plan_envelope),
            {
                "canonical_json_protocol",
                "digest_protocol",
                "operation_approval_plan",
            },
        )
        approval_plan = approval_plan_envelope["operation_approval_plan"]
        self.assertEqual(approval_plan["expected_delegation_revision"], 1)
        self.assertEqual(approval_plan["prospective_allowance_ordinal"], 1)
        self.assertIsNotNone(approval_plan["presenter_session_id"])
        approval_plan_mac = hmac.new(
            bytes(range(32)),
            approval_plan_vector_bytes.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        self.assertEqual(
            approval_plan_mac,
            "44d7a34603ab9fb4e824a9bde4b5051e0238a2e56526f0272199b07df623d509",
        )
        self.assertIn("fingerprint               44d7a34603ab9fb4", companion)

        reciprocal_checks = {
            "016": "exclusive-import rule",
            "040": "trusted Web Shell approval ceremonies",
            "116": "zero or more just-in-time Moves",
            "121": "`memory_mode=disabled`",
            "122": "durable terminalization of each known validated response",
        }
        for number, required_text in reciprocal_checks.items():
            reciprocal_path = next(path for current, path, _ in adr_records() if current == number)
            reciprocal = reciprocal_path.read_text(encoding="utf-8")
            self.assertIn("Amended by ADR-123 on 2026-07-26", reciprocal)
            self.assertIn(required_text, " ".join(reciprocal.split()))

    def test_accepted_information_construction_flow_boundary_is_closed(self) -> None:
        path = (
            PROJECT_ROOT
            / "docs/adr/decisions/construction/ADR-124-authorized-information-construction-flow-boundary.md"
        )
        adr = path.read_text(encoding="utf-8")
        normalized_adr = " ".join(adr.split())

        self.assertEqual(adr_status(adr), "Accepted")
        self.assertEqual(adr_declared_amendment_targets(adr), {"004", "034", "123"})
        self.assertNotIn("Normative companion:", markdown_section(adr, "Status"))
        self.assertNotIn("test.flow.", adr)
        self.assertLessEqual(len(adr.splitlines()), 300)

        required_clauses = (
            "one bounded, synchronous, operation-scoped, one-shot custody",
            "host-sealed linear operator stack over immutable candidate generations",
            "`linear operator stack` is explanatory only",
            "Operation-specific contracts own the source, port, subject, and sink meanings.",
            "V1 profiles resolve a closed, exact participant set and total order.",
            "Core must not invent a caller plugin id",
            "Revealing Xi to an operator is itself disclosure",
            "Every stage binding includes the exact provider id",
            "There is no automatic retry, provider fallback, participant substitution",
            "A deliberately sealed zero-stage plan may pass X0 through the mandatory gate",
            "Only an allow verdict creates an approved release bound to the exact plan",
            "Before any effect, the sink revalidates authority and atomically claims",
            "Any second or concurrent claim is rejected, including at the same destination",
            "A transformed generation cannot retain the source-response identity.",
            "`kernel/services` owns deterministic plan validation",
            "This ADR adds no generic flow-port or operator manifest family.",
            "deferral reserves no operation-specific subject or port vocabulary to Core",
            "the kernel still owns only the small universal flow grammar",
            "contract-authoring escape hatch, not an untyped runtime one",
            "not a brane, event, artifact version, public response, or canonical fact",
            "This does not contain plugin-authored logging or interpreter finalization",
            "`containment=none`",
        )
        for clause in required_clauses:
            with self.subTest(clause=clause):
                self.assertIn(clause, normalized_adr)

        reciprocal_checks = {
            "004": "immutable candidate generations",
            "034": "dedicated host-initiated, plan-sealed construction-stage path",
            "123": "first live CLI/HTTP disclosure boundary only",
        }
        for number, required_text in reciprocal_checks.items():
            reciprocal_path = next(path for current, path, _ in adr_records() if current == number)
            reciprocal = reciprocal_path.read_text(encoding="utf-8")
            self.assertIn("Amended by ADR-124 on 2026-08-14", reciprocal)
            self.assertIn(required_text, " ".join(reciprocal.split()))

    def test_accepted_sequential_agent_response_construction_boundary_is_closed(self) -> None:
        from tests.support.architecture.adr125_acceptance import assert_adr125_acceptance

        assert_adr125_acceptance(self)


if __name__ == "__main__":
    unittest.main()
