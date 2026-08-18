from __future__ import annotations

import hashlib
import json
import unittest
from copy import deepcopy
from typing import Any

from branespace.app.runtime.plugin_sources import discover_source_plugins
from branespace.kernel.domain.agents.agent_run_contracts import (
    AgentRunContractValidationError,
    validate_agent_run_provider_result_payload,
    validate_agent_run_request_payload,
)
from branespace.kernel.domain.agents.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_REQUEST_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_RESPONSE_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_SEMANTIC_PROFILE_ID,
)
from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
)
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractInstanceValidationError,
)
from branespace.kernel.services.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from tools.repository_paths import REPOSITORY_ROOT

PLUGIN_ROOT = REPOSITORY_ROOT / "plugins"
MANIFEST_PATH = PLUGIN_ROOT / "core.agent_runtime" / "plugin.json"
STEWARD_PLUGIN_ID = "ai.branespace.core.agent_runtime"
CONTRACT_ID = "agent.run.sequential.trusted_host.v1"
TRANSFORM_CONTRACT_ID = "agent.run.sequential.response.transform.public_text.v1"

SEMANTIC_PROFILE_DIGEST = "sha256:fd5db7a7677f9583533356b0f91fb7523ab7894408b7a91b1859aa3bc8664a30"
REQUEST_SCHEMA_DIGEST = "sha256:b02da89f694c594b3849398eb1e2f42baa95e9e7f3b629cb3bb7cf419bb7672e"
RESPONSE_SCHEMA_DIGEST = "sha256:90b957e4e57683ab7a47983d34e295988913642f4e01d333a5acc19c6ad28d70"
CONTRACT_DIGEST = "sha256:883ffc246d1113340401a1b9c247f646a09d92690706aeab518eb538b6d02bf6"

TRANSFORM_SEMANTIC_PROFILE_DIGEST = (
    "sha256:422c56f5c3ca02a73402e67435112f0375b45a6747bec52e51b2c3abfd1ffcde"
)
TRANSFORM_REQUEST_SCHEMA_DIGEST = (
    "sha256:750f2b313471a0c8eb28576af2e55e73e49230c7d863e3aaaef5ca1dbb95e854"
)
TRANSFORM_RESPONSE_SCHEMA_DIGEST = (
    "sha256:175d73f65fef7828582f320264a276a0c0a43dfa01f8438dcefb0f828d73fcbe"
)
TRANSFORM_CONTRACT_DIGEST = (
    "sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b"
)

TRANSFORM_DECLARED_SCHEMA = {
    "type": "object",
    "properties": {
        "schema_version": {"type": "integer", "const": 1},
        "blocks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "const": "text"},
                    "text": {"type": "string", "minLength": 1},
                },
                "required": ["type", "text"],
                "additionalProperties": False,
            },
            "maxItems": 4_096,
        },
    },
    "required": ["schema_version", "blocks"],
    "additionalProperties": False,
}

VALIDATION_BUDGET = CapabilityContractInstanceValidationBudget(
    max_nodes=20_000,
    max_depth=32,
    max_string_utf8_bytes=2_097_152,
    max_array_items=10_000,
    max_integer_bits=1_024,
)


class SequentialAgentCapabilityContractPackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.raw_manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        discovery = discover_source_plugins((PLUGIN_ROOT,))
        cls.discovery = discovery
        cls.manifest = next(
            record.manifest
            for record in discovery.records
            if record.manifest.id == STEWARD_PLUGIN_ID
        )
        catalog = DeclaredCapabilityContractCatalog.from_source_records(discovery.records)
        cls.package = next(
            package
            for package in catalog.packages()
            if package.declared_steward_plugin_id == STEWARD_PLUGIN_ID
            and package.contract_id == CONTRACT_ID
        )
        cls.transform_package = next(
            package
            for package in catalog.packages()
            if package.declared_steward_plugin_id == STEWARD_PLUGIN_ID
            and package.contract_id == TRANSFORM_CONTRACT_ID
        )

    def test_steward_manifest_publishes_two_inert_exact_packages(self) -> None:
        self.assertEqual(self.discovery.errors, ())
        self.assertEqual(self.discovery.conflicts, ())
        self.assertEqual(self.manifest.version, "0.1.4")
        self.assertEqual(self.manifest.entrypoints, {})
        self.assertEqual(self.manifest.capabilities.provides, ())
        self.assertEqual(self.manifest.capabilities.requires, ())
        self.assertEqual(
            tuple(package.contract_id for package in self.manifest.capabilities.contracts),
            (CONTRACT_ID, TRANSFORM_CONTRACT_ID),
        )
        self.assertEqual(self.package.capability_name, "agent.run")
        self.assertEqual(
            self.package.profile_id,
            "agent.run.semantics.sequential.trusted_host.v1",
        )
        self.assertEqual(self.package.request_schema_id, "agent.run.request.v1")
        self.assertEqual(self.package.response_schema_id, "agent.run.provider_result.v1")

        self.assertEqual(
            self.transform_package.declared_steward_plugin_id,
            AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID,
        )
        self.assertEqual(
            self.transform_package.capability_name,
            AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
        )
        self.assertEqual(
            self.transform_package.contract_id,
            AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
        )
        self.assertEqual(
            self.transform_package.profile_id,
            AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_SEMANTIC_PROFILE_ID,
        )
        self.assertEqual(
            self.transform_package.request_schema_id,
            AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_REQUEST_SCHEMA_ID,
        )
        self.assertEqual(
            self.transform_package.response_schema_id,
            AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_RESPONSE_SCHEMA_ID,
        )

    def test_literal_digests_match_independent_standard_library_reproduction(self) -> None:
        raw_package = self.raw_manifest["capabilities"]["contracts"][0]
        independently_reproduced = _independent_digest_vector(
            steward_plugin_id=STEWARD_PLUGIN_ID,
            package=raw_package,
        )

        self.assertEqual(
            independently_reproduced,
            {
                "semantic_profile": SEMANTIC_PROFILE_DIGEST,
                "request_schema": REQUEST_SCHEMA_DIGEST,
                "response_schema": RESPONSE_SCHEMA_DIGEST,
                "package": CONTRACT_DIGEST,
            },
        )
        self.assertEqual(self.package.semantic_profile_digest, SEMANTIC_PROFILE_DIGEST)
        self.assertEqual(self.package.request_schema_digest, REQUEST_SCHEMA_DIGEST)
        self.assertEqual(self.package.response_schema_digest, RESPONSE_SCHEMA_DIGEST)
        self.assertEqual(self.package.contract_digest, CONTRACT_DIGEST)

    def test_transform_literal_digests_match_independent_reproduction(self) -> None:
        raw_package = next(
            package
            for package in self.raw_manifest["capabilities"]["contracts"]
            if package["contract_id"] == TRANSFORM_CONTRACT_ID
        )
        independently_reproduced = _independent_digest_vector(
            steward_plugin_id=STEWARD_PLUGIN_ID,
            package=raw_package,
        )

        self.assertEqual(
            independently_reproduced,
            {
                "semantic_profile": TRANSFORM_SEMANTIC_PROFILE_DIGEST,
                "request_schema": TRANSFORM_REQUEST_SCHEMA_DIGEST,
                "response_schema": TRANSFORM_RESPONSE_SCHEMA_DIGEST,
                "package": TRANSFORM_CONTRACT_DIGEST,
            },
        )
        self.assertEqual(
            self.transform_package.semantic_profile_digest,
            TRANSFORM_SEMANTIC_PROFILE_DIGEST,
        )
        self.assertEqual(
            self.transform_package.request_schema_digest,
            TRANSFORM_REQUEST_SCHEMA_DIGEST,
        )
        self.assertEqual(
            self.transform_package.response_schema_digest,
            TRANSFORM_RESPONSE_SCHEMA_DIGEST,
        )
        self.assertEqual(
            self.transform_package.contract_digest,
            AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
        )

    def test_transform_semantics_use_exact_media_type_and_lf_text(self) -> None:
        document = self.transform_package.semantic_profile_document

        self.assertEqual(
            self.transform_package.media_type,
            "text/markdown;charset=utf-8",
        )
        self.assertTrue(
            document.startswith(
                "# agent.run.sequential.response.transform.semantics.public_text.v1\n\n"
            )
        )
        self.assertNotIn("\r", document)
        self.assertFalse(document.endswith("\n"))

    def test_transform_declared_request_and_response_schema_objects_are_exact(
        self,
    ) -> None:
        raw_package = next(
            package
            for package in self.raw_manifest["capabilities"]["contracts"]
            if package["contract_id"] == TRANSFORM_CONTRACT_ID
        )

        self.assertEqual(
            raw_package["request_schema"]["schema"],
            TRANSFORM_DECLARED_SCHEMA,
        )
        self.assertEqual(
            raw_package["response_schema"]["schema"],
            TRANSFORM_DECLARED_SCHEMA,
        )

    def test_transform_request_and_response_schemas_accept_only_the_closed_shape(
        self,
    ) -> None:
        minimal = {"schema_version": 1, "blocks": []}
        maximum = {
            "schema_version": 1,
            "blocks": [{"type": "text", "text": "x"} for _ in range(4_096)],
        }
        cases = (
            (minimal, True),
            (
                {
                    "schema_version": 1,
                    "blocks": [
                        {"type": "text", "text": "first"},
                        {"type": "text", "text": "second"},
                    ],
                },
                True,
            ),
            (maximum, True),
            ({**minimal, "schema_version": 2}, False),
            ({"schema_version": 1}, False),
            ({"blocks": []}, False),
            ({**minimal, "configuration": {}}, False),
            (
                {
                    "schema_version": 1,
                    "blocks": [{"type": "image", "text": "wrong"}],
                },
                False,
            ),
            (
                {
                    "schema_version": 1,
                    "blocks": [{"type": "text", "text": ""}],
                },
                False,
            ),
            (
                {
                    "schema_version": 1,
                    "blocks": [{"type": "text", "text": "ok", "extra": None}],
                },
                False,
            ),
            (
                {
                    "schema_version": 1,
                    "blocks": [{"type": "text", "text": "\ud800"}],
                },
                False,
            ),
            (
                {
                    "schema_version": 1,
                    "blocks": [{"type": "text", "text": "x"} for _ in range(4_097)],
                },
                False,
            ),
            ([], False),
            (None, False),
        )

        self.assertEqual(
            self.transform_package.request_schema,
            self.transform_package.response_schema,
        )
        for schema_id, schema in (
            (
                self.transform_package.request_schema_id,
                self.transform_package.request_schema,
            ),
            (
                self.transform_package.response_schema_id,
                self.transform_package.response_schema,
            ),
        ):
            for payload, expected in cases:
                with self.subTest(schema=schema_id, payload_type=type(payload).__name__):
                    self.assertEqual(_schema_accepts(schema, payload), expected)

    def test_request_schema_matches_runtime_validator(self) -> None:
        minimal = {
            "schema_version": 1,
            "goal": [{"type": "text", "text": "complete the task"}],
        }
        cases = (
            (minimal, True),
            ({**minimal, "metadata": {}}, True),
            (
                {
                    "schema_version": 1,
                    "goal": [
                        {"type": "text", "text": "first"},
                        {"type": "text", "text": "second"},
                    ],
                },
                True,
            ),
            ({**minimal, "schema_version": 2}, False),
            ({"schema_version": 1, "goal": []}, False),
            ({"schema_version": 1}, False),
            ({**minimal, "metadata": {"route": "forbidden"}}, False),
            ({**minimal, "provider_id": "forbidden"}, False),
            (
                {
                    "schema_version": 1,
                    "goal": [{"type": "image", "text": "wrong"}],
                },
                False,
            ),
            (
                {
                    "schema_version": 1,
                    "goal": [{"type": "text", "text": ""}],
                },
                False,
            ),
            (
                {
                    "schema_version": 1,
                    "goal": [{"type": "text", "text": "ok", "extra": None}],
                },
                False,
            ),
            ([], False),
            (None, False),
        )
        self._assert_schema_matches_runtime_validator(
            schema=self.package.request_schema,
            validator=validate_agent_run_request_payload,
            cases=cases,
        )

    def test_provider_result_schema_matches_runtime_validator(self) -> None:
        minimal = {
            "schema_version": 1,
            "output": [{"type": "text", "text": "finished"}],
        }
        cases = (
            (minimal, True),
            (
                {
                    "schema_version": 1,
                    "output": [
                        {"type": "text", "text": "first"},
                        {"type": "text", "text": "second"},
                    ],
                },
                True,
            ),
            ({**minimal, "schema_version": 2}, False),
            ({"schema_version": 1, "output": []}, False),
            ({"schema_version": 1}, False),
            ({**minimal, "job_id": "forbidden"}, False),
            (
                {
                    "schema_version": 1,
                    "output": [{"type": "tool", "text": "wrong"}],
                },
                False,
            ),
            (
                {
                    "schema_version": 1,
                    "output": [{"type": "text", "text": ""}],
                },
                False,
            ),
            (
                {
                    "schema_version": 1,
                    "output": [{"type": "text", "text": "ok", "move_id": "forbidden"}],
                },
                False,
            ),
            ("not-an-object", False),
        )
        self._assert_schema_matches_runtime_validator(
            schema=self.package.response_schema,
            validator=validate_agent_run_provider_result_payload,
            cases=cases,
        )

    def _assert_schema_matches_runtime_validator(
        self,
        *,
        schema: Any,
        validator: Any,
        cases: tuple[tuple[Any, bool], ...],
    ) -> None:
        for payload, expected in cases:
            with self.subTest(payload=payload):
                runtime_accepted = _runtime_accepts(validator, payload)
                schema_accepted = _schema_accepts(schema, payload)
                self.assertEqual(runtime_accepted, expected)
                self.assertEqual(schema_accepted, expected)
                self.assertEqual(schema_accepted, runtime_accepted)


def _runtime_accepts(validator: Any, payload: Any) -> bool:
    try:
        validator(deepcopy(payload))
    except AgentRunContractValidationError:
        return False
    return True


def _schema_accepts(schema: Any, payload: Any) -> bool:
    try:
        validate_capability_contract_instance(
            schema,
            deepcopy(payload),
            budget=VALIDATION_BUDGET,
        )
    except CapabilityContractInstanceValidationError:
        return False
    return True


def _independent_digest_vector(
    *,
    steward_plugin_id: str,
    package: dict[str, Any],
) -> dict[str, str]:
    capability_name = package["capability_name"]
    profile = package["semantic_profile"]
    request_schema = package["request_schema"]
    response_schema = package["response_schema"]
    semantic_digest = _independent_digest(
        {
            "canonical_json_protocol": "branespace.canonical_json.v1",
            "digest_protocol": "branespace.capability_semantic_profile_digest.v1",
            "steward_plugin_id": steward_plugin_id,
            "capability_name": capability_name,
            "profile_id": profile["profile_id"],
            "media_type": profile["media_type"],
            "document": profile["document"],
        }
    )
    request_digest = _independent_schema_digest(
        steward_plugin_id=steward_plugin_id,
        capability_name=capability_name,
        schema_role="request",
        schema=request_schema,
    )
    response_digest = _independent_schema_digest(
        steward_plugin_id=steward_plugin_id,
        capability_name=capability_name,
        schema_role="response",
        schema=response_schema,
    )
    package_digest = _independent_digest(
        {
            "canonical_json_protocol": "branespace.canonical_json.v1",
            "digest_protocol": "branespace.capability_contract_digest.v1",
            "steward_plugin_id": steward_plugin_id,
            "contract_id": package["contract_id"],
            "capability_name": capability_name,
            "semantic_profile": {
                "profile_id": profile["profile_id"],
                "media_type": profile["media_type"],
                "semantic_profile_digest": semantic_digest,
            },
            "request_schema": {
                "schema_id": request_schema["schema_id"],
                "schema_language": request_schema["schema_language"],
                "schema_digest": request_digest,
            },
            "response_schema": {
                "schema_id": response_schema["schema_id"],
                "schema_language": response_schema["schema_language"],
                "schema_digest": response_digest,
            },
        }
    )
    return {
        "semantic_profile": semantic_digest,
        "request_schema": request_digest,
        "response_schema": response_digest,
        "package": package_digest,
    }


def _independent_schema_digest(
    *,
    steward_plugin_id: str,
    capability_name: str,
    schema_role: str,
    schema: dict[str, Any],
) -> str:
    return _independent_digest(
        {
            "canonical_json_protocol": "branespace.canonical_json.v1",
            "digest_protocol": "branespace.capability_contract_schema_digest.v1",
            "steward_plugin_id": steward_plugin_id,
            "capability_name": capability_name,
            "schema_role": schema_role,
            "schema_id": schema["schema_id"],
            "schema_language": schema["schema_language"],
            "schema": _independent_normalize_schema(schema["schema"]),
        }
    )


def _independent_normalize_schema(value: Any, *, parent_key: str | None = None) -> Any:
    if isinstance(value, dict):
        return {
            key: _independent_normalize_schema(nested, parent_key=key)
            for key, nested in value.items()
        }
    if isinstance(value, list):
        normalized = [_independent_normalize_schema(nested, parent_key=None) for nested in value]
        return sorted(normalized) if parent_key in {"required", "enum"} else normalized
    return value


def _independent_digest(value: Any) -> str:
    canonical = _independent_canonical_text(value).encode("utf-8")
    return "sha256:" + hashlib.sha256(canonical).hexdigest()


def _independent_canonical_text(value: Any) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if type(value) is int:
        return str(value)
    if isinstance(value, str):
        escaped: list[str] = ['"']
        for character in value:
            code_point = ord(character)
            if character == '"':
                escaped.append('\\"')
            elif character == "\\":
                escaped.append("\\\\")
            elif code_point <= 0x1F:
                escaped.append(f"\\u00{code_point:02x}")
            else:
                escaped.append(character)
        escaped.append('"')
        return "".join(escaped)
    if isinstance(value, list):
        return "[" + ",".join(_independent_canonical_text(item) for item in value) + "]"
    if isinstance(value, dict):
        return (
            "{"
            + ",".join(
                _independent_canonical_text(key) + ":" + _independent_canonical_text(value[key])
                for key in sorted(value)
            )
            + "}"
        )
    raise TypeError(f"unsupported independent canonical value: {type(value).__name__}")


if __name__ == "__main__":
    unittest.main()
