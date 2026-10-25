"""Closed routing values, SDK identity, and inert steward discovery."""

import copy
import inspect
import unittest
from collections.abc import Mapping

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.kernel.domain.agents.routing import contract
from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
)
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractInstanceValidationError,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from branespace.plugin_api.contracts.profile import routing_v1 as public
from branespace.plugin_api.runtime.profile_routing_v1 import ProfileRoutingContextV1
from tools.repository.repository_paths import REPOSITORY_ROOT


def request_payload():
    return {
        "schema_version": 1,
        "task_text": "Review the submitted document.",
        "history_handle": "history",
        "task_handle": "task",
        "candidates": [
            {"alias": "basic", "label": "Basic", "description": "Explain or summarize."},
            {"alias": "agent", "label": "Agent", "description": "Perform approved actions."},
        ],
        "attachments": [{"media_type": "application/pdf", "size_bytes": 256}],
        "previous_alias": "basic",
    }


def response_payload(outcome="selected", target="basic"):
    return {"schema_version": 1, "outcome": outcome, "target_alias": target}


class ProfileRoutingValueTests(unittest.TestCase):
    def test_sdk_exports_exact_values_without_host_or_dispatch_authority(self):
        self.assertIs(public.ProfileRoutingRequest, contract.ProfileRoutingRequest)
        self.assertIs(public.ProfileRoutingResponse, contract.ProfileRoutingResponse)
        self.assertIs(public.PROFILE_ROUTING_REQUIRED_RISK_CLASS, RiskClass.HIGH)
        self.assertEqual(
            {name for name in vars(ProfileRoutingContextV1) if not name.startswith("_")},
            {"plugin_settings", "classifier_available", "invoke_bound_classifier"},
        )

    def test_classifier_callback_has_only_an_optional_keyword_generation_limit(self):
        signature = inspect.signature(ProfileRoutingContextV1.invoke_bound_classifier)
        self.assertEqual(
            tuple(signature.parameters), ("self", "instructions", "layout", "max_output_tokens")
        )
        self.assertEqual(
            signature.parameters["instructions"].kind, inspect.Parameter.POSITIONAL_ONLY
        )
        limit = signature.parameters["max_output_tokens"]
        self.assertEqual(limit.kind, inspect.Parameter.KEYWORD_ONLY)
        self.assertIsNone(limit.default)
        self.assertNotIn(
            "max_output_tokens",
            signature.bind(object(), "Classify.", layout=("history", "task")).arguments,
        )
        for value in (None, 1024):
            self.assertEqual(
                signature.bind(
                    object(), "Classify.", layout=("history", "task"), max_output_tokens=value
                ).arguments["max_output_tokens"],
                value,
            )
        with self.assertRaises(TypeError):
            signature.bind(object(), "Classify.", 1024)
        for override in ("provider_id", "model_id", "result_schema", "max_result_bytes"):
            with self.subTest(override=override), self.assertRaises(TypeError):
                signature.bind(object(), "Classify.", **{override: "unbound override"})

    def test_request_and_response_are_detached_and_do_not_print_private_material(self):
        payload = request_payload()
        request = public.ProfileRoutingRequest(payload)
        payload["candidates"][0]["label"] = "Changed"
        self.assertEqual(request.candidates[0]["label"], "Basic")
        self.assertEqual(request.task_text, "Review the submitted document.")
        self.assertEqual(request.history_handle, "history")
        self.assertEqual(request.previous_alias, "basic")
        self.assertEqual(request.attachments[0]["size_bytes"], 256)
        with self.assertRaises(TypeError):
            request.candidates[0]["label"] = "Mutated"
        response = public.ProfileRoutingResponse.from_payload(response_payload())
        self.assertEqual((response.outcome, response.target_alias), ("selected", "basic"))
        self.assertNotIn(request.task_text, repr(request))
        self.assertNotIn(request.history_handle, repr(request))
        self.assertNotIn("basic", repr(response))

    def test_selected_membership_and_uncertain_empty_target_are_exact(self):
        request = public.ProfileRoutingRequest(request_payload())
        for response in (response_payload(), response_payload("uncertain", "")):
            public.validate_profile_routing_response_for_request(
                request, public.ProfileRoutingResponse(response)
            )
        with self.assertRaises(public.ProfileRoutingContractValidationError):
            public.validate_profile_routing_response_for_request(
                request, public.ProfileRoutingResponse(response_payload(target="invented"))
            )
        for response in (
            response_payload("selected", ""),
            response_payload("uncertain", "basic"),
            response_payload("failed", ""),
            response_payload() | {"reasoning": "Not a decision fact"},
            response_payload() | {"schema_version": True},
            response_payload() | {"target_alias": None},
        ):
            with (
                self.subTest(response=response),
                self.assertRaises(public.ProfileRoutingContractValidationError),
            ):
                public.ProfileRoutingResponse(response)

    def test_candidate_membership_cannot_be_bypassed_by_nominal_dto_tampering(self):
        request = public.ProfileRoutingRequest(request_payload())
        response = public.ProfileRoutingResponse(response_payload())
        object.__setattr__(response, "payload", response_payload("uncertain", "basic"))
        with self.assertRaises(public.ProfileRoutingContractValidationError):
            public.validate_profile_routing_response_for_request(request, response)
        with self.assertRaises(public.ProfileRoutingContractValidationError):
            public.validate_profile_routing_response_for_request(request.payload, response)

    def test_all_objects_are_closed_and_nonfinite_values_are_rejected(self):
        values = [request_payload() | {"profile_id": "not-disclosed"}]
        for field, extra in (("candidates", "profile_id"), ("attachments", "path")):
            value = request_payload()
            value[field][0][extra] = "not-disclosed"
            values.append(value)
        for number in (float("nan"), float("inf"), -float("inf"), True, -1, 16_777_217):
            value = request_payload()
            value["attachments"][0]["size_bytes"] = number
            values.append(value)
        values += [request_payload() | {"schema_version": True}]
        for value in values:
            with (
                self.subTest(value=value),
                self.assertRaises(public.ProfileRoutingContractValidationError),
            ):
                public.ProfileRoutingRequest(value)

    def test_candidate_and_previous_alias_sets_are_bounded_and_exact(self):
        value = request_payload()
        value["candidates"] = [
            {"alias": str(i), "label": "Candidate", "description": ""} for i in range(32)
        ]
        value["previous_alias"] = "31"
        public.ProfileRoutingRequest(value)
        for candidates, previous in (
            ([], ""),
            (value["candidates"] + [value["candidates"][0]], "31"),
            ([value["candidates"][0]] * 2, "0"),
            (value["candidates"], "missing"),
            (value["candidates"], None),
        ):
            with (
                self.subTest(previous=previous),
                self.assertRaises(public.ProfileRoutingContractValidationError),
            ):
                public.ProfileRoutingRequest(
                    value | {"candidates": candidates, "previous_alias": previous}
                )

    def test_unicode_byte_limits_do_not_truncate_or_use_character_count_only(self):
        for field, maximum in (("task_text", 262_144), ("history_handle", 128)):
            value = request_payload() | {field: "é" * (maximum // 2)}
            public.ProfileRoutingRequest(value)
            with self.assertRaises(public.ProfileRoutingContractValidationError):
                public.ProfileRoutingRequest(value | {field: value[field] + "é"})
        for field, maximum in (("alias", 64), ("label", 128), ("description", 4_096)):
            value = request_payload() | {"previous_alias": ""}
            value["candidates"][0][field] = "é" * (maximum // 2)
            public.ProfileRoutingRequest(value)
            value["candidates"][0][field] += "é"
            with self.assertRaises(public.ProfileRoutingContractValidationError):
                public.ProfileRoutingRequest(value)
        for alias in ("", " leading", "trailing\u00a0", "\ud800", 1):
            with (
                self.subTest(alias=repr(alias)),
                self.assertRaises(public.ProfileRoutingContractValidationError),
            ):
                public.validate_profile_routing_alias(alias)

    def test_image_only_task_is_valid_but_context_alone_cannot_supply_a_task(self):
        for text in ("", " \n\t"):
            value = request_payload() | {"task_text": text}
            public.ProfileRoutingRequest(value)
            with self.assertRaises(public.ProfileRoutingContractValidationError):
                public.ProfileRoutingRequest(value | {"attachments": []})

    def test_attachment_count_and_contextual_byte_limits_apply_to_metadata(self):
        value = request_payload()
        attachment = {"media_type": "image/png", "size_bytes": 2_097_152}
        public.ProfileRoutingRequest(value | {"attachments": [attachment] * 8})
        for attachments in (
            [attachment] * 9,
            [{"media_type": "image/png", "size_bytes": 16_777_216}] * 2,
            [{"media_type": "é" * 64, "size_bytes": 1}],
            [{"media_type": "", "size_bytes": 1}],
        ):
            with (
                self.subTest(attachments=attachments),
                self.assertRaises(public.ProfileRoutingContractValidationError),
            ):
                public.ProfileRoutingRequest(value | {"attachments": attachments})

    def test_classifier_prompt_is_bounded_without_normalization(self):
        for prompt in (" classify this \n", "é" * 262_145):
            self.assertEqual(public.validate_profile_routing_classifier_prompt(prompt), prompt)
        for prompt in ("", " \n", "\ud800", b"bytes", None):
            with (
                self.subTest(kind=type(prompt)),
                self.assertRaises(public.ProfileRoutingContractValidationError),
            ):
                public.validate_profile_routing_classifier_prompt(prompt)

    def test_hostile_mapping_is_closed_without_exception_prose_disclosure(self):
        class Broken(Mapping):
            def __iter__(self):
                raise RuntimeError("PRIVATE_MATERIAL")

            def __len__(self):
                return 1

            def __getitem__(self, key):
                raise RuntimeError("PRIVATE_MATERIAL")

        with self.assertRaises(public.ProfileRoutingContractValidationError) as raised:
            public.ProfileRoutingRequest(Broken())
        self.assertNotIn("PRIVATE_MATERIAL", str(raised.exception))
        self.assertTrue(raised.exception.__suppress_context__)


class ProfileRoutingStewardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.discovery = discover_source_plugins((REPOSITORY_ROOT / "plugins",))
        catalog = DeclaredCapabilityContractCatalog.from_source_records(cls.discovery.records)
        cls.package = next(
            item
            for item in catalog.packages()
            if item.contract_id == public.PROFILE_ROUTING_CONTRACT_ID
        )

    def test_inert_steward_declares_exact_current_contract(self):
        self.assertEqual(self.discovery.errors, ())
        self.assertEqual(self.discovery.conflicts, ())
        self.assertEqual(self.package.contract_digest, public.PROFILE_ROUTING_CONTRACT_DIGEST)
        self.assertEqual(self.package.capability_name, public.PROFILE_ROUTING_CAPABILITY_NAME)
        self.assertEqual(self.package.request_schema_id, public.PROFILE_ROUTING_REQUEST_SCHEMA_ID)
        self.assertEqual(self.package.response_schema_id, public.PROFILE_ROUTING_RESPONSE_SCHEMA_ID)
        manifest = next(
            item.manifest
            for item in self.discovery.records
            if item.manifest.id == public.PROFILE_ROUTING_CONTRACT_STEWARD_PLUGIN_ID
        )
        self.assertEqual(manifest.version, "0.1.3")
        self.assertEqual(manifest.entrypoints, {})
        self.assertEqual(manifest.capabilities.provides, ())
        self.assertEqual(manifest.capabilities.requires, ())
        self.assertEqual(manifest.runtime_artifacts, ())
        self.assertEqual(manifest.migrations, ())

    def test_declared_schema_admits_values_and_rejects_unknown_fields(self):
        budget = CapabilityContractInstanceValidationBudget(2048, 16, 600_000, 128, 64)
        for schema, payload in (
            (self.package.request_schema, request_payload()),
            (self.package.response_schema, response_payload()),
            (self.package.response_schema, response_payload("uncertain", "")),
        ):
            validate_capability_contract_instance(schema, payload, budget=budget)
            malformed = copy.deepcopy(payload) | {"extra": "not admitted"}
            with self.assertRaises(CapabilityContractInstanceValidationError):
                validate_capability_contract_instance(schema, malformed, budget=budget)
        self.assertEqual(
            to_json_compatible(public.ProfileRoutingRequest(request_payload()).payload),
            request_payload(),
        )
