"""Executable acceptance invariant for ADR-125 and its sole companion."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import unittest

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from tests.support.architecture.adr_corpus import (
    ADR_DIRECTORY,
    adr_declared_amendment_targets,
    adr_records,
    adr_status,
    markdown_section,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT


def assert_adr125_acceptance(test: unittest.TestCase) -> None:
    path = PROJECT_ROOT / (
        "docs/adr/decisions/construction/"
        "ADR-125-sequential-agent-response-construction-and-public-disclosure-boundary.md"
    )
    companion_path = (
        PROJECT_ROOT
        / "docs/adr/companions/2026-08-15-sequential-agent-response-construction-and-public-disclosure-contract.md"
    )
    adr = path.read_text(encoding="utf-8")
    companion = companion_path.read_text(encoding="utf-8")
    normalized_adr = " ".join(adr.split())
    normalized_companion = " ".join(companion.split())

    test.assertEqual(adr_status(adr), "Accepted")
    test.assertEqual(adr_declared_amendment_targets(adr), {"040", "123"})
    test.assertLessEqual(len(adr.splitlines()), 300)
    test.assertNotIn("test.flow.", adr)
    for stale_proposal_text in ("Proposed", "If accepted", "Acceptance must"):
        with test.subTest(stale_proposal_text=stale_proposal_text):
            test.assertNotIn(stale_proposal_text, adr)
    test.assertIn(
        "Normative companion: "
        "docs/adr/companions/2026-08-15-sequential-agent-response-construction-and-"
        "public-disclosure-contract.md",
        markdown_section(adr, "Status"),
    )
    test.assertIn("Status: Accepted normative companion to ADR-125", companion)
    test.assertIn("Governing ADR: ADR-125. No other ADR incorporates this file.", companion)
    test.assertEqual(companion.count("Status: Accepted normative companion to ADR-125"), 1)

    required_adr_clauses = (
        "An unselected operation follows the existing ADR-123 v1 prepare, challenge, "
        "approval, start, response, command-result, CLI, and HTTP behavior byte for byte.",
        "A selected operation uses a separately versioned v2 prepare, displayed-plan, "
        "challenge, approval, start-digest, and command-result family.",
        "zero through thirty-two exact provider ids",
        "every stage configuration is exactly `{}`",
        "zero through 4,096 blocks and 1,048,576 canonical UTF-8 bytes",
        "after the agent provider result, Run terminalization, strict lifecycle readback, "
        "and mandatory Memory observation lane",
        "computer.output_to_agent_bound_model_and_local_operator.v1",
        "accepting -> stopping",
        "There is no Core deadline",
        "Zero-stage and nonzero-stage selections both apply the mandatory host gate",
        "There is no raw-X0, last-good-generation, v1 response, or partial-disclosure fallback.",
        "A separate `revalidate()` followed by `consume()` is insufficient.",
        "terminal CAS is the durable release claim",
        "Post-readback handoff/socket uncertainty is outside command-result disposition",
        "A process-local or permanently bounded claim registry is not production release "
        "authority.",
        "Kernel construction services remain payload-blind.",
        "Branespace-owned completion handling is total, content-free",
        "fixed internal host-role revision and authority identity complete ADR-124 "
        "plan-seal mechanics",
        "private source-result commitment and transient operation/execution/stage "
        "derivations complete the source/execution join",
    )
    for clause in required_adr_clauses:
        with test.subTest(adr_clause=clause):
            test.assertIn(clause, normalized_adr)

    required_identities = (
        "agent.run.sequential.response_construction_selection.v1",
        "agent.run.sequential.response_construction.explicit.v1",
        "agent.run.sequential.response_construction.host_role_revision.v1",
        "agent.run.sequential.response_construction.authority.v1",
        "agent.run.sequential.response_source_result_commitment.v1",
        "agent.run.sequential.response.before_disclosure.v1",
        "agent.run.sequential.public_text_subject.v1",
        "agent.run.sequential.response.transform",
        "agent.run.sequential.response.transform.public_text.v1",
        "agent.run.sequential.response.transform.semantics.public_text.v1",
        "agent.run.sequential.public_response_gate.v1",
        "agent.run.sequential.public_response_disclosure.v1",
        "agent.run.sequential.public_response_sink.local_cli.v1",
        "agent.run.sequential.public_response_sink.local_http.v1",
        "agent.run.plan.sequential_trusted_host.v2",
        "agent.run.warning.trusted_host_delegation.v2",
        "agent.run.plan_commitment.hmac_sha256.v2",
        "agent.run.http_start_request_digest.sequential.v2",
        "agent.run.sequential.command_result.v2",
    )
    for identity in required_identities:
        with test.subTest(identity=identity):
            test.assertIn(identity, companion)
    test.assertNotIn("agent.run.response.transform", companion)

    for digest in (
        "sha256:422c56f5c3ca02a73402e67435112f0375b45a6747bec52e51b2c3abfd1ffcde",
        "sha256:750f2b313471a0c8eb28576af2e55e73e49230c7d863e3aaaef5ca1dbb95e854",
        "sha256:175d73f65fef7828582f320264a276a0c0a43dfa01f8438dcefb0f828d73fcbe",
        "sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b",
        "sha256:794fa721ff2d1c64b192363c414a4b94b81be43c606edc39114f560f55d59596",
        "sha256:74535188a345f2109e368d691b2507e0aceb6fbac9211f4b2dd3285e1a1044a7",
        "sha256:ee33c40a03237572ad13b1be5402a7e4bb570a06c8d6ce4bd550945c591bb84b",
        "sha256:0352dca8868fd13da688fd8df34df181d253641ac8ac8b1c0014a83da76da78f",
        "sha256:dcf51ff387c4a187d4f1b986b34eda77e8e68f89203a741f06eecffedb916f29",
        "sha256:a2691c806272409f13f770edcdd2f32e6b50ebc8302c946463dadce031721c48",
        "sha256:a45fae2418d4e28bdaee9bf543f6b02cad5c4dcbc7c26958521746eb7878d58c",
    ):
        with test.subTest(contract_or_vector_digest=digest):
            test.assertIn(digest, companion)

    required_companion_clauses = (
        "Every generic capability CLI/HTTP invocation, preflight, and trace entry rejects "
        "this exact capability name before catalog lookup",
        "A present selection must be this object: `null` rejects, while an explicit empty "
        "array selects the zero-stage v2 path.",
        "same authority-scope serialization used by every mutation that can revoke this "
        "sink authority",
        "one bounded, no-store HTTP attempt to return the content-free v2 `outcome_unknown` result",
        "`disclosure_withheld`; it uses status `503`",
        "Its custody is operation-partitioned and reclaimable.",
        "more than 4,096 sequential operations",
        "database rows and Branespace-owned events, traces, inspection, logs, errors, and "
        "diagnostics contain no X0/Xi",
        "Sharing one host-role suite revision does not collapse roles",
        "source contract digest and source adapter revision therefore bind the private "
        "source-result algorithm",
        "These ids and the source-result commitment are non-exportable live custody",
        "they add no generic ADR-124 grammar",
    )
    for clause in required_companion_clauses:
        with test.subTest(companion_clause=clause):
            test.assertIn(clause, normalized_companion)

    host_role_vector_match = re.search(
        r"The exact canonical host-role revision envelope is:\n\n```json\n"
        r"(?P<bytes>\{.*?\})\n```",
        companion,
        re.DOTALL,
    )
    test.assertIsNotNone(host_role_vector_match)
    host_role_vector_bytes = host_role_vector_match.group("bytes")
    test.assertEqual(
        canonical_json_bytes(json.loads(host_role_vector_bytes)).decode("utf-8"),
        host_role_vector_bytes,
    )
    host_role_envelope = json.loads(host_role_vector_bytes)
    test.assertEqual(
        set(host_role_envelope),
        {"canonical_json_protocol", "digest_protocol", "host_roles"},
    )
    test.assertEqual(
        host_role_envelope["digest_protocol"],
        "agent.run.sequential.response_construction.host_role_revision.v1",
    )
    host_roles = host_role_envelope["host_roles"]
    test.assertEqual(
        set(host_roles),
        {
            "authority",
            "failure_policy",
            "fallback_policy",
            "gate",
            "initiator",
            "port",
            "profile",
            "retry_policy",
            "sink",
            "source",
            "steward_plugin_id",
            "subject",
        },
    )
    test.assertEqual(
        host_roles["authority"]["contract_id"],
        "agent.run.sequential.response_construction.authority.v1",
    )
    test.assertEqual(
        host_roles["port"]["transform_protocol"]["contract_digest"],
        "sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b",
    )
    test.assertEqual(
        host_roles["sink"]["adapter_by_origin"],
        {
            "local.cli": "agent.run.sequential.public_response_sink.local_cli.v1",
            "local.http": "agent.run.sequential.public_response_sink.local_http.v1",
        },
    )
    test.assertEqual(
        host_roles["source"]["source_result_commitment_protocol"],
        "agent.run.sequential.response_source_result_commitment.v1",
    )
    test.assertEqual(len(host_role_vector_bytes.encode("utf-8")), 2_431)
    test.assertEqual(
        "sha256:" + hashlib.sha256(host_role_vector_bytes.encode("utf-8")).hexdigest(),
        "sha256:dcf51ff387c4a187d4f1b986b34eda77e8e68f89203a741f06eecffedb916f29",
    )

    authority_vector_match = re.search(
        r"the exact\nouter authority-scope digest envelope is:\n\n```json\n"
        r"(?P<bytes>\{.*?\})\n```",
        companion,
        re.DOTALL,
    )
    test.assertIsNotNone(authority_vector_match)
    authority_vector_bytes = authority_vector_match.group("bytes")
    test.assertEqual(
        canonical_json_bytes(json.loads(authority_vector_bytes)).decode("utf-8"),
        authority_vector_bytes,
    )
    authority_envelope = json.loads(authority_vector_bytes)
    test.assertEqual(
        authority_envelope["authority_scope"]["initiator"]["command_origin"],
        "local.cli",
    )
    test.assertEqual(
        authority_envelope["authority_scope"]["plan_commitment"],
        "hmac-sha256:563c9bda91c552b091b61b60b87e15d58c39d209422149b7e820e5ac691a7570",
    )
    test.assertEqual(
        "sha256:" + hashlib.sha256(authority_vector_bytes.encode("utf-8")).hexdigest(),
        "sha256:a2691c806272409f13f770edcdd2f32e6b50ebc8302c946463dadce031721c48",
    )

    plan_vector_match = re.search(
        r"### 11[.]3 Fixed V2 plan HMAC vector.*?"
        r"The exact canonical v2 plan-envelope bytes are:\n\n```json\n"
        r"(?P<bytes>\{.*?\})\n```",
        companion,
        re.DOTALL,
    )
    test.assertIsNotNone(plan_vector_match)
    plan_vector_bytes = plan_vector_match.group("bytes")
    test.assertEqual(
        canonical_json_bytes(json.loads(plan_vector_bytes)).decode("utf-8"),
        plan_vector_bytes,
    )
    plan_mac = hmac.new(
        bytes(range(32)),
        plan_vector_bytes.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    test.assertEqual(
        plan_mac,
        "563c9bda91c552b091b61b60b87e15d58c39d209422149b7e820e5ac691a7570",
    )
    test.assertIn("approval phrase  run 563c9bda91c552b0", companion)

    start_vector_match = re.search(
        r"### 11[.]4 HTTP start digest.*?"
        r"the exact start envelope is:\n\n```json\n"
        r"(?P<bytes>\{.*?\})\n```",
        companion,
        re.DOTALL,
    )
    test.assertIsNotNone(start_vector_match)
    start_vector_bytes = start_vector_match.group("bytes")
    test.assertEqual(
        canonical_json_bytes(json.loads(start_vector_bytes)).decode("utf-8"),
        start_vector_bytes,
    )
    start_digest = hashlib.sha256(start_vector_bytes.encode("utf-8")).hexdigest()
    test.assertEqual(
        start_digest,
        "048316e0b47ad413d75be40120d65b05b58101a6875f93a017842514dd1ce790",
    )

    source_vector_match = re.search(
        r"### 11[.]5 Private source-result commitment.*?"
        r"The exact canonical source-result envelope is:\n\n```json\n"
        r"(?P<bytes>\{.*?\})\n```",
        companion,
        re.DOTALL,
    )
    test.assertIsNotNone(source_vector_match)
    source_vector_bytes = source_vector_match.group("bytes")
    source_envelope = json.loads(source_vector_bytes)
    test.assertEqual(
        canonical_json_bytes(source_envelope).decode("utf-8"),
        source_vector_bytes,
    )
    test.assertEqual(len(source_vector_bytes.encode("utf-8")), 433)
    test.assertEqual(
        set(source_envelope),
        {"canonical_json_protocol", "digest_protocol", "response"},
    )
    test.assertEqual(
        "sha256:" + hashlib.sha256(source_vector_bytes.encode("utf-8")).hexdigest(),
        "sha256:a45fae2418d4e28bdaee9bf543f6b02cad5c4dcbc7c26958521746eb7878d58c",
    )

    reciprocal_checks = {
        "040": (
            "Amended by ADR-125 on 2026-08-15",
            "terminal CAS to `completed` is the durable HTTP release claim",
            "rejects the exact construction-only",
            "unselected v1 remain unchanged",
        ),
        "123": (
            "Amended by ADR-125 on 2026-08-15",
            "agent.run.sequential.response.v1",
            "Memory observation",
            "unselected v1 prepare, challenge, approval, start, result, CLI, and HTTP path "
            "is byte-exact",
            "there is no raw-v1 fallback",
        ),
    }
    for number, clauses in reciprocal_checks.items():
        reciprocal_path = next(path for current, path, _ in adr_records() if current == number)
        reciprocal = " ".join(reciprocal_path.read_text(encoding="utf-8").split())
        for clause in clauses:
            with test.subTest(reciprocal=number, clause=clause):
                test.assertIn(clause, reciprocal)

    adr_124 = (
        PROJECT_ROOT
        / "docs/adr/decisions/construction/ADR-124-authorized-information-construction-flow-boundary.md"
    ).read_text(encoding="utf-8")
    test.assertNotIn("Amended by ADR-125", adr_124)
    register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
    test.assertIn("ADR-124\n        -> ADR-125", register)
    proposed_section = markdown_section(register, "Proposed Decisions").strip()
    test.assertNotIn("- ADR-125:", proposed_section)
