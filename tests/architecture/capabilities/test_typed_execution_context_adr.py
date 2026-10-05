"""The generic execution amendment preserves authority and old tool contracts."""

import json
import re
import unittest

from tests.support.architecture.adr_corpus import (
    ADR_DIRECTORY,
    adr_declared_amendment_targets,
    adr_status,
    markdown_section,
)


class TypedExecutionContextAdrTests(unittest.TestCase):
    def setUp(self):
        self.owner = next(ADR_DIRECTORY.rglob("ADR-159-*.md")).read_text()
        companion = (
            ADR_DIRECTORY / "companions/2026-09-06-profile-bound-agent-tools-v1-contract.md"
        ).read_text()
        self.amendment = companion.split(
            "### Generic typed execution context (amended 2026-09-27)", 1
        )[1].split("### Explicit Response-Construction Selection", 1)[0]
        self.text = " ".join(self.amendment.split())

    def test_bounded_existing_owner_has_reciprocal_record_amendments(self):
        self.assertEqual(adr_status(self.owner), "Accepted")
        self.assertLess(len(self.owner.splitlines()), 450)
        self.assertTrue({"150", "154"} <= adr_declared_amendment_targets(self.owner))
        self.assertEqual(self.owner.count("Normative companion:"), 1)
        for number in (150, 154):
            record = next(ADR_DIRECTORY.rglob(f"ADR-{number}-*.md")).read_text()
            self.assertEqual(adr_status(record), "Accepted")
            self.assertIn("Amended by ADR-159 on 2026-09-27", markdown_section(record, "Status"))
        self.assertIn(
            "2026-09-27 generic execution-context amendment",
            (ADR_DIRECTORY / "README.md").read_text(),
        )

    def test_generic_descriptor_and_context_have_no_business_service_requirement(self):
        descriptor = json.loads(re.search(r"```json\n(.*?)\n```", self.amendment, re.S)[1])
        self.assertEqual(
            descriptor,
            {
                "schema_id": "agent.tool.execution_context.v1",
                "schema_version": 1,
                "host_services": [],
            },
        )
        for phrase in (
            "Arbitrary plugin-defined request and response schemas",
            "zero to eight distinct versioned `service_id` values",
            "`AgentToolExecutionContextV1`",
            "`invoke(service_id, payload)` and `complete(receipt)`",
            "An empty service list supports arbitrary declared local effects",
            "Old v1 records, validators, digest preimages and historical grants are unchanged",
            "Direct typed static-secret access remains excluded",
        ):
            self.assertIn(phrase, self.text)

    def test_remembered_typed_consent_preserves_mcp_and_conversation_authority(self):
        from branespace.kernel.domain.tools.agent.authority.approvals import (
            TYPED_TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID,
        )
        from branespace.kernel.domain.tools.agent.authority.remembered_approvals import (
            TYPED_REMEMBERED_TOOL_APPROVAL_SCHEMA,
        )

        companion = (
            ADR_DIRECTORY / "companions/2026-09-06-profile-bound-agent-tools-v1-contract.md"
        ).read_text()
        text = " ".join(
            companion.split("#### Explicit remembered typed-tool consent", 1)[1]
            .split("The plan envelope", 1)[0]
            .split()
        )
        for identity in (
            TYPED_REMEMBERED_TOOL_APPROVAL_SCHEMA,
            "agent.tool.typed_remembered_identity.v1",
            TYPED_TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID,
        ):
            self.assertIn(identity, text)
        for phrase in (
            "a validated saved binding v2",
            "`source_class=typed_capability`",
            "`authentication_class=none`",
            "`agent.tool.execution.authority_scope.v1`",
            "never offers or accepts typed Profile-wide consent",
            "do not widen the existing MCP record validator",
            "future validated arguments may include updates or deletions",
            "host rejects an unsupported scope before recording approval",
            "Only the matching typed consent variant may authorize it",
            "checked again at creation and atomic invocation reservation",
            "uncertain effect into success, failure or replay authority",
        ):
            self.assertIn(phrase, text)
        register = (ADR_DIRECTORY / "README.md").read_text()
        self.assertIn("owner-approved 2026-09-28 amendment", register)
        self.assertIn("2026-09-28", markdown_section(self.owner, "Status"))

    def test_receipt_lifetime_and_uncertainty_are_independent_of_business_result(self):
        for phrase in (
            "The Engine remains caller and grant holder",
            "never early durable settlement",
            "Duplicate completion and subsequent `invoke` reject",
            "unknown dominates confirmed, which dominates no effect",
            "effect becomes a failed confirmed-effect observation with `recovery=stop`",
            "it cannot silently become a successful receipt",
            "callback exception (including after `complete`)",
            "It never defaults to `no_effect`",
            "cannot recreate the context after restart",
            "as a failed `response_invalid`, confirmed-effect, `recovery=stop` observation",
            "Mere optional connection declarations do not classify a secretless local tool as remote",
            "A read-only tool cannot acquire a mutation service allowance",
        ):
            self.assertIn(phrase, self.text)

    def test_record_adapter_retains_same_plugin_and_existing_command_ownership(self):
        self.assertIn("ordinary settings saves do not create a new local dataset", self.text)
        self.assertIn("no binding, leaf or grant is rewritten", self.text)
        for phrase in (
            "`domain.records.service.v1` is one host-composed adapter",
            "`branespace.plugin_api.runtime.domain_records.service_v1` exports only",
            "at most 32 distinct types declared by the exact provider plugin",
            "There are no wildcards or caller-selected plugin/authority coordinates",
            "existing ADR-150/154 commands rather than direct storage",
            "The host chooses the actor, Engine caller, origin and fresh action UUID",
            "Host-private effect evidence is retained independently of plugin catches or replies",
            "Ordinary trusted CRUD callers retain their existing defaults and semantics",
        ):
            self.assertIn(phrase, self.text)
