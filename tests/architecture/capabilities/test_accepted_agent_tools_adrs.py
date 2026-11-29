from __future__ import annotations

import base64
import hashlib
import inspect
import json
import re
import unittest
from dataclasses import MISSING, fields

from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunFunctionToolPresetDocument,
)
from branespace.kernel.domain.capabilities.contract_declarations import (
    parse_capability_contract_packages,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_manifests import (
    capability_contract_digest,
    capability_contract_schema_digest,
    capability_semantic_profile_digest,
)
from tests.contract.tools.agent.test_binding_authority import (
    SavedToolBinding,
    SavedToolBindingSet,
    typed_binding_payload,
)
from tests.contract.tools.agent.test_run_approvals import approval_payload, leaf_requirement
from tests.support.architecture.adr_corpus import ADR_DIRECTORY, adr_status
from tools.repository.repository_paths import REPOSITORY_ROOT

COMPANIONS = {
    159: "2026-09-06-profile-bound-agent-tools-v1-contract.md",
    160: "2026-09-06-oauth-authorization-v1-contract.md",
}


def companion(number: int) -> str:
    return (ADR_DIRECTORY / "companions" / COMPANIONS[number]).read_text(encoding="utf-8")


def json_section(number: int, heading: str):
    section = companion(number).split(f"## {heading}\n", 1)[1].split("\n## ", 1)[0]
    return json.loads(re.search(r"```json\n(.*?)\n```", section, re.DOTALL).group(1))


class AcceptedAgentToolsAdrTests(unittest.TestCase):
    def test_reviewed_model_compatibility_has_one_exact_operator_reservation(self):
        for number in (131, 148, 159):
            (path,) = (ADR_DIRECTORY / "decisions").rglob(f"ADR-{number}-*.md")
            self.assertIn("2026-11-30", path.read_text())
        contract = " ".join(companion(159).split())
        for required in (
            "operator may instead review one exact model",
            "Core consumes the operation ID before provider preparation or inference",
            "Only a supported receipt for the current scope may be selected",
            "Core never executes the proposed function",
        ):
            self.assertIn(required, contract)

    def test_request_scoped_web_consent_is_bounded_in_both_contracts(self):
        for filename, phrases in (
            (
                "2026-07-26-dynamic-sequential-agent-run-and-computer-delegation-contract.md",
                (
                    "request-scoped decision signs a distinct computer target kind",
                    "executable, argument vector and working directory must match",
                    "computer_folder_for_request",
                    "O_DIRECTORY | O_NOFOLLOW",
                ),
            ),
            (
                COMPANIONS[159],
                (
                    "same Job, Run, worker generation, presenter, binding, tool identity and model recipient",
                    "A new turn, Run or presenter does not acquire a prior request's consent",
                    "request_connection",
                    "agent.run.computer_artifact_folder_read_approval.v1",
                ),
            ),
        ):
            contract = " ".join((ADR_DIRECTORY / "companions" / filename).read_text().split())
            for phrase in phrases:
                self.assertIn(phrase, contract)

    def test_result_disclosure_does_not_renew_remote_invocation_readiness(self):
        text = " ".join(companion(159).split())
        for phrase in (
            "catalog readiness expiry alone does not invalidate result disclosure",
            "permanent later catalog-mismatch quarantine",
            "never selects a newer readiness witness",
            "an unknown operation supplies no result",
            "New preparation keeps its catalog readiness limits",
            "A new invocation inside an admitted Run keeps that Run's original finite lifetime",
        ):
            self.assertIn(phrase, text)
        self.assertIn(
            "2026-09-26 result-release clarification", (ADR_DIRECTORY / "README.md").read_text()
        )

    def test_prepared_configuration_amendment_retains_live_authority_boundaries(self):
        for number in (16, 71, 118, 148, 159):
            text = next(ADR_DIRECTORY.rglob(f"ADR-{number:03}-*.md")).read_text()
            self.assertEqual(adr_status(text), "Accepted")
            self.assertIn("2026-09-15", text)
        section = (
            companion(159)
            .split("The 2026-09-15 amendment", 1)[1]
            .split("Remote MCP currentness", 1)[0]
        )
        for phrase in (
            "Ordinary Turn, Run and Move events do not invalidate configuration",
            "database replacement invalidate retained evidence",
            "new code loading and worker launch still validate the exact pinned bytes",
            "current exact grant records must still match those facts",
        ):
            self.assertIn(phrase, " ".join(section.split()))

    def test_original_shell_initiation_delegates_no_additional_effect_authority(self):
        amendment = "2026-09-14 no-additional-effect initiation amendment"
        for number in (123, 147, 159):
            text = next(ADR_DIRECTORY.rglob(f"ADR-{number}-*.md")).read_text()
            self.assertEqual(adr_status(text), "Accepted")
            self.assertIn(amendment, " ".join(text.split()))
        self.assertIn(amendment, " ".join((ADR_DIRECTORY / "README.md").read_text().split()))
        section = (
            companion(159)
            .split(
                "#### Web initiation without additional effect delegation (amended 2026-09-14)", 1
            )[1]
            .split("The additive `sequential_function_tools_delegated_trusted_host.v1`", 1)[0]
        )
        text = " ".join(section.split())
        for phrase in (
            "already accepted Core-owned trusted Shell Send",
            "Direct CLI/HTTP initial endpoints retain their explicit ceremony",
            "exact original `sequential_function_tools_trusted_host.v1` initial variant",
            "nonempty computer predicate set",
            "`operation_approval_class=per_operation`",
            "no `function_tool_delegations` or `response_construction` field",
            "including an explicitly empty construction selection",
            "No role may be omitted to become eligible",
            "creates no remembered consent or fabricated new human proof",
            "both challenge/catalog deadlines",
            "atomic Job/Run/turn binding, strict readback and worker-launch order",
            "Ambiguity is not retried",
            "Ordinary grants never imply argument consent",
            "settings writes, prior approval and elapsed time never initiate a new Run",
        ):
            self.assertIn(phrase, text)
        security = " ".join((REPOSITORY_ROOT / ".github/SECURITY.md").read_text().split())
        self.assertIn("This grants or remembers no effect consent", security)
        self.assertIn("an expired or uncertain attempt is never replayed", security)

    def test_stable_context_amendment_excludes_only_mount_handles_without_reusing_v3(self):
        paths = (
            "README.md",
            "decisions/agents/ADR-159-profile-bound-agent-tools-and-resilient-invocation-boundary.md",
            "decisions/computer/ADR-163-restart-stable-computer-selection-for-durable-agent-profiles-boundary.md",
        )
        for path in paths:
            self.assertIn("2026-09-13 stable-context amendment", (ADR_DIRECTORY / path).read_text())
        section = companion(159).split("### Restart-stable function-tool context disclosure", 1)[1]
        section = section.split("Each selected tool also requires one", 1)[0]
        blocks = re.findall(r"```(json|text)\n(.*?)\n```", section, re.DOTALL)
        self.assertEqual(
            json.loads(blocks[0][1]),
            {
                "canonical_json_protocol": "branespace.canonical_json.v1",
                "digest_protocol": "agent.run.function_tool_disclosure_binding.v1",
                "binding": {},
            },
        )
        self.assertEqual(
            blocks[1][1].splitlines(),
            [
                "host_generation_id",
                "computer_binding.host_generation_id",
                "computer_binding.resource_reference",
            ],
        )
        text = " ".join(section.split())
        for phrase in (
            "`agent.run.conversation_context_egress_authority_scope.v4`",
            "`agent_run_disclosure_binding_v1_digest`",
            "removed after validation",
            "A v3 grant never satisfies v4",
            "Existing v3 validation, digest derivation and recorded grant bytes remain unchanged",
            "the user explicitly grants v4 once through existing exact review",
            "No public capability package, plugin ABI, worker schema",
        ):
            self.assertIn(phrase, text)

    def test_saved_connection_projection_is_historical_metadata_not_a_catalog_handle(self):
        text = " ".join(companion(159).split())
        for phrase in (
            "nullable `connection_id` from its original canonical observed-operation lineage",
            "matches its source, client, connection and catalog commitments to the saved binding",
            "Historical inspection does not require current catalog readiness",
            "Missing, inconsistent or corrupt lineage leaves `connection_id` unavailable",
            "`catalog_operation_id` remains null, even when `connection_id` is present",
            "neither this historical coordinate nor a saved summary is a live options handle",
        ):
            self.assertIn(phrase, text)

    def test_catalog_preflight_amendment_is_user_triggered_and_uses_existing_authority(self):
        adr = next(ADR_DIRECTORY.rglob("ADR-159-*.md")).read_text()
        spine = (ADR_DIRECTORY / "README.md").read_text()
        for text in (adr, spine, companion(159)):
            self.assertIn("2026-09-13 preflight amendment", text)
        text = " ".join(companion(159).split())
        for phrase in (
            "before a user-requested new Run or an explicit Review current permissions action",
            "already active exact grant",
            "the admitted observation has at most 60,000 milliseconds remaining",
            "changes neither the canonical 300,000-millisecond observation interval",
            "at most one new discovery for each distinct selected source/client/connection",
            "not a network effect inside its read-only GET",
            "Page loading, timers and ordinary read-only inspection perform no discovery",
            "pending or unknown discovery prevents another dispatch",
            "stops the current preparation attempt and is never retried automatically",
            "without treating the uncertain POST result as success",
            "Neither path renews an unadmitted preparation or an admitted Run's original deadline",
            "remote_catalog_review_expired_after_refresh",
            "successful settled OAuth renewal and review expiry before catalog reservation",
            "Selection revision, grant revision, authority schema and authority digest",
            "original preparation cutoff is unchanged",
            "A second conflict, lost response, unknown operation or ordinary unavailable response",
            "performs no approval or effect by opening its setup",
        ):
            self.assertIn(phrase, text)

    def test_catalog_readiness_amendment_keeps_saved_identity_and_prepared_deadlines(self):
        adr = next(ADR_DIRECTORY.rglob("ADR-159-*.md")).read_text()
        self.assertIn("Amended 2026-09-13", adr)
        self.assertIn("2026-09-13 readiness amendment", (ADR_DIRECTORY / "README.md").read_text())
        text = " ".join(companion(159).split())
        for phrase in (
            "neither that revision nor any saved binding bytes are rewritten",
            "entire operation lineage, projections and conditional response-admission metadata validate",
            "permanently invalidates the original selection even if a subsequent observation changes back",
            "An unadmitted prepared tool retains this exact readiness event revision and cutoff",
            "new discovery requires its exact active grant",
            "Ordinary read-only inspection performs no network work",
        ):
            self.assertIn(phrase, text)

    def test_catalog_terminal_rejection_amendment_retains_uncertain_and_reflection_fences(self):
        amendment = "2026-09-11 catalog terminal-rejection amendment"
        for path in (
            "README.md",
            "decisions/agents/ADR-159-profile-bound-agent-tools-and-resilient-invocation-boundary.md",
        ):
            self.assertIn(amendment, (ADR_DIRECTORY / path).read_text())
        source = (
            ADR_DIRECTORY
            / "decisions/governance/ADR-160-oauth-connection-authorization-and-reauthorization-lifecycle-boundary.md"
        ).read_text()
        self.assertIn("## Status\n\nAccepted", source)
        self.assertIn("closes its context before recording", source)
        text = (
            companion(160)
            .split("## Frozen OAuth MCP recipient and resource-use projections", 1)[1]
            .split("### Direct typed capability", 1)[0]
        )
        self.assertIn(amendment, text)
        self.assertIn("no terminal fact remains held", text)
        self.assertIn("`credential_reflection_blocked`", text)
        self.assertIn("No retry or refresh occurs merely because rejection is recorded", text)

    def test_conversation_construction_matches_its_exact_consented_host_roles(self):
        from branespace.kernel.domain.tools.agent.authority.response_construction import (
            construction_display,
            validate_construction_display,
        )

        section = companion(159).split("### Explicit conversation response construction", 1)[1]
        preimage = json.loads(re.search(r"```json\n(.*?)\n```", section, re.DOTALL).group(1))
        display = construction_display(
            selection={
                "schema_id": "agent.run.sequential.response_construction_selection.v1",
                "schema_version": 1,
                "operator_provider_ids": [],
            },
            stages=[],
        )
        self.assertEqual(
            display["host_role_revision"],
            "sha256:" + hashlib.sha256(canonical_json_bytes(preimage)).hexdigest(),
        )
        for field in (
            "source_adapter_id",
            "construction_port_id",
            "gate_id",
            "sink_adapter_id",
            "disclosure_schema_id",
        ):
            self.assertIn(display[field], preimage["roles"])
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_construction_display({**display, field: "substituted.v1"})
        with self.assertRaises(ValueError):
            validate_construction_display({**display, "host_role_revision": "sha256:" + "0" * 64})

    def test_remembered_mcp_consent_amendment_closes_record_and_authenticated_scope(self):
        from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_proof import (
            TOOL_REMEMBERED_PRESENTER_PROOF_SCHEMA_ID,
        )
        from branespace.kernel.domain.tools.agent.authority.remembered_approvals import (
            _FIELDS,
            REMEMBERED_TOOL_APPROVAL_SCHEMA,
        )

        text = (
            companion(159)
            .split("#### Explicit remembered MCP consent", 1)[1]
            .split("The plan envelope", 1)[0]
        )
        for name in _FIELDS:
            self.assertIn("`" + name + "`", text)
        self.assertIn(REMEMBERED_TOOL_APPROVAL_SCHEMA, text)
        self.assertIn(TOOL_REMEMBERED_PRESENTER_PROOF_SCHEMA_ID, text)
        self.assertIn("`conversation | profile`", text)
        self.assertIn("preserves\nearlier effect evidence", text)
        self.assertIn("owner-approved amendment", (ADR_DIRECTORY / "README.md").read_text())

    def test_authorization_replay_events_retain_the_metadata_they_introduce(self):
        text = companion(160)
        for kind, record_name, digest_name in (
            ("client_registration.published", "registration_record", "record_digest"),
            ("operation.reserved", "operation_record", "record_digest"),
            ("approval.transitioned", "approval_record", "record_digest"),
            ("credential_candidate.validated", "validation_fact", "validation_fact_digest"),
            ("binding.published", "binding_record", "binding_digest"),
            ("credential_pointer.published", "pointer_record", "pointer_digest"),
            ("effect.traced", "trace_record", "trace_record_digest"),
        ):
            row = next(line for line in text.splitlines() if line.startswith(f"| {kind} |"))
            fields = row.split("|")[2].strip().split(", ")
            self.assertIn(record_name, fields)
            self.assertIn(digest_name, fields)
        self.assertIn("require every\nrepeated event coordinate to equal", text)
        self.assertIn("digest-only event", text)
        self.assertIn("replay-record clarification", (ADR_DIRECTORY / "README.md").read_text())
        from branespace.kernel.domain.external_authorizations.registrations import (
            ExternalRegistrationSlot,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
            OAuthClientRegistration,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.registration_events import (
            REGISTRATION_PUBLISHED_EVENT,
            REGISTRATION_RETIRED_EVENT,
            publication_event,
            replay_registration_event,
            retirement_event,
        )
        from tests.contract.authorization.registrations.test_client_registrations import (
            registration_payload,
        )

        saved = OAuthClientRegistration(registration_payload())
        slot = ExternalRegistrationSlot(saved.payload["slot_digest"])
        published = publication_event(slot, saved)
        current, _ = replay_registration_event(slot, REGISTRATION_PUBLISHED_EVENT, published)
        for kind, payload in (
            (REGISTRATION_PUBLISHED_EVENT, published),
            (REGISTRATION_RETIRED_EVENT, retirement_event(current)),
        ):
            suffix = kind.removeprefix("kernel.connection_authorization.oauth.")
            row = next(line for line in text.splitlines() if line.startswith(f"| {suffix} |"))
            fields = set(row.split("|")[2].strip().split(", "))
            self.assertEqual(
                set(payload) - {"schema_version", "subject_id", "revision", "expected_revision"},
                fields,
            )
        for path in (REPOSITORY_ROOT / "branespace/kernel/domain/external_authorizations").glob(
            "*.py"
        ):
            self.assertNotRegex(path.read_text(), r"(?i)\b(?:oauth|pkce|browser|endpoint|token)\b")

        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.approval_events import (
            APPROVAL_EVENT_FIELDS,
            APPROVAL_TRANSITIONED_EVENT,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
            OPERATION_EVENT_FIELDS,
        )

        for kind, inventory in dict(
            OPERATION_EVENT_FIELDS,
            **{
                APPROVAL_TRANSITIONED_EVENT: APPROVAL_EVENT_FIELDS,
            },
        ).items():
            suffix = kind.removeprefix("kernel.connection_authorization.oauth.")
            row = next(line for line in text.splitlines() if line.startswith(f"| {suffix} |"))
            self.assertEqual(
                inventory - {"schema_version", "subject_id", "revision", "expected_revision"},
                set(row.split("|")[2].strip().split(", ")),
            )
        for phrase in (
            "discovery-ceremony clarification",
            "Connections are not fabricated as branes",
            "uncertain commit or\nreadback supplies no dispatch",
        ):
            self.assertIn(phrase, text)

    def test_static_recipient_review_is_a_distinct_closed_signed_decision(self):
        from branespace.app.services.governance.local_access.web_shell_presenter.recipient_proof import (
            _FIELDS,
            STATIC_MCP_RECIPIENT_PROOF_SCHEMA_ID,
        )

        text = (
            companion(159)
            .split("### Exact Web recipient review", 1)[1]
            .split("### Record and event custody", 1)[0]
        )
        self.assertIn(STATIC_MCP_RECIPIENT_PROOF_SCHEMA_ID, text)
        self.assertEqual(len(_FIELDS), 16)
        for field in _FIELDS:
            self.assertIn("`" + field + "`", text)
        for invariant in (
            "60 seconds",
            "4,096 decision limit",
            "never reenters the presenter registry",
            "no circular preimage",
        ):
            self.assertIn(invariant, text)

    def test_static_recipient_acceptance_and_fence_match_the_exact_companion(self):
        from branespace.kernel.domain.tools.remote.recipient_acceptance import (
            RECIPIENT_ACCEPTANCE_EVENTS,
            RECIPIENT_ACCEPTANCE_RELATION,
            STATIC_MCP_RECIPIENT_SCHEMA_ID,
            recipient_invalidated_event,
        )
        from tests.contract.tools.remote.test_recipient_acceptance import accepted, recipient_record

        record = recipient_record()
        text = companion(159)
        self.assertEqual(
            sorted(record.payload),
            sorted(json_section(159, "Frozen static MCP recipient acceptance")),
        )
        for kind, payload in zip(
            RECIPIENT_ACCEPTANCE_EVENTS,
            (accepted(None, record), recipient_invalidated_event(record)),
            strict=True,
        ):
            row = next(line for line in text.splitlines() if line.startswith(f"| {kind} |"))
            for name in set(payload) - {"schema_version", "revision"}:
                self.assertIn(name, row)
        self.assertIn(STATIC_MCP_RECIPIENT_SCHEMA_ID, text)
        self.assertIn(RECIPIENT_ACCEPTANCE_RELATION, text)
        self.assertIn("proof creation and catalog scope derivation have no circular preimage", text)
        self.assertIn("static-recipient clarification", (ADR_DIRECTORY / "README.md").read_text())

    def test_bearer_guard_and_static_response_commitments_match_the_exact_companion(self):
        from branespace.app.services.governance.secrets.mcp_bearer_response import (
            MCP_BEARER_ADMISSION_PROTOCOL,
            McpBearerResponseCustody,
        )
        from branespace.kernel.domain.governance.credential_response_policy import (
            BEARER_RESPONSE_GUARD_DIGEST,
        )
        from branespace.kernel.domain.substrate.secrets import SecretValue
        from branespace.kernel.domain.tools.agent.values.json_values import tool_value_digest

        preimage = json_section(160, "Frozen bearer guard commitment")
        self.assertEqual(
            "sha256:" + hashlib.sha256(canonical_json_bytes(preimage)).hexdigest(),
            BEARER_RESPONSE_GUARD_DIGEST,
        )
        digest = "sha256:" + "1" * 64
        value = {
            "operation_id": "7db2d3e4-aaaa-4abc-9def-123456789012",
            "source_binding_digest": digest,
            "recipient_confidentiality_acceptance_digest": digest,
            "bearer_response_guard_digest": BEARER_RESPONSE_GUARD_DIGEST,
            "dispatch_fence_digest": digest,
            "credential_revision": None,
            "raw_response_digest": "sha256:" + hashlib.sha256(b"raw").hexdigest(),
            "normalized_response_digest": "sha256:" + hashlib.sha256(b"normalized").hexdigest(),
        }
        self.assertEqual(
            sorted(value), sorted(json_section(160, "Frozen static MCP bearer admission"))
        )
        custody = McpBearerResponseCustody(
            operation_id=value["operation_id"],
            source_binding_digest=digest,
            recipient_acceptance_digest=digest,
            dispatch_fence_digest=digest,
            normalized_limit=128,
            require_current=lambda: None,
            read_bearer=lambda: SecretValue("fictional-bounded-credential"),
            invalidate_recipient=lambda: None,
        )
        self.addCleanup(custody.close)
        custody.release_static_bearer("bearer_token")
        raw = custody.admit_raw(b"raw")
        self.assertEqual(
            custody.admit_normalized(b"normalized", raw_admission=raw),
            tool_value_digest(MCP_BEARER_ADMISSION_PROTOCOL, value),
        )
        self.assertIn(MCP_BEARER_ADMISSION_PROTOCOL, companion(160))
        self.assertIn("bearer-admission clarification", (ADR_DIRECTORY / "README.md").read_text())

    def test_public_tool_presenter_descriptor_matches_the_exact_companion(self):
        from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_sessions import (
            TOOL_OPERATION_SESSION_KEY_PROTOCOL,
            TOOL_OPERATION_SESSION_SCHEMA_ID,
        )
        from branespace.surfaces.http.features.agents.agent_sessions.function_tool_schemas import (
            FunctionToolPresenterSession,
        )

        self.assertEqual(
            sorted(FunctionToolPresenterSession.model_fields),
            json_section(159, "Frozen tool presenter session derivation"),
        )
        self.assertNotIn("presenter_session_key", FunctionToolPresenterSession.model_fields)
        text = companion(159)
        self.assertIn(TOOL_OPERATION_SESSION_SCHEMA_ID, text)
        self.assertIn(TOOL_OPERATION_SESSION_KEY_PROTOCOL, text)
        self.assertIn("child_key = HMAC-SHA-256(parent_key, info || 0x01)", text)
        self.assertIn("presenter-key clarification", (ADR_DIRECTORY / "README.md").read_text())

    def test_saved_gateway_choice_matches_its_exact_companion_and_preserves_source_identity(self):
        from branespace.kernel.domain.tools.remote.client_selections import (
            REMOTE_CLIENT_SELECTION_EVENTS,
            REMOTE_CLIENT_SELECTION_RELATION,
            SavedRemoteClientSelection,
            remote_client_selection_event,
        )
        from tests.contract.tools.remote.test_client_selections import selection_record

        selected = selection_record()
        self.assertEqual(
            sorted(selected.payload),
            sorted(json_section(159, "Frozen saved remote client selection")),
        )
        cleared = SavedRemoteClientSelection(dict(selected.payload, state="cleared", revision=2))
        text = companion(159)
        for prior, record in ((None, selected), (selected, cleared)):
            kind, payload = remote_client_selection_event(prior, record)
            self.assertIn(kind, REMOTE_CLIENT_SELECTION_EVENTS)
            row = next(line for line in text.splitlines() if line.startswith(f"| {kind} |"))
            for name in set(payload) - {"schema_version", "revision"}:
                self.assertIn(name, row)
        self.assertIn(REMOTE_CLIENT_SELECTION_RELATION, text)
        self.assertIn("clear/reselect cannot revive old custody", text)
        self.assertIn("a fresh, exact option", text)
        self.assertIn("gateway-selection clarification", (ADR_DIRECTORY / "README.md").read_text())

    def test_initial_turn_run_binding_matches_its_exact_companion(self) -> None:
        from branespace.kernel.domain.tools.agent.authority.initial_consent import (
            FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
            validate_function_tool_turn_run_bound,
        )
        from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as consent

        value = validate_function_tool_turn_run_bound(consent.turn_run_binding_payload())
        self.assertEqual(
            sorted(json_section(159, "Frozen function-tool turn and Run binding event")),
            sorted(value),
        )
        self.assertIn(FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE, companion(159))
        manifest = json.loads(
            (REPOSITORY_ROOT / "plugins/core.conversations/plugin.json").read_text()
        )
        self.assertIn(FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE, manifest["event_types"])

    def test_initial_consent_variant_matches_its_exact_companion(self) -> None:
        from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
            SequentialRunApprovalDecision,
        )
        from branespace.kernel.domain.tools.agent.authority.initial_consent import (
            FUNCTION_TOOL_PLAN_COMMITMENT_PROTOCOL,
        )
        from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as consent

        result = consent.prepared()
        decision = SequentialRunApprovalDecision(
            schema_id=f"agent.run.approval_decision.{consent.SUFFIX}",
            challenge_packet=result.challenge_packet,
            decision="approve",
        )
        payloads = (
            result.challenge_packet.prepare_request.payload,
            result.plan.payload,
            result.challenge_packet.to_transport_payload(),
            result.to_transport_payload(),
            decision.to_transport_payload(),
        )
        inventory = json_section(159, "Frozen initial function-tool consent variant")
        self.assertEqual(set(inventory), {value["schema_id"] for value in payloads})
        for value in payloads:
            self.assertEqual(inventory[value["schema_id"]], sorted(value))
            self.assertEqual(value["schema_version"], 1)
        self.assertEqual(
            result.plan.commitment_envelope["digest_protocol"],
            FUNCTION_TOOL_PLAN_COMMITMENT_PROTOCOL,
        )
        self.assertIn(FUNCTION_TOOL_PLAN_COMMITMENT_PROTOCOL, companion(159))

    def test_host_credential_response_policy_remains_finite_and_grants_no_authority(self) -> None:
        from branespace.kernel.domain.governance.credential_response_policy import (
            require_unreflected_credential_response,
        )

        text = companion(160)
        for phrase in (
            "three independent decoded candidates",
            "never another pass's",
            "credential_response_unavailable",
            "credential_reflection_blocked",
            "surrogates",
        ):
            self.assertIn(phrase, text)
        self.assertEqual(
            set(inspect.signature(require_unreflected_credential_response).parameters),
            {"private_value", "response", "maximum_bytes"},
        )
        self.assertIsNone(
            require_unreflected_credential_response(
                private_value=b"fixture-secret", response=b"safe", maximum_bytes=4
            )
        )
        self.assertIn(
            "Clarification on 2026-09-07", next(ADR_DIRECTORY.rglob("ADR-160-*.md")).read_text()
        )

        for vector in json_section(160, "Frozen conformance vectors")["credential_response"]:
            with self.subTest(outcome=vector["outcome"]):
                arguments = {
                    "private_value": vector["private"].encode(),
                    "response": vector["response"].encode(),
                    "maximum_bytes": 4096,
                }
                if vector["outcome"] == "clear":
                    self.assertIsNone(require_unreflected_credential_response(**arguments))
                else:
                    with self.assertRaisesRegex(ValueError, "^" + vector["outcome"] + "$"):
                        require_unreflected_credential_response(**arguments)

    def test_remote_registration_records_preserve_the_inert_release_local_boundary(self) -> None:
        from branespace.plugin_api.runtime import remote_tool_client_v1
        from tests.contract.tools.remote.test_remote_facets import client_payload, source_payload

        section = (
            companion(159)
            .split("## Frozen remote contribution records\n", 1)[1]
            .split("\n## ", 1)[0]
        )
        for name in set(client_payload()) | set(source_payload()):
            # Schema identity and fixed transport/version values are recorded inline.
            self.assertRegex(section, rf"`{name}(?:`|=)")
        self.assertIn("Registration omits exactly the two policy digests", section)
        self.assertIn("Duplicate client ids and duplicate source ids", section)
        self.assertIn("agent.tool.remote_source.binding.v1", section)
        self.assertIn("agent.tool.remote_client.binding.v1", section)
        self.assertIn(
            "latest canonical lifecycle event, not its wall-clock update timestamp", section
        )
        self.assertIn("connection-binding digest protocol", section)
        self.assertEqual(remote_tool_client_v1.__all__, ("RemoteToolClientRegistrationV1",))
        protocol = remote_tool_client_v1.RemoteToolClientRegistrationV1
        self.assertEqual(
            {
                name
                for name, value in vars(protocol).items()
                if callable(value) and not name.startswith("_")
            },
            {"declare_agent_tool_remote_client"},
        )
        text = " ".join(next(ADR_DIRECTORY.rglob("ADR-159-*.md")).read_text().split())
        self.assertIn("Publication creates no selection or", text)
        self.assertIn("OAuth selectors alone cannot establish registration eligibility", text)

    def test_custom_source_events_retain_replayable_metadata_and_existing_relation_types(
        self,
    ) -> None:
        from branespace.kernel.domain.tools.remote.sources import remote_source_event_payload
        from tests.contract.tools.remote.test_custom_sources import source_record

        source = source_record()
        kind, payload = remote_source_event_payload(None, source)
        text = companion(159)
        row = next(line for line in text.splitlines() if line.startswith(f"| {kind} |"))
        for field in set(payload) - {"schema_version", "revision"}:
            self.assertIn(field, row)
        for phrase in (
            "a digest-only fact cannot",
            "connection_created_event_id",
            "unique earlier",
            "position 1, role `source`",
            "position 2, role `connection`",
            "target type `event`",
            "There is no re-enable transition",
            "positive signed-64-bit revision",
        ):
            self.assertIn(phrase, text)
        self.assertIn("Amended in place on 2026-09-07", companion(159))
        self.assertIn("rather than its digest alone", " ".join(companion(159).split()))

    def test_remote_endpoint_commitment_is_exact_and_separate_from_field_provenance(self) -> None:
        from branespace.kernel.domain.tools.agent.declarations.facets import (
            AgentToolRemoteEndpointProjection,
        )
        from branespace.kernel.domain.tools.agent.values.json_values import tool_value_digest
        from tests.support.extensions.mcp_gateway import projection

        endpoint = projection()
        self.assertEqual(
            endpoint.endpoint_digest,
            tool_value_digest(
                "connection.endpoint.v1",
                {"schema_version": 1, "endpoint": endpoint.payload["endpoint"]},
            ),
        )
        other = AgentToolRemoteEndpointProjection(
            dict(endpoint.payload)
            | {
                "connection_type_declaration_digest": "sha256:" + "3" * 64,
            }
        )
        self.assertEqual(other.endpoint_digest, endpoint.endpoint_digest)
        self.assertNotEqual(other.digest, endpoint.digest)
        explicit_port = AgentToolRemoteEndpointProjection(
            dict(endpoint.payload)
            | {
                "endpoint": "https://mcp.example:443/endpoint",
            }
        )
        self.assertNotEqual(explicit_port.endpoint_digest, endpoint.endpoint_digest)
        self.assertIn(
            'H("connection.endpoint.v1", {"schema_version": 1, "endpoint": E})', companion(159)
        )
        self.assertIn("it cannot rewrite a granted endpoint", companion(159))
        text = " ".join(companion(159).split())
        self.assertIn("canonicalization cannot silently retarget a granted source", text)

    def test_catalog_operation_facts_close_the_one_use_dispatch_prefix_without_replay_authority(
        self,
    ):
        from branespace.kernel.domain.tools.remote.catalog import McpCatalogReadResponse
        from branespace.kernel.domain.tools.remote.operations import (
            CATALOG_EVENTS,
            catalog_dispatch_fact,
            catalog_observed_fact,
            catalog_rejected_fact,
            catalog_reservation_fact,
        )
        from tests.contract.tools.remote.test_catalog_operations import dispatch, reservation

        reserved = reservation()
        dispatched = dispatch(reserved)
        facts = (
            catalog_reservation_fact(reserved.record),
            catalog_dispatch_fact(reserved, dispatched_at_epoch_ms=1_000_001),
            catalog_observed_fact(
                dispatched,
                response=McpCatalogReadResponse.from_definitions([]),
                observed_at_epoch_ms=1_000_002,
                response_admission_digest=None,
            ),
            catalog_rejected_fact(dispatched, diagnostic_code="catalog_invalid"),
        )
        text = companion(159)
        for kind, fact in zip(CATALOG_EVENTS, facts, strict=True):
            row = next(line for line in text.splitlines() if line.startswith(f"| {kind} |"))
            for name in set(fact) - {"schema_version", "revision"}:
                self.assertIn(name, row)
        for name in reserved.record.payload:
            self.assertIn("`" + name, text)
        for phrase in (
            "position 1 role `operation`",
            "position 4 role `reservation`",
            "does not",
            "Rebuilding these operation brane/relation projections",
            "a lost commit acknowledgement never authorizes another attempt",
            "catalog definitions remain expiring custody",
        ):
            haystack = (
                (ADR_DIRECTORY / "README.md").read_text() if phrase.endswith("custody") else text
            )
            self.assertIn(phrase, haystack)
        self.assertIn("frozen event table omitted the durable prefix", text)
        self.assertIn("Rejection proves no catalog was admitted", text)

    def test_remote_marker_acknowledgement_preserves_the_sealed_host_deadline(self) -> None:
        from branespace.plugin_api.runtime.remote_connection_context_v1 import (
            RemoteConnectionContextV1,
        )

        method = RemoteConnectionContextV1.mark_dispatch_started
        self.assertIs(inspect.signature(method).return_annotation, int)
        text = " ".join(next(ADR_DIRECTORY.rglob("ADR-159-*.md")).read_text().split())
        self.assertIn("Clarification on 2026-09-07", text)
        self.assertIn("positive signed-64-bit integer", companion(159))
        self.assertIn("time.monotonic_ns()", companion(159))
        self.assertIn("neither a new durable field nor", companion(159))
        self.assertIn("context exposes only", text)

    def test_saved_execution_profile_is_explicit_and_has_no_implicit_mode_switch(self) -> None:
        field = next(
            item
            for item in fields(SequentialAgentRunFunctionToolPresetDocument)
            if item.name == "execution_profile"
        )
        self.assertIs(field.default, MISSING)
        self.assertIs(field.default_factory, MISSING)
        text = " ".join(next(ADR_DIRECTORY.rglob("ADR-159-*.md")).read_text().split())
        self.assertIn("Clarification on 2026-09-06", text)
        self.assertIn("cannot switch contracts, rewrite saved bindings", text)
        self.assertIn("canonical `catalog.observed` event sequence", text)
        self.assertIn("Catalog revision is the positive canonical event sequence", companion(159))
        self.assertIn(
            "Create and complete-replace\nrequests explicitly supply this selection", companion(159)
        )
        self.assertIn("field remains required with an empty binding set", companion(159))

    def test_joint_acceptance_is_bounded_and_has_no_unfrozen_placeholders(self) -> None:
        for number in COMPANIONS:
            with self.subTest(adr=number):
                text = next(ADR_DIRECTORY.rglob(f"ADR-{number}-*.md")).read_text()
                self.assertEqual(adr_status(text), "Accepted")
                # ADR-159 is an amended Accepted decision. The register's 300-line
                # guidance is for new ADRs. The 2026-09-26 exact-material
                # ownership review keeps mechanics in its existing companion
                # and admits a bounded 450-line amended decision.
                self.assertLess(len(text.splitlines()), 450 if number == 159 else 300)
                self.assertIn(
                    f"Normative companion: docs/adr/companions/{COMPANIONS[number]}", text
                )
                self.assertIn("jointly", text)
                mechanical = companion(number)
                for placeholder in ("<acceptance-", "Acceptance must", "companion must fix"):
                    self.assertNotIn(placeholder, mechanical)

    def test_selected_catalog_equivalence_preserves_review_and_legacy_quarantine(self):
        decision = " ".join(next(ADR_DIRECTORY.rglob("ADR-159-*.md")).read_text().split())
        mechanical = " ".join(companion(159).split())
        self.assertIn("Selected-tool equivalence replaces whole-catalog equality", decision)
        for invariant in (
            "every saved selected definition unchanged",
            "includes remote id, public name, description and canonical argument schema",
            "legacy differing catalog without complete per-tool evidence also fails closed",
            "Old records remain readable and are never rewritten",
            "change no saved identity, consent or grant",
        ):
            self.assertIn(invariant, mechanical)

    def test_new_packages_match_their_frozen_component_and_package_digests(self) -> None:
        counts = {159: 12, 160: 4}
        identities = set()
        for number, count in counts.items():
            rows = json_section(number, "Frozen public package inventory")
            self.assertEqual(len(rows), count)
            for row in rows:
                owner = row["steward_plugin_id"]
                package = parse_capability_contract_packages([row["package"]])[0]
                with self.subTest(contract=package.contract_id):
                    self.assertNotIn(package.contract_id, identities)
                    identities.add(package.contract_id)
                    self.assertEqual(
                        row["contract_digest"],
                        capability_contract_digest(steward_plugin_id=owner, package=package),
                    )
                    self.assertEqual(
                        row["semantic_profile_digest"],
                        capability_semantic_profile_digest(
                            steward_plugin_id=owner,
                            capability_name=package.capability_name,
                            profile=package.semantic_profile,
                        ),
                    )
                    for role in ("request", "response"):
                        self.assertEqual(
                            row[f"{role}_schema_digest"],
                            capability_contract_schema_digest(
                                steward_plugin_id=owner,
                                capability_name=package.capability_name,
                                schema_role=role,
                                schema=getattr(package, f"{role}_schema"),
                            ),
                        )

    def test_agent_request_and_response_schema_reuse_is_byte_exact(self) -> None:
        manifest = json.loads(
            (REPOSITORY_ROOT / "plugins/core.agent_runtime/plugin.json").read_text()
        )
        current = manifest["capabilities"]["contracts"]
        for row in json_section(159, "Frozen public package inventory"):
            new = row["package"]
            if new["capability_name"] != "agent.run":
                continue
            for role in ("request_schema", "response_schema"):
                matches = [
                    old[role] for old in current if old[role]["schema_id"] == new[role]["schema_id"]
                ]
                self.assertTrue(matches)
                for old in matches:
                    self.assertEqual(canonical_json_bytes(new[role]), canonical_json_bytes(old))

    def test_source_catalog_contains_exact_accepted_agent_tool_packages(self) -> None:
        for row in json_section(159, "Frozen public package inventory"):
            directory = row["steward_plugin_id"].removeprefix("ai.branespace.")
            manifest = json.loads(
                (REPOSITORY_ROOT / "plugins" / directory / "plugin.json").read_text()
            )
            packages = manifest["capabilities"]["contracts"]
            matching = [
                item for item in packages if item["contract_id"] == row["package"]["contract_id"]
            ]
            self.assertEqual(matching, [row["package"]])
            self.assertEqual(manifest["entrypoints"], {})

    def test_saved_binding_and_approval_records_match_the_exact_companion(self) -> None:
        binding = SavedToolBinding(typed_binding_payload())
        section = (
            companion(159)
            .split("## Frozen scope-free saved binding records\n", 1)[1]
            .split("\n## ", 1)[0]
        )
        declaration = re.search(r"```text\n(.*?)\n```", section, re.DOTALL).group(1)
        self.assertEqual(
            set(binding.payload), {line.split(" |", 1)[0] for line in declaration.splitlines()}
        )
        fields = json_section(159, "Frozen Run approval and consumer records")
        requirement = leaf_requirement(SavedToolBindingSet((binding,)))
        approval = approval_payload()
        for identity, value in (
            ("agent.run.tool_leaf_consumer_requirement.v1", requirement.payload),
            ("agent.run.tool_operation_approval.v1", approval),
            ("agent.run.tool_operation_approval.v1/provider", approval["provider"]),
            (
                "agent.run.tool_operation_approval.v1/destination_model",
                approval["destination_model"],
            ),
        ):
            with self.subTest(identity=identity):
                self.assertEqual(fields[identity], sorted(value))
        self.assertIn(
            "record_digest, record, run_id, source_model_move_id, transitioned_at", companion(159)
        )

    def test_model_arrays_are_closed_bounded_fields_without_dynamic_objects(self) -> None:
        for row in json_section(159, "Frozen public package inventory"):
            package = row["package"]
            if package["capability_name"] != "model.infer":
                continue
            schema = package["request_schema"]["schema"]
            self.assertFalse(schema["additionalProperties"])
            limits = (
                (37, 1024)
                if package["contract_id"] == "model.infer.contextual_tools.v4"
                else (32, 64)
            )
            for field, count in zip(("tool_definitions", "tool_exchange"), limits, strict=True):
                self.assertIn(field, schema["required"])
                array = schema["properties"][field]
                if field == "tool_exchange":
                    self.assertNotIn("maxItems", array)
                else:
                    self.assertEqual(array["maxItems"], count)
                self.assertFalse(array["items"]["additionalProperties"])
                for leaf in array["items"]["properties"].values():
                    self.assertIn(leaf["type"], ("string", "integer"))
            definition = schema["properties"]["tool_definitions"]["items"]
            self.assertEqual(set(definition["required"]), set(definition["properties"]))

    def test_dispatch_and_approval_boundaries_are_explicit(self) -> None:
        text = " ".join(companion(159).split())
        for clause in (
            "not an ADR-117 capability provider",
            "agent.run.tool_leaf_consumer_requirement.v1",
            "ai.branespace.core.remote_tool_catalog_caller",
            "prepared -> approved -> consumed",
            "proven_no_bytes_sent",
            "confirmed_effect requires recovery=stop",
            "unknown has no settlement event",
            "Current function-tool presets use ADR-163",
            "private bounded proposal custody",
        ):
            self.assertTrue(clause in text, clause)

    def test_golden_canonical_and_pkce_vectors_are_independently_reproducible(self) -> None:
        vectors = json_section(159, "Frozen conformance vectors")
        for item in vectors["accepted"]:
            self.assertEqual(canonical_json_bytes(item["value"]).decode(), item["canonical_json"])
            preimage = canonical_json_bytes(
                {
                    "protocol": "agent.tool.arguments.v1",
                    "value": item["value"],
                }
            )
            self.assertEqual(
                "sha256:" + hashlib.sha256(preimage).hexdigest(), item["arguments_digest"]
            )
        pkce = json_section(160, "Frozen conformance vectors")["pkce"]
        self.assertEqual(pkce["method"], "S256")
        self.assertEqual(len(pkce["verifier"]), 43)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(pkce["verifier"].encode()).digest())
        self.assertEqual(challenge.decode().rstrip("="), pkce["challenge"])


if __name__ == "__main__":
    unittest.main()
