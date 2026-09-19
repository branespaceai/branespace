from __future__ import annotations

import copy
import hashlib
import inspect
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from branespace.app.runtime.plugins.artifacts import (
    snapshot_plugin_runtime_artifact_stage,
)
from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.construction_flows.operator_invocations import (
    _ConstructionOperatorRequestEnvelope,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import initialize_database
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID,
    validate_agent_run_sequential_response_transform_response_payload,
)
from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
)
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from tests.support.plugins.catalog import (
    CONFORMANCE_PLUGIN_SOURCE_ROOT,
    PLUGIN_SOURCE_ROOTS,
)

PLUGIN_ROOT = CONFORMANCE_PLUGIN_SOURCE_ROOT
PLUGIN_DIRECTORY = PLUGIN_ROOT / "provider.public_text_link_filter"
RUNTIME_PATH = PLUGIN_DIRECTORY / "public_text_link_filter_provider.py"
PLUGIN_ID = "ai.branespace.provider.public_text_link_filter"
PROVIDER_ID = "ai.branespace.provider.public_text_link_filter.default"
FIXED_ERROR = "invalid public text link-filter request"
VALIDATION_BUDGET = CapabilityContractInstanceValidationBudget(
    max_nodes=64,
    max_depth=8,
    max_string_utf8_bytes=4_096,
    max_array_items=16,
    max_integer_bits=64,
)


@dataclass(frozen=True)
class _Request:
    payload: object


class PublicTextLinkFilterProviderRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._temporary = tempfile.TemporaryDirectory()
        cls.app_home = ensure_home(Path(cls._temporary.name) / ".branespace")
        initialize_database(cls.app_home)
        install_plugin(
            home=cls.app_home,
            plugin_id=PLUGIN_ID,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id="test-user",
        )
        enable_plugin(
            home=cls.app_home,
            plugin_id=PLUGIN_ID,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id="test-user",
        )
        activation = activate_plugin(
            home=cls.app_home,
            plugin_id=PLUGIN_ID,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id="test-user",
        )
        if not activation.activated:
            raise AssertionError(
                f"public text link-filter activation failed: {activation.failure_detail}"
            )
        cls.runtime = load_plugin_runtime_providers(
            home=cls.app_home,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        )
        cls.provider = _only(
            cls.runtime.active_capabilities.descriptors(),
            lambda value: value.provider_id == PROVIDER_ID,
        )
        cls.handler_reference = _only(
            cls.runtime.provider_handlers,
            lambda value: value.provider_id == PROVIDER_ID,
        )
        cls.provider_error_type = inspect.unwrap(cls.handler_reference.handler).__globals__[
            "PublicTextLinkFilterProviderError"
        ]
        cls.sidecar = _only(
            cls.runtime.provider_contract_sidecars,
            lambda value: value.provider_id == PROVIDER_ID,
        )
        cls.runtime_identity = _only(
            cls.runtime.activated_manifest_digests,
            lambda value: value.plugin_id == PLUGIN_ID,
        )
        discovery = discover_source_plugins(PLUGIN_SOURCE_ROOTS)
        cls.source_record = _only(
            discovery.records,
            lambda value: value.manifest.id == PLUGIN_ID,
        )
        catalog = DeclaredCapabilityContractCatalog.from_source_records(discovery.records)
        cls.package = _only(
            catalog.packages(),
            lambda value: (
                value.declared_steward_plugin_id
                == AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID
                and value.contract_id == AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID
            ),
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._temporary.cleanup()

    def test_normal_registration_publishes_exact_contextless_runtime_and_sidecar(self) -> None:
        self.assertEqual(
            (
                self.provider.provider_plugin_id,
                self.provider.capability_name,
                self.provider.risk_class,
            ),
            (
                PLUGIN_ID,
                AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
                RiskClass.HIGH,
            ),
        )
        self.assertEqual(self.handler_reference.provider_plugin_id, PLUGIN_ID)
        self.assertEqual(
            self.handler_reference.capability_name,
            AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
        )
        self.assertFalse(self.handler_reference.accepts_context)
        self.assertEqual(
            tuple(inspect.signature(self.handler_reference.handler).parameters),
            ("request",),
        )
        self.assertFalse(inspect.iscoroutinefunction(self.handler_reference.handler))
        self.assertFalse(inspect.isgeneratorfunction(self.handler_reference.handler))
        self.assertFalse(inspect.isasyncgenfunction(self.handler_reference.handler))
        self.assertEqual(
            (
                self.sidecar.provider_plugin_id,
                self.sidecar.capability_name,
                self.sidecar.steward_plugin_id,
                self.sidecar.contract_id,
                self.sidecar.contract_digest,
            ),
            (
                PLUGIN_ID,
                AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
                AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID,
                AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
                AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
            ),
        )
        self.assertEqual(
            self.sidecar.activated_manifest_digest,
            self.runtime_identity.manifest_digest,
        )
        self.assertEqual(
            self.sidecar.runtime_artifact_revision,
            self.runtime_identity.runtime_artifact_revision,
        )
        self.assertEqual(
            self.runtime_identity.manifest_digest,
            manifest_contract_digest(self.source_record.manifest),
        )

    def test_activation_pins_the_one_exact_reviewed_runtime_artifact(self) -> None:
        revision = self.runtime_identity.runtime_artifact_revision
        self.assertIsNotNone(revision)
        assert revision is not None
        snapshot = snapshot_plugin_runtime_artifact_stage(
            app_home=self.app_home,
            plugin_id=PLUGIN_ID,
            runtime_artifact_revision=revision,
        )
        source_bytes = RUNTIME_PATH.read_bytes()

        self.assertEqual(snapshot.plugin_id, PLUGIN_ID)
        self.assertEqual(snapshot.runtime_artifact_revision, revision)
        self.assertEqual(len(snapshot.artifacts), 1)
        artifact = snapshot.artifacts[0]
        self.assertEqual(artifact.path, "public_text_link_filter_provider.py")
        self.assertFalse(artifact.executable)
        self.assertEqual(artifact.size_bytes, len(source_bytes))
        self.assertEqual(
            artifact.content_digest,
            "sha256:" + hashlib.sha256(source_bytes).hexdigest(),
        )
        self.assertEqual(
            snapshot.contents,
            (("public_text_link_filter_provider.py", source_bytes),),
        )

    def test_registered_handler_replaces_only_the_exact_lexical_spans_deterministically(
        self,
    ) -> None:
        payload = {
            "schema_version": 1,
            "blocks": [
                {
                    "type": "text",
                    "text": (
                        "A <https://one.example/a?b=1> B "
                        "'HTTP://TWO.example/x' C ftp://stay.example D http://"
                    ),
                },
                {
                    "type": "text",
                    "text": (
                        "prefixhttps://embedded.example/x and https://maximal.example/path, after"
                    ),
                },
            ],
        }
        request = _construction_request(payload)

        first = self.handler_reference.handler(request)
        second = self.handler_reference.handler(request)

        expected = {
            "schema_version": 1,
            "blocks": [
                {
                    "type": "text",
                    "text": (
                        "A <[link removed]> B '[link removed]' C ftp://stay.example D http://"
                    ),
                },
                {
                    "type": "text",
                    "text": "prefix[link removed] and [link removed] after",
                },
            ],
        }
        self.assertEqual(first, expected)
        self.assertEqual(second, expected)
        self.assertIsNot(first, second)
        self.assertIsNot(first["blocks"], second["blocks"])
        self.assertEqual(
            validate_agent_run_sequential_response_transform_response_payload(first),
            expected,
        )
        validate_capability_contract_instance(
            self.package.response_schema,
            first,
            budget=VALIDATION_BUDGET,
        )

    def test_handler_returns_fresh_values_and_never_mutates_mutable_input(self) -> None:
        payload = {
            "schema_version": 1,
            "blocks": [
                {"type": "text", "text": "keep"},
                {"type": "text", "text": "replace https://example.test/path"},
            ],
        }
        before = copy.deepcopy(payload)

        response = self.handler_reference.handler(_Request(payload))

        self.assertEqual(payload, before)
        self.assertIsNot(response, payload)
        self.assertIsNot(response["blocks"], payload["blocks"])
        for response_block, input_block in zip(
            response["blocks"],
            payload["blocks"],
            strict=True,
        ):
            self.assertIsNot(response_block, input_block)
        self.assertEqual(
            response,
            {
                "schema_version": 1,
                "blocks": [
                    {"type": "text", "text": "keep"},
                    {"type": "text", "text": "replace [link removed]"},
                ],
            },
        )

    def test_invalid_inputs_and_oversized_replacement_fail_closed_content_free(self) -> None:
        sensitive = "private-candidate-token"
        invalid_requests = (
            object(),
            _Request(None),
            _Request({"schema_version": 1}),
            _Request({"schema_version": 1, "blocks": [], "extra": sensitive}),
            _Request({"schema_version": 1, "blocks": [], "configuration": {}}),
            _Request({"schema_version": True, "blocks": []}),
            _Request({"schema_version": 2, "blocks": []}),
            _Request({"schema_version": 1, "blocks": "not-an-array"}),
            _Request({"schema_version": 1, "blocks": [{}]}),
            _Request(
                {
                    "schema_version": 1,
                    "blocks": [{"type": "image", "text": sensitive}],
                }
            ),
            _Request(
                {
                    "schema_version": 1,
                    "blocks": [{"type": "text", "text": ""}],
                }
            ),
            _Request(
                {
                    "schema_version": 1,
                    "blocks": [{"type": "text", "text": "\ud800"}],
                }
            ),
            _Request(
                {
                    "schema_version": 1,
                    "blocks": [{"type": "text", "text": "x"} for _ in range(4_097)],
                }
            ),
            _Request(
                {
                    "schema_version": 1,
                    "blocks": [
                        {
                            "type": "text",
                            "text": " ".join("http://a" for _ in range(80_000)),
                        }
                    ],
                }
            ),
        )

        for index, request in enumerate(invalid_requests):
            with self.subTest(index=index):
                with self.assertRaises(self.provider_error_type) as raised:
                    self.handler_reference.handler(request)
                self.assertIs(type(raised.exception), self.provider_error_type)
                self.assertEqual(str(raised.exception), FIXED_ERROR)
                self.assertNotIn(sensitive, str(raised.exception))
                self.assertNotIn(sensitive, repr(raised.exception))
                self.assertIsNone(raised.exception.__cause__)

    def test_empty_subject_is_a_deterministic_fresh_valid_replacement(self) -> None:
        request = _construction_request({"schema_version": 1, "blocks": []})

        first = self.handler_reference.handler(request)
        second = self.handler_reference.handler(request)

        self.assertEqual(first, {"schema_version": 1, "blocks": []})
        self.assertEqual(second, first)
        self.assertIsNot(first, second)
        self.assertIsNot(first["blocks"], second["blocks"])

    def test_provider_explicitly_exposes_no_semantic_safety_guarantee(self) -> None:
        globals_ = inspect.unwrap(self.handler_reference.handler).__globals__

        self.assertIs(
            globals_["PUBLIC_TEXT_LINK_FILTER_PROVIDES_SEMANTIC_SAFETY_GUARANTEE"],
            False,
        )
        self.assertEqual(
            globals_["PUBLIC_TEXT_LINK_FILTER_REPLACEMENT"],
            "[link removed]",
        )


def _construction_request(
    payload: dict[str, object],
) -> _ConstructionOperatorRequestEnvelope:
    blocks = payload["blocks"]
    if not isinstance(blocks, list):
        raise AssertionError("test construction payload blocks must be a list")
    return _ConstructionOperatorRequestEnvelope(
        payload=MappingProxyType(
            {
                "schema_version": payload["schema_version"],
                "blocks": FrozenJsonArray(iter(MappingProxyType(dict(block)) for block in blocks)),
            }
        )
    )


def _only(values, predicate):
    matches = tuple(value for value in values if predicate(value))
    if len(matches) != 1:
        raise AssertionError(f"expected exactly one matching value, got {len(matches)}")
    return matches[0]


if __name__ == "__main__":
    unittest.main()
