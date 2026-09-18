from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.memory.operation_contracts.bindings import (
    MEMORY_RETENTION_STRUCTURED_INFERENCE_DEPENDENCY_SCHEMA_ID,
)
from branespace.app.services.memory.operation_coordination.plans import currentness
from branespace.app.services.memory.operation_coordination.plans.models import (
    MemoryOperationPlanError,
    _observe_contract_identity,
)
from branespace.app.services.memory.operation_coordination.plans.retention_dependencies import (
    _exact_sidecar,
)
from branespace.app.services.memory.operation_invocations.observe_context_values import (
    _MemoryObserveProviderContext,
    _MemoryObserveStructuredProviderContext,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_STRUCTURED_CONTRACT_DIGEST,
    MODEL_INFER_STRUCTURED_CONTRACT_ID,
)
from tests.support.memory.profiles.profile_routes import _profile_route_and_provider

from . import memory_observe_invocation_runtime as runtime_fixture
from .memory_observe_invocation_facts import (
    _inference_calls,
    _memory_events,
    _memory_outcome,
    _private_rows,
)

_SCHEMA = '{"additionalProperties":false,"properties":{"keep":{"type":"boolean"}},"required":["keep"],"type":"object"}'
_REFERENCE = {
    "steward_plugin_id": "ai.branespace.core.models",
    "contract_id": MODEL_INFER_STRUCTURED_CONTRACT_ID,
    "contract_digest": MODEL_INFER_STRUCTURED_CONTRACT_DIGEST,
}


def _build_structured_fixture(root: Path):
    result_path = root / "structured-result.json"
    result_path.write_text(
        json.dumps(
            {"schema_version": 1, "outcome": "complete", "value_canonical_json": '{"keep":false}'}
        )
    )
    original_memory_source = runtime_fixture._memory_runtime_source

    def memory_source(*args, **kwargs):
        source = original_memory_source(*args, **kwargs)
        start = source.index("def handle_observe(request, context):")
        end = source.index("def register(context):", start)
        handler = f"""def handle_observe(request, context):
    assert type(context).__name__ == "_MemoryObserveStructuredProviderContext"
    assert not hasattr(context, "infer_retention")
    with open(MODE_PATH, encoding="utf-8") as stream:
        mode = stream.read().strip()
    arguments = dict(text_inputs=("retention instruction", *request.text_inputs),
        result_schema={{"schema_language":"model.result_schema.v1",
            "schema_canonical_json":{_SCHEMA!r}, "max_result_bytes":128}},
        max_output_tokens=768)
    if mode.startswith("schema_"):
        class BrokenSchema(dict):
            def __iter__(self):
                if mode == "schema_iterator":
                    raise ValueError("private schema iteration error")
                return super().__iter__()
            def __getitem__(self, key):
                if (mode == "schema_language" and key == "schema_language") or (
                    mode == "schema_value" and key == "schema_canonical_json"
                ):
                    raise ValueError("private schema access error")
                return super().__getitem__(key)
        arguments["result_schema"] = BrokenSchema(arguments["result_schema"])
        try:
            context.infer_retention_structured(**arguments)
        except Exception as exc:
            with open(MODE_PATH + ".schema-errors", "a", encoding="utf-8") as stream:
                stream.write(str(exc) + "\\n")
        with open(MODE_PATH + ".schema-db-attempts", "a", encoding="utf-8") as stream:
            stream.write(mode + "\\n")
        write_observation(context, request, "declined")
        return {{"schema_version":1,"disposition":"declined"}}
    result = context.infer_retention_structured(**arguments)
    assert result.outcome == "complete" and result.value == {{"keep":False}}
    if mode == "duplicate":
        context.infer_retention_structured(**arguments)
    write_observation(context, request, "declined")
    return {{"schema_version":1,"disposition":"declined"}}


"""
        return source[:start] + handler + source[end:]

    def model_source(call_log_path, *, retained_callbacks_key):
        return f"""import json

def handle(request):
    with open({str(call_log_path)!r}, "a", encoding="utf-8") as stream:
        stream.write(json.dumps({{"input":[dict(x) for x in request.payload["input"]]}})+"\\n")
    with open({str(result_path)!r}, encoding="utf-8") as stream:
        return json.load(stream)

def register(context):
    context.provide_capability(provider_id={runtime_fixture.MODEL_INFER_PROVIDER_ID!r},
        capability_name="model.infer",risk_class="high",handler=handle)
    context.declare_provider_contract(provider_id={runtime_fixture.MODEL_INFER_PROVIDER_ID!r},
        steward_plugin_id="ai.branespace.core.models",contract_id={MODEL_INFER_STRUCTURED_CONTRACT_ID!r},
        contract_digest={MODEL_INFER_STRUCTURED_CONTRACT_DIGEST!r})
    context.declare_model_inference_authority(provider_id={runtime_fixture.MODEL_INFER_PROVIDER_ID!r},
        provider_class="deterministic_test",data_egress_class="none",connection_type_id=None)
"""

    with (
        patch.object(
            runtime_fixture, "_model_inference_contract_reference", return_value=_REFERENCE
        ),
        patch.object(runtime_fixture, "_memory_runtime_source", side_effect=memory_source),
        patch.object(runtime_fixture, "_model_inference_runtime_source", side_effect=model_source),
    ):
        return runtime_fixture._build_fixture(root), result_path


class StructuredRetentionContextTests(unittest.TestCase):
    def test_currentness_captures_exact_structured_contract_and_rejects_substitution(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture, _ = _build_structured_fixture(Path(directory))
            runtime = fixture.mounted_runtime.loading_result
            selection = fixture.participant.selection
            dependency = selection.dependency.retention_inference
            source, evidence = _profile_route_and_provider(
                runtime_fixture.PlanFixture(
                    app_home=fixture.app_home,
                    source_root=fixture.source_root,
                    runtime=runtime,
                    call_logs=(fixture.memory_call_log_path, fixture.memory_call_log_path),
                ),
                capability_name="memory.observe",
                contract_identity=_observe_contract_identity(),
                provider_id=selection.provider_id,
                retention_inference=dependency,
            )
            provider = currentness._capture_memory_provider_runtime_currentness(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                runtime_snapshot=runtime,
                source=source,
                evidence=evidence,
            )
            arguments = dict(
                runtime_snapshot=runtime,
                provider_currentness=provider,
                owner_activation=evidence.provider_activation,
                dependency=dependency,
            )
            captured = currentness._capture_memory_retention_inference_currentness(**arguments)
            currentness._revalidate_memory_retention_inference_currentness(
                **arguments, currentness=captured
            )
            ordinary_sidecar = replace(
                dependency.provider_contract,
                contract_id=MODEL_INFER_CONTRACT_ID,
                contract_digest=MODEL_INFER_CONTRACT_DIGEST,
            )
            ordinary = replace(dependency, provider_contract=ordinary_sidecar)
            with self.assertRaises(MemoryOperationPlanError):
                currentness._capture_memory_retention_inference_currentness(
                    **(arguments | {"dependency": ordinary})
                )
            with self.assertRaises(MemoryOperationPlanError):
                currentness._revalidate_memory_retention_inference_currentness(
                    **(arguments | {"dependency": ordinary}),
                    currentness=captured,
                    _dependency_token=dependency,
                )
            for substitute in (
                ordinary_sidecar,
                replace(dependency.provider_contract, contract_digest="sha256:" + "0" * 64),
            ):
                with self.subTest(
                    contract=substitute.contract_id, digest=substitute.contract_digest
                ):
                    substituted_runtime = replace(
                        runtime,
                        provider_contract_sidecars=tuple(
                            substitute if item == dependency.provider_contract else item
                            for item in runtime.provider_contract_sidecars
                        ),
                    )
                    substituted_arguments = arguments | {"runtime_snapshot": substituted_runtime}
                    with self.assertRaises(MemoryOperationPlanError):
                        currentness._capture_memory_retention_inference_currentness(
                            **substituted_arguments
                        )
                    with self.assertRaises(MemoryOperationPlanError):
                        currentness._revalidate_memory_retention_inference_currentness(
                            **substituted_arguments, currentness=captured
                        )
            self.assertEqual(_inference_calls(fixture), ())
            self.assertEqual(_private_rows(fixture), ())

    def test_real_observation_releases_only_complete_value_and_commits_exact_new_binding(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture, _ = _build_structured_fixture(Path(directory))
            child = fixture.participant.selection.dependency.retention_inference
            self.assertEqual(
                child.schema_id, MEMORY_RETENTION_STRUCTURED_INFERENCE_DEPENDENCY_SCHEMA_ID
            )
            result = runtime_fixture._invoke(fixture, mode="complete")
            self.assertEqual(result.invocation_state, "succeeded")
            self.assertEqual(result.response.disposition, "declined")
            self.assertEqual(_private_rows(fixture), (("declined",),))
            self.assertEqual(len(_inference_calls(fixture)), 1)
            self.assertEqual(_memory_outcome(fixture).payload["outcome_state"], "success")

    def test_no_result_or_duplicate_callback_cannot_write_or_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture, result_path = _build_structured_fixture(Path(directory))
            for outcome in (
                "max_output_tokens",
                "provider_stopped",
                "refused",
                "invalid",
                "duplicate",
            ):
                with self.subTest(outcome=outcome):
                    if outcome in {"invalid", "duplicate"}:
                        value = '{"keep":"wrong"}' if outcome == "invalid" else '{"keep":false}'
                        response = {
                            "schema_version": 1,
                            "outcome": "complete",
                            "value_canonical_json": value,
                        }
                    else:
                        response = {"schema_version": 1, "outcome": outcome}
                    result_path.write_text(json.dumps(response))
                    before = len(_inference_calls(fixture))
                    result = runtime_fixture._invoke(fixture, mode=outcome)
                    self.assertIn(result.invocation_state, {"provider_failed", "response_invalid"})
                    self.assertIsNone(result.response)
                    self.assertEqual(len(_inference_calls(fixture)), before + 1)
                    self.assertEqual(_private_rows(fixture), ())
                    self.assertNotEqual(
                        _memory_events(fixture)[-1].payload["outcome_state"], "success"
                    )

    def test_caught_schema_mapping_failures_poison_context_before_database_or_model(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture, _ = _build_structured_fixture(Path(directory))
            for mode in ("schema_iterator", "schema_language", "schema_value"):
                with self.subTest(mode=mode):
                    result = runtime_fixture._invoke(fixture, mode=mode)
                    # A fatal context error after handler entry keeps the existing
                    # observation uncertainty fence; no inference/write was admitted.
                    self.assertEqual(result.invocation_state, "outcome_unknown")
                    self.assertIsNone(result.response)
                    self.assertEqual(_private_rows(fixture), ())
                    self.assertEqual(_inference_calls(fixture), ())
                    self.assertEqual(
                        Path(str(fixture.mode_path) + ".schema-errors")
                        .read_text()
                        .splitlines()[-1],
                        "Memory observe context unavailable.",
                    )
                    self.assertEqual(
                        Path(str(fixture.mode_path) + ".schema-db-attempts")
                        .read_text()
                        .splitlines()[-1],
                        mode,
                    )
                    self.assertNotEqual(
                        _memory_events(fixture)[-1].payload["outcome_state"], "success"
                    )

    def test_sidecar_selection_has_no_format_preference_and_old_child_bytes_stay_distinct(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture, _ = _build_structured_fixture(Path(directory))
            structured = fixture.participant.selection.dependency.retention_inference
            plain_sidecar = replace(
                structured.provider_contract,
                contract_id=MODEL_INFER_CONTRACT_ID,
                contract_digest=MODEL_INFER_CONTRACT_DIGEST,
            )
            plain = replace(structured, provider_contract=plain_sidecar)
            self.assertEqual(plain.schema_id, "memory.operation.retention_inference_dependency.v1")
            self.assertNotEqual(plain.digest, structured.digest)
            runtime = replace(
                fixture.mounted_runtime.loading_result,
                provider_contract_sidecars=(plain_sidecar, structured.provider_contract),
            )
            accepted = frozenset((tuple(_REFERENCE.values()),))
            self.assertEqual(
                _exact_sidecar(runtime, structured.provider.provider_id, accepted),
                structured.provider_contract,
            )
            with self.assertRaises(RuntimeError):
                _exact_sidecar(
                    runtime,
                    structured.provider.provider_id,
                    accepted
                    | {
                        (
                            "ai.branespace.core.models",
                            MODEL_INFER_CONTRACT_ID,
                            MODEL_INFER_CONTRACT_DIGEST,
                        )
                    },
                )
            with self.assertRaises(RuntimeError):
                _exact_sidecar(runtime, structured.provider.provider_id, frozenset())

    def test_nominal_contexts_expose_only_their_exact_retention_callback(self):
        class Controller:
            def _infer_retention(self, *, args, kwargs):
                return ("plain", args, kwargs)

            def _infer_retention_structured(self, *, args, kwargs):
                return ("structured", args, kwargs)

        fields = dict(
            controller=Controller(),
            memory_scope_id="scope",
            causal_exclusion_id="cause",
            observation_id="observation",
            operation_binding_digest="binding",
        )
        plain = _MemoryObserveProviderContext(**fields)
        structured = _MemoryObserveStructuredProviderContext(**fields)
        self.assertFalse(hasattr(plain, "infer_retention_structured"))
        self.assertFalse(hasattr(structured, "infer_retention"))
        self.assertEqual(plain.infer_retention(text_inputs=("a",))[0], "plain")
        self.assertEqual(structured.infer_retention_structured(text_inputs=("a",))[0], "structured")
