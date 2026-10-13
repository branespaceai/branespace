from __future__ import annotations

import unittest
from pathlib import Path

from branespace.app.services.extensions.runtime import (
    ProviderHandlerReference,
)
from branespace.app.services.governance.capabilities.invocation_envelopes.dtos import (
    CapabilityInvocationEnvelopePreparationResult,
)
from branespace.app.services.governance.capabilities.invocation_traces import (
    list_capability_invocation_traces,
)
from branespace.app.services.governance.capabilities.invocations.queries import (
    invoke_provider_handler,
)
from branespace.app.services.models.inference import (
    invoke_model_inference_with_trace,
    prepare_model_inference_provider_invocation,
)
from branespace.app.services.models.inference.invocation_event_queries import (
    read_model_invocation_terminal_event_after,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
)
from branespace.kernel.domain.substrate.branes import (
    RELATION_CREATED_EVENT_TYPE,
    RELATION_EVENT_SOURCE,
    Relation,
    RelationParticipant,
    RelationTargetType,
    relation_participants_payload,
)
from tests.support.models.inference_provider import (
    DOWNSTREAM_MODEL_PROVIDER_ID,
    DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
    FIXTURE_MODEL_CONNECTION_TYPE_ID,
    FIXTURE_MODEL_DATA_EGRESS_CLASS,
    FIXTURE_MODEL_PROVIDER_CLASS,
    MODEL_CALLER_PLUGIN_ID,
    MODEL_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
    grant_model_infer,
    model_request,
    write_model_caller_fixture,
    write_model_provider_fixture,
)
from tests.support.models.scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_PROVIDER_ID,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin, write_manifest
from tests.support.substrate.home import initialized_home, sqlite_storage_provider


def create_model_provenance_relation(
    connection,
    *,
    relation_id: str,
    relation_type: str,
    participants: tuple[RelationParticipant, ...],
) -> Relation:
    """Build a canonical relation so endpoint diagnostics exercise their intended case."""
    event = SQLiteEventStore(connection).append(
        event_type=RELATION_CREATED_EVENT_TYPE,
        actor_id="test-user",
        source=RELATION_EVENT_SOURCE,
        payload={
            "relation_id": relation_id,
            "relation_type": relation_type,
            "weight": 1.0,
            "schema_version": 1,
            "participants": relation_participants_payload(participants),
        },
    )
    return SQLiteRelationStore(connection).create_relation(
        relation_id=relation_id,
        relation_type=relation_type,
        participants=participants,
        source_event_id=event.id,
    )


def prepared_scoped_invocation(app_home: Path, plugin_source_root: Path):

    return prepare_model_inference_provider_invocation(
        home=app_home,
        caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        payload=model_request("hello"),
        provider_id=SCOPED_MODEL_PROVIDER_ID,
        plugin_source_roots=(plugin_source_root,),
    )


def delegated_model_relation_fixture(
    root: Path,
    *,
    request_text: str,
) -> tuple[Path, str, str]:
    app_home = initialized_home(root)
    plugin_source_root = root / "plugins"
    primary_call_log_path = root / "primary-model-provider-calls.log"
    downstream_call_log_path = root / "downstream-model-provider-calls.log"
    write_model_provider_fixture(
        plugin_source_root,
        call_log_path=primary_call_log_path,
        delegate_to_bound_model=True,
        requires_model_infer=True,
        declares_model_authority=True,
    )
    write_model_provider_fixture(
        plugin_source_root,
        plugin_dir_name="downstream_model_provider",
        plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
        provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
        call_log_path=downstream_call_log_path,
    )
    write_model_caller_fixture(plugin_source_root)
    install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
    install_enable_activate_plugin(
        app_home,
        DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
        plugin_source_root,
    )
    install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
    grant_model_infer(app_home)
    grant_model_infer(app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)

    traced = invoke_model_inference_with_trace(
        home=app_home,
        caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        payload=model_request(request_text),
        provider_id=MODEL_PROVIDER_ID,
        downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
        plugin_source_roots=(plugin_source_root,),
    )
    parent_request = traced.invocation_result.request_envelope
    assert parent_request is not None
    parent_terminal = read_model_invocation_terminal_event_after(
        storage_provider=sqlite_storage_provider(app_home),
        invocation_id=parent_request.invocation_id,
        after_sequence=0,
    )
    assert parent_terminal is not None
    traces = list_capability_invocation_traces(
        storage_provider=sqlite_storage_provider(app_home), home=app_home
    ).traces
    child_trace = traces[-2]
    return app_home, parent_terminal.event_id, child_trace.event_id


def invoke_context_handler_for_scope_test(
    *,
    app_home: Path,
    handler,
    bound_model_inference_invoker,
):
    request_envelope = CapabilityInvocationRequestEnvelope(
        invocation_id="scope-test-invocation",
        command_name="test model inference",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        requested_provider_id=MODEL_PROVIDER_ID,
        selected_provider_id=MODEL_PROVIDER_ID,
        selected_provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
        selected_capability_name=MODEL_INFER_CAPABILITY_NAME,
        selected_risk_class=RiskClass.HIGH.value,
        payload={"scope": "parent"},
    )
    preparation = CapabilityInvocationEnvelopePreparationResult(
        app_home=app_home,
        command_name=request_envelope.command_name,
        command_origin=request_envelope.command_origin,
        command_allowed=True,
        command_reason="test command allowed",
        caller_plugin_id=request_envelope.caller_plugin_id,
        capability_name=request_envelope.capability_name,
        requested_provider_id=request_envelope.requested_provider_id,
        preparation_state="ready",
        preparation_reason="test invocation ready",
        payload_error=None,
        preflight=None,
        request_envelope=request_envelope,
    )
    return invoke_provider_handler(
        preparation=preparation,
        request_envelope=request_envelope,
        handler_ref=ProviderHandlerReference(
            provider_id=MODEL_PROVIDER_ID,
            provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            handler=handler,
        ),
        plugin_source_roots=(),
        vault=None,
        bound_model_inference_invoker=bound_model_inference_invoker,
    )


def write_many_model_provider_fixture(
    source_root: Path,
    *,
    provider_count: int,
) -> tuple[str, ...]:
    plugin_dir = source_root / "model_provider"
    module_name = "model_provider"
    provider_ids = tuple(
        f"{MODEL_PROVIDER_PLUGIN_ID}.provider_{index:03d}" for index in range(provider_count)
    )
    write_manifest(
        plugin_dir,
        plugin_id=MODEL_PROVIDER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": MODEL_INFER_CAPABILITY_NAME, "risk_class": "high"}],
        requires=[],
    )
    registration_lines: list[str] = []
    for provider_id in provider_ids:
        registration_lines.extend(
            (
                "    context.provide_capability(",
                f"        provider_id={provider_id!r},",
                f"        capability_name={MODEL_INFER_CAPABILITY_NAME!r},",
                "        risk_class='high',",
                "        handler=handle,",
                "    )",
                "    context.declare_model_inference_authority(",
                f"        provider_id={provider_id!r},",
                f"        provider_class={FIXTURE_MODEL_PROVIDER_CLASS!r},",
                f"        data_egress_class={FIXTURE_MODEL_DATA_EGRESS_CLASS!r},",
                f"        connection_type_id={FIXTURE_MODEL_CONNECTION_TYPE_ID!r},",
                "    )",
            )
        )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "def handle(_request):",
                "    return {'schema_version': 1, 'output': []}",
                "",
                "def register(context):",
                *registration_lines,
                "",
            )
        ),
        encoding="utf-8",
    )
    return provider_ids


def assert_delegation_relation_participants(
    testcase: unittest.TestCase,
    relation: Relation,
    *,
    parent_event_id: str,
    child_trace_event_id: str,
) -> None:
    testcase.assertEqual(len(relation.participants), 3)
    testcase.assertEqual(
        relation.participants[:2],
        (
            RelationParticipant(
                role="parent_model_invocation_event",
                target_type=RelationTargetType.EVENT,
                target_id=parent_event_id,
                position=1,
            ),
            RelationParticipant(
                role="child_model_inference_trace_event",
                target_type=RelationTargetType.EVENT,
                target_id=child_trace_event_id,
                position=2,
            ),
        ),
    )
    intent = relation.participants[2]
    testcase.assertEqual(intent.role, "delegation_intent_event")
    testcase.assertIs(intent.target_type, RelationTargetType.EVENT)
    testcase.assertTrue(intent.target_id)
    testcase.assertEqual(intent.position, 3)
