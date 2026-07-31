from __future__ import annotations

import json
import re
import unittest
from copy import deepcopy
from typing import Any

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
    CapabilityContractPackage,
    parse_capability_contract_packages,
)
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.capabilities.contract_manifests import (
    capability_contract_digest,
    capability_contract_schema_digest,
    capability_semantic_profile_digest,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractInstanceValidationError,
)
from tests.support.capabilities.capability_contract_fixture import (
    MATERIALIZE_DIGESTS,
    MATERIALIZE_SEMANTIC_PROFILE,
    MEMORY_STEWARD_PLUGIN_ID,
    PROJECT_DIGESTS,
    PROJECT_SEMANTIC_PROFILE,
    memory_capability_contract_package_values,
)
from tools.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

ADR_120_COMPANION = (
    PROJECT_ROOT
    / "docs"
    / "superpowers"
    / "specs"
    / "2026-07-16-plugin-owned-memory-materialization-and-projection-contract.md"
)

VALIDATION_BUDGET = CapabilityContractInstanceValidationBudget(
    max_nodes=512,
    max_depth=16,
    max_string_utf8_bytes=65_536,
    max_array_items=128,
    max_integer_bits=64,
)

EXPECTED_MATERIALIZE_DIGESTS = {
    "semantic_profile": "sha256:e979f69f3316c97a063c67dc4bf99c59cd97ee3bf8bc3d29304307d3bd5d71f8",
    "request_schema": "sha256:9bcdb214a020e9c335cf8696de24cf4db5015eec43816ec6c67fc52f98db934d",
    "response_schema": "sha256:041cf523bd619140df195225afb9b41541bb4d0d6e1fd6346d06fb1aa5bd5731",
    "package": "sha256:30057f53ae2fc7c75e4676f57b2f066324dc78bedc07066ca62317292bad8a5d",
}

EXPECTED_PROJECT_DIGESTS = {
    "semantic_profile": "sha256:21aebbeb88bd58f795a201c6aeb7e3f440901285727b4123329ffbce889b4cb3",
    "request_schema": "sha256:8e8c9120e5d8e0bfdb80c62dd7f502eb27e9a829974d0d1880c30c83e18e9582",
    "response_schema": "sha256:201443e1304fb2e44f989e43ad82afb137df18257695c50bb5f56ccee8ca0269",
    "package": "sha256:9ff56e599a681065f09d48269e7637a314024f6bbc262e7465e0ccefc2b2d51a",
}

OPERATION_ID = "00000000-0000-4000-8000-000000000001"
CONTENT_OBJECT_ID = "a" * 64
REQUEST_DIGEST = "sha256:" + "b" * 64
PROPOSAL_DIGEST = "sha256:" + "c" * 64
BINDING_DIGEST = "sha256:" + "d" * 64
DELIVERY_KEY = "sha256:" + "e" * 64
PAYLOAD_DIGEST = "sha256:" + "f" * 64


class TestOnlyMemoryBranchValidationError(ValueError):
    """Raised only by this pre-acceptance fixture's semantic branch check."""


def _content() -> dict[str, Any]:
    return {
        "schema_id": "memory.item.content.v1",
        "text": "remember blue",
        "utf8_bytes": 13,
        "media_type": "text/plain;charset=utf-8",
    }


def _scope() -> dict[str, str]:
    return {"target_type": "brane", "target_id": "scope.one"}


def _sources() -> list[dict[str, str]]:
    return [{"target_type": "event", "target_id": "event.source.one"}]


def _canonical_evidence() -> dict[str, Any]:
    return {
        "item_id": "item.one",
        "item_created_event_id": "event.item.created",
        "content_object_id": CONTENT_OBJECT_ID,
        "materialization_event_id": "event.memory.materialized",
        "content_relation_id": "relation.item.content",
        "scope_relation_id": "relation.item.scope",
        "source_relation_ids": ["relation.item.source.0"],
        "request_digest": REQUEST_DIGEST,
        "proposal_digest": PROPOSAL_DIGEST,
        "binding_digest": BINDING_DIGEST,
    }


def _projection_body() -> dict[str, Any]:
    return {
        "schema_id": "memory.item.projection.v1",
        "item_id": "item.one",
        "content_object_id": CONTENT_OBJECT_ID,
        "materialization_event_id": "event.memory.materialized",
        "content": _content(),
        "scope": _scope(),
        "sources": _sources(),
    }


def _proposal() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "content_object_intent": {
            "local_ref": "content",
            "role": "memory.literal_content",
            "content": _content(),
        },
        "item_brane_intent": {
            "local_ref": "item",
            "brane_type": "core.memory.item",
        },
        "content_relation_intent": {
            "local_ref": "item_content",
            "relation_type": "core.memory.item.has_content_object",
            "item_ref": "item",
            "content_ref": "content",
        },
        "scope_relation_intent": {
            "local_ref": "item_scope",
            "relation_type": "core.memory.item.in_scope",
            "item_ref": "item",
            "scope": _scope(),
        },
        "source_relation_intents": [
            {
                "local_ref": "item_source.0",
                "relation_type": "core.memory.item.has_source",
                "item_ref": "item",
                "source": _sources()[0],
            }
        ],
    }


def _materialize_request(*, phase: str) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "phase": phase,
        "operation_id": OPERATION_ID,
        "content": _content(),
        "scope": _scope(),
        "sources": _sources(),
        "canonical_evidence": [] if phase == "propose" else [_canonical_evidence()],
    }


def _materialize_response(*, outcome: str) -> dict[str, Any]:
    if outcome == "declined":
        phase = "propose"
        reasons = ["not_applicable"]
        proposals: list[dict[str, Any]] = []
        projection_bodies: list[dict[str, Any]] = []
    elif outcome == "proposed":
        phase = "propose"
        reasons = []
        proposals = [_proposal()]
        projection_bodies = []
    else:
        phase = "continue"
        reasons = []
        proposals = []
        projection_bodies = [_projection_body()]
    return {
        "schema_version": 1,
        "phase": phase,
        "outcome": outcome,
        "reasons": reasons,
        "proposals": proposals,
        "projection_bodies": projection_bodies,
    }


def _delivery() -> dict[str, Any]:
    return {
        "delivery_key": DELIVERY_KEY,
        "payload_digest": PAYLOAD_DIGEST,
        "item_id": "item.one",
        "content_object_id": CONTENT_OBJECT_ID,
        "materialization_event_id": "event.memory.materialized",
        "projection_body": _projection_body(),
    }


def _project_request(*, operation: str) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "operation": operation,
        "store_id": "memory.store.one",
        "generation_id": "memory.generation.one",
        "deliveries": [] if operation == "readiness" else [_delivery()],
    }


def _project_response(*, operation: str, outcome: str) -> dict[str, Any]:
    acknowledgements = (
        []
        if operation == "readiness"
        else [{"delivery_key": DELIVERY_KEY, "payload_digest": PAYLOAD_DIGEST}]
    )
    return {
        "schema_version": 1,
        "operation": operation,
        "outcome": outcome,
        "store_id": "memory.store.one",
        "generation_id": "memory.generation.one",
        "acknowledgements": acknowledgements,
    }


def _validate_test_only_materialize_branch(
    payload: dict[str, Any],
    *,
    response: bool,
    request: dict[str, Any] | None = None,
) -> None:
    phase = payload["phase"]
    if not response:
        expected_evidence = 0 if phase == "propose" else 1
        if len(payload["canonical_evidence"]) != expected_evidence:
            raise TestOnlyMemoryBranchValidationError(
                "canonical_evidence cardinality does not match phase"
            )
        return

    if request is None or phase != request["phase"]:
        raise TestOnlyMemoryBranchValidationError(
            "materialize response phase does not match request"
        )

    expected = {
        ("propose", "declined"): (1, 0, 0),
        ("propose", "proposed"): (0, 1, 0),
        ("continue", "projection_ready"): (0, 0, 1),
    }.get((phase, payload["outcome"]))
    cardinality = (
        len(payload["reasons"]),
        len(payload["proposals"]),
        len(payload["projection_bodies"]),
    )
    if expected is None or cardinality != expected:
        raise TestOnlyMemoryBranchValidationError(
            "materialize response branch is not one exact semantic branch"
        )


def _validate_test_only_project_branch(
    payload: dict[str, Any],
    *,
    response: bool,
    request: dict[str, Any] | None = None,
    facet_state: str | None = None,
) -> None:
    operation = payload["operation"]
    if operation not in {"readiness", "deliver"}:
        raise TestOnlyMemoryBranchValidationError("project operation is not supported")

    if not response:
        expected_deliveries = 0 if operation == "readiness" else 1
        if len(payload["deliveries"]) != expected_deliveries:
            raise TestOnlyMemoryBranchValidationError(
                "delivery cardinality does not match project operation"
            )
        if operation == "deliver":
            delivery = payload["deliveries"][0]
            projection_body = delivery["projection_body"]
            for field_name in (
                "item_id",
                "content_object_id",
                "materialization_event_id",
            ):
                if delivery[field_name] != projection_body[field_name]:
                    raise TestOnlyMemoryBranchValidationError(
                        "delivery identity does not match projection body"
                    )
        return

    if request is None:
        raise TestOnlyMemoryBranchValidationError(
            "project response validation requires its exact request"
        )
    if operation != request["operation"]:
        raise TestOnlyMemoryBranchValidationError(
            "project response operation does not match request"
        )
    if payload["store_id"] != request["store_id"]:
        raise TestOnlyMemoryBranchValidationError("project response store does not match request")
    if payload["generation_id"] != request["generation_id"]:
        raise TestOnlyMemoryBranchValidationError(
            "project response generation does not match request"
        )

    allowed_outcomes = {
        "readiness": {"ready", "unavailable"},
        "deliver": {"committed", "already_committed", "conflict"},
    }[operation]
    expected_acknowledgements = 0 if operation == "readiness" else 1
    if (
        payload["outcome"] not in allowed_outcomes
        or len(payload["acknowledgements"]) != expected_acknowledgements
    ):
        raise TestOnlyMemoryBranchValidationError(
            "project response is not one exact semantic branch"
        )

    allowed_facet_states = {
        "ready": {"known_read"},
        "unavailable": {"unused", "known_read"},
        "committed": {"known_committed"},
        "already_committed": {"known_replay"},
        "conflict": {"known_conflict"},
    }[payload["outcome"]]
    if facet_state not in allowed_facet_states:
        raise TestOnlyMemoryBranchValidationError(
            "project response does not match sticky facet evidence"
        )

    if operation == "deliver":
        delivery = request["deliveries"][0]
        acknowledgement = payload["acknowledgements"][0]
        if acknowledgement != {
            "delivery_key": delivery["delivery_key"],
            "payload_digest": delivery["payload_digest"],
        }:
            raise TestOnlyMemoryBranchValidationError(
                "project acknowledgement does not match request delivery"
            )


class MemoryCapabilityContractPackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.package_values = memory_capability_contract_package_values()
        cls.packages = parse_capability_contract_packages(cls.package_values)
        cls.by_contract_id = {package.contract_id: package for package in cls.packages}
        cls.materialize = cls.by_contract_id["memory.materialize.v1"]
        cls.project = cls.by_contract_id["memory.project.v1"]

    def test_both_inert_packages_parse_together(self) -> None:
        self.assertEqual(
            tuple(package.contract_id for package in self.packages),
            ("memory.materialize.v1", "memory.project.v1"),
        )
        self.assertEqual(
            tuple(package.capability_name for package in self.packages),
            ("memory.materialize", "memory.project"),
        )

    def test_semantic_profile_bytes_are_exact_and_have_no_terminal_lf(self) -> None:
        self.assertEqual(len(MATERIALIZE_SEMANTIC_PROFILE.encode("utf-8")), 3583)
        self.assertEqual(len(PROJECT_SEMANTIC_PROFILE.encode("utf-8")), 5120)
        self.assertFalse(MATERIALIZE_SEMANTIC_PROFILE.endswith("\n"))
        self.assertFalse(PROJECT_SEMANTIC_PROFILE.endswith("\n"))

    def test_companion_profile_and_schema_blocks_equal_the_inert_fixture(self) -> None:
        companion = ADR_120_COMPANION.read_text(encoding="utf-8")
        profile_pattern = re.compile(
            r"`(?P<profile_id>memory\.(?:materialize|project)\.semantics\.v1)` "
            r"is exactly (?P<byte_count>[0-9,]+) bytes:\n\n"
            r"~~~~markdown\n(?P<document>.*?)\n~~~~$",
            re.MULTILINE | re.DOTALL,
        )
        schema_pattern = re.compile(
            r"The exact `(?P<schema_id>memory\.(?:materialize|project)\."
            r"(?:request|response)\.v1)` schema document is:\n\n"
            r"```json\n(?P<document>.*?)\n```$",
            re.MULTILINE | re.DOTALL,
        )
        documented_profiles = {
            match.group("profile_id"): match.group("document")
            for match in profile_pattern.finditer(companion)
        }
        documented_profile_bytes = {
            match.group("profile_id"): int(match.group("byte_count").replace(",", ""))
            for match in profile_pattern.finditer(companion)
        }
        documented_schemas = {
            match.group("schema_id"): json.loads(match.group("document"))
            for match in schema_pattern.finditer(companion)
        }
        fixture_profiles = {
            package_value["semantic_profile"]["profile_id"]: package_value["semantic_profile"][
                "document"
            ]
            for package_value in self.package_values
        }
        fixture_profile_bytes = {
            profile_id: len(document.encode("utf-8"))
            for profile_id, document in fixture_profiles.items()
        }
        fixture_schemas = {
            package_value[role]["schema_id"]: package_value[role]
            for package_value in self.package_values
            for role in ("request_schema", "response_schema")
        }

        self.assertEqual(documented_profiles, fixture_profiles)
        self.assertEqual(documented_profile_bytes, fixture_profile_bytes)
        self.assertEqual(documented_schemas, fixture_schemas)
        digest_rows = (
            self._documented_digest_row("memory.materialize.v1", MATERIALIZE_DIGESTS),
            self._documented_digest_row("memory.project.v1", PROJECT_DIGESTS),
        )
        for row in digest_rows:
            self.assertEqual(companion.count(row), 1)
        self.assertIn(
            "The materialize and project package digest envelopes are respectively 869 and\n"
            "849 canonical JSON bytes. The semantic-profile digest envelopes are\n"
            "respectively 3,986 and 5,525 canonical JSON bytes.",
            companion,
        )

    def test_all_literal_component_and_package_digests_are_core_reproducible(self) -> None:
        self.assertEqual(MATERIALIZE_DIGESTS, EXPECTED_MATERIALIZE_DIGESTS)
        self.assertEqual(PROJECT_DIGESTS, EXPECTED_PROJECT_DIGESTS)
        self.assertEqual(
            self._derived_digests(self.materialize),
            EXPECTED_MATERIALIZE_DIGESTS,
        )
        self.assertEqual(
            self._derived_digests(self.project),
            EXPECTED_PROJECT_DIGESTS,
        )

    def test_representative_requests_and_responses_validate_with_finite_budget(self) -> None:
        materialize_requests = (
            _materialize_request(phase="propose"),
            _materialize_request(phase="continue"),
        )
        materialize_responses = (
            _materialize_response(outcome="declined"),
            _materialize_response(outcome="proposed"),
            _materialize_response(outcome="projection_ready"),
        )
        project_requests = (
            _project_request(operation="readiness"),
            _project_request(operation="deliver"),
        )
        project_responses = (
            _project_response(operation="readiness", outcome="ready"),
            _project_response(operation="readiness", outcome="unavailable"),
            _project_response(operation="deliver", outcome="committed"),
            _project_response(operation="deliver", outcome="already_committed"),
            _project_response(operation="deliver", outcome="conflict"),
        )
        project_requests_by_operation = {
            payload["operation"]: payload for payload in project_requests
        }
        materialize_requests_by_phase = {
            payload["phase"]: payload for payload in materialize_requests
        }
        project_facet_states = {
            "ready": "known_read",
            "unavailable": "unused",
            "committed": "known_committed",
            "already_committed": "known_replay",
            "conflict": "known_conflict",
        }

        for payload in materialize_requests:
            validate_capability_contract_instance(
                self.materialize.request_schema,
                payload,
                budget=VALIDATION_BUDGET,
            )
            _validate_test_only_materialize_branch(payload, response=False)
        for payload in materialize_responses:
            validate_capability_contract_instance(
                self.materialize.response_schema,
                payload,
                budget=VALIDATION_BUDGET,
            )
            _validate_test_only_materialize_branch(
                payload,
                response=True,
                request=materialize_requests_by_phase[payload["phase"]],
            )
        for payload in project_requests:
            validate_capability_contract_instance(
                self.project.request_schema,
                payload,
                budget=VALIDATION_BUDGET,
            )
            _validate_test_only_project_branch(payload, response=False)
        for payload in project_responses:
            validate_capability_contract_instance(
                self.project.response_schema,
                payload,
                budget=VALIDATION_BUDGET,
            )
            _validate_test_only_project_branch(
                payload,
                response=True,
                request=project_requests_by_operation[payload["operation"]],
                facet_state=project_facet_states[payload["outcome"]],
            )

    def test_structural_schema_negatives_are_pinned(self) -> None:
        materialize_request = _materialize_request(phase="continue")
        materialize_response = _materialize_response(outcome="proposed")
        project_request = _project_request(operation="deliver")
        project_response = _project_response(operation="deliver", outcome="committed")

        request_extra = deepcopy(materialize_request)
        request_extra["extra"] = None
        request_short_uuid = deepcopy(materialize_request)
        request_short_uuid["operation_id"] = "0" * 35
        request_empty_content = deepcopy(materialize_request)
        request_empty_content["content"]["text"] = ""
        request_too_many_sources = deepcopy(materialize_request)
        request_too_many_sources["sources"] = [_sources()[0] for _ in range(9)]
        request_too_much_evidence = deepcopy(materialize_request)
        request_too_much_evidence["canonical_evidence"] *= 2
        response_bad_local_ref = deepcopy(materialize_response)
        response_bad_local_ref["proposals"][0]["source_relation_intents"][0]["local_ref"] = (
            "item_source.8"
        )
        response_too_many_bodies = deepcopy(_materialize_response(outcome="projection_ready"))
        response_too_many_bodies["projection_bodies"] *= 2
        project_padded_store = deepcopy(project_request)
        project_padded_store["store_id"] = " memory.store.one"
        project_too_many_deliveries = deepcopy(project_request)
        project_too_many_deliveries["deliveries"] *= 2
        project_unknown_outcome = deepcopy(project_response)
        project_unknown_outcome["outcome"] = "projected"
        project_too_many_acknowledgements = deepcopy(project_response)
        project_too_many_acknowledgements["acknowledgements"] *= 2

        cases = (
            ("materialize.request.extra", self.materialize.request_schema, request_extra),
            (
                "materialize.request.short_uuid",
                self.materialize.request_schema,
                request_short_uuid,
            ),
            (
                "materialize.request.empty_content",
                self.materialize.request_schema,
                request_empty_content,
            ),
            (
                "materialize.request.too_many_sources",
                self.materialize.request_schema,
                request_too_many_sources,
            ),
            (
                "materialize.request.too_much_evidence",
                self.materialize.request_schema,
                request_too_much_evidence,
            ),
            (
                "materialize.response.bad_local_ref",
                self.materialize.response_schema,
                response_bad_local_ref,
            ),
            (
                "materialize.response.too_many_bodies",
                self.materialize.response_schema,
                response_too_many_bodies,
            ),
            ("project.request.padded_store", self.project.request_schema, project_padded_store),
            (
                "project.request.too_many_deliveries",
                self.project.request_schema,
                project_too_many_deliveries,
            ),
            (
                "project.response.unknown_outcome",
                self.project.response_schema,
                project_unknown_outcome,
            ),
            (
                "project.response.too_many_acknowledgements",
                self.project.response_schema,
                project_too_many_acknowledgements,
            ),
        )
        for name, schema, payload in cases:
            with (
                self.subTest(name=name),
                self.assertRaises(CapabilityContractInstanceValidationError),
            ):
                validate_capability_contract_instance(
                    schema,
                    payload,
                    budget=VALIDATION_BUDGET,
                )

    def test_structural_superset_requires_separate_semantic_branch_validation(self) -> None:
        wrong_branch = _materialize_request(phase="propose")
        wrong_branch["canonical_evidence"] = [_canonical_evidence()]
        propose_request = _materialize_request(phase="propose")
        wrong_response_phase = _materialize_response(outcome="projection_ready")

        validate_capability_contract_instance(
            self.materialize.request_schema,
            wrong_branch,
            budget=VALIDATION_BUDGET,
        )
        with self.assertRaises(TestOnlyMemoryBranchValidationError):
            _validate_test_only_materialize_branch(wrong_branch, response=False)
        validate_capability_contract_instance(
            self.materialize.response_schema,
            wrong_response_phase,
            budget=VALIDATION_BUDGET,
        )
        with self.assertRaises(TestOnlyMemoryBranchValidationError):
            _validate_test_only_materialize_branch(
                wrong_response_phase,
                response=True,
                request=propose_request,
            )

    def test_project_structural_superset_requires_exact_semantic_branch_validation(
        self,
    ) -> None:
        readiness_request = _project_request(operation="readiness")
        deliver_request = _project_request(operation="deliver")

        readiness_with_delivery = deepcopy(readiness_request)
        readiness_with_delivery["deliveries"] = [_delivery()]
        deliver_without_delivery = deepcopy(deliver_request)
        deliver_without_delivery["deliveries"] = []
        mismatched_item_id = deepcopy(deliver_request)
        mismatched_item_id["deliveries"][0]["item_id"] = "item.other"
        mismatched_object_id = deepcopy(deliver_request)
        mismatched_object_id["deliveries"][0]["content_object_id"] = "0" * 64
        mismatched_materialization_event_id = deepcopy(deliver_request)
        mismatched_materialization_event_id["deliveries"][0]["materialization_event_id"] = (
            "event.memory.other"
        )

        wrong_response_operation = _project_response(
            operation="deliver",
            outcome="committed",
        )
        wrong_outcome_branch = _project_response(
            operation="readiness",
            outcome="committed",
        )
        wrong_acknowledgement_cardinality = _project_response(
            operation="deliver",
            outcome="committed",
        )
        wrong_acknowledgement_cardinality["acknowledgements"] = []
        wrong_store = _project_response(operation="deliver", outcome="committed")
        wrong_store["store_id"] = "memory.store.other"
        wrong_generation = _project_response(operation="deliver", outcome="committed")
        wrong_generation["generation_id"] = "memory.generation.other"
        wrong_acknowledgement_key = _project_response(
            operation="deliver",
            outcome="committed",
        )
        wrong_acknowledgement_key["acknowledgements"][0]["delivery_key"] = "sha256:" + "0" * 64
        wrong_acknowledgement_digest = _project_response(
            operation="deliver",
            outcome="committed",
        )
        wrong_acknowledgement_digest["acknowledgements"][0]["payload_digest"] = "sha256:" + "1" * 64
        unavailable_with_failed_facet = _project_response(
            operation="readiness",
            outcome="unavailable",
        )

        request_cases = (
            ("readiness_with_delivery", readiness_with_delivery),
            ("deliver_without_delivery", deliver_without_delivery),
            ("mismatched_item_id", mismatched_item_id),
            ("mismatched_object_id", mismatched_object_id),
            (
                "mismatched_materialization_event_id",
                mismatched_materialization_event_id,
            ),
        )
        for name, payload in request_cases:
            with self.subTest(name=name):
                validate_capability_contract_instance(
                    self.project.request_schema,
                    payload,
                    budget=VALIDATION_BUDGET,
                )
                with self.assertRaises(TestOnlyMemoryBranchValidationError):
                    _validate_test_only_project_branch(payload, response=False)

        response_cases = (
            (
                "wrong_operation",
                readiness_request,
                wrong_response_operation,
                "known_committed",
            ),
            (
                "wrong_outcome",
                readiness_request,
                wrong_outcome_branch,
                "known_committed",
            ),
            (
                "wrong_acknowledgement_cardinality",
                deliver_request,
                wrong_acknowledgement_cardinality,
                "known_committed",
            ),
            ("wrong_store", deliver_request, wrong_store, "known_committed"),
            (
                "wrong_generation",
                deliver_request,
                wrong_generation,
                "known_committed",
            ),
            (
                "wrong_acknowledgement_key",
                deliver_request,
                wrong_acknowledgement_key,
                "known_committed",
            ),
            (
                "wrong_acknowledgement_digest",
                deliver_request,
                wrong_acknowledgement_digest,
                "known_committed",
            ),
            (
                "unavailable_with_failed_facet",
                readiness_request,
                unavailable_with_failed_facet,
                "known_no_commit",
            ),
        )
        for name, request, payload, facet_state in response_cases:
            with self.subTest(name=name):
                validate_capability_contract_instance(
                    self.project.response_schema,
                    payload,
                    budget=VALIDATION_BUDGET,
                )
                with self.assertRaises(TestOnlyMemoryBranchValidationError):
                    _validate_test_only_project_branch(
                        payload,
                        response=True,
                        request=request,
                        facet_state=facet_state,
                    )

    def test_fixture_has_no_production_manifest_runtime_or_rejected_memory_authority(
        self,
    ) -> None:
        contract_ids = {"memory.materialize.v1", "memory.project.v1"}
        for manifest_path in sorted((PROJECT_ROOT / "plugins").rglob("plugin.json")):
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            declared = {
                contract["contract_id"]
                for contract in manifest.get("capabilities", {}).get("contracts", [])
            }
            self.assertTrue(
                contract_ids.isdisjoint(declared),
                f"pre-acceptance Memory package leaked into {manifest_path}",
            )

        production_sources = tuple((PROJECT_ROOT / "branespace").rglob("*.py")) + tuple(
            (PROJECT_ROOT / "plugins").rglob("*.py")
        )
        fixture_imports = [
            path
            for path in production_sources
            if "capability_contract_fixture" in path.read_text(encoding="utf-8")
        ]
        self.assertEqual(fixture_imports, [])

        kernel_root = PROJECT_ROOT / "branespace" / "kernel"
        kernel_capability_authority = [
            path.relative_to(kernel_root)
            for path in kernel_root.rglob("*.py")
            if any(
                token in path.read_text(encoding="utf-8")
                for token in ("memory.materialize", "memory.project")
            )
        ]
        self.assertEqual(kernel_capability_authority, [])

    @staticmethod
    def _derived_digests(package: CapabilityContractPackage) -> dict[str, str]:
        return {
            "semantic_profile": capability_semantic_profile_digest(
                steward_plugin_id=MEMORY_STEWARD_PLUGIN_ID,
                capability_name=package.capability_name,
                profile=package.semantic_profile,
            ),
            "request_schema": capability_contract_schema_digest(
                steward_plugin_id=MEMORY_STEWARD_PLUGIN_ID,
                capability_name=package.capability_name,
                schema_role="request",
                schema=package.request_schema,
            ),
            "response_schema": capability_contract_schema_digest(
                steward_plugin_id=MEMORY_STEWARD_PLUGIN_ID,
                capability_name=package.capability_name,
                schema_role="response",
                schema=package.response_schema,
            ),
            "package": capability_contract_digest(
                steward_plugin_id=MEMORY_STEWARD_PLUGIN_ID,
                package=package,
            ),
        }

    @staticmethod
    def _documented_digest_row(contract_id: str, digests: dict[str, str]) -> str:
        return (
            f"| `{contract_id}` | `{digests['semantic_profile']}` | "
            f"`{digests['request_schema']}` | `{digests['response_schema']}` | "
            f"`{digests['package']}` |"
        )


if __name__ == "__main__":
    unittest.main()
