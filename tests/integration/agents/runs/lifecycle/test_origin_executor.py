"""Real registered Engine/model with a separate canonical phase test owner.

This is origin execution evidence, not credential transport or end-to-end managed
admission qualification; the callback fixture uses the actual extracted phases.
"""

import asyncio
import base64
import hashlib
import json
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.core import (
    grant_agent_run_model_authority,
    revoke_agent_run_model_authority,
)
from branespace.app.services.agents.runs.core.bindings import prepare_managed_agent_run_binding
from branespace.app.services.agents.runs.core.context import (
    AgentRunBoundModelAttemptResult,
    BoundModelAttemptController,
)
from branespace.app.services.agents.runs.core.model_child import (
    append_model_intent_in_current_transaction,
    append_model_started_in_current_transaction,
    append_model_terminal_and_trace_in_current_transaction,
    bound_provider_result,
)
from branespace.app.services.agents.runs.managed.contracts import ManagedModelDispatch
from branespace.app.services.agents.runs.managed.origin import (
    ManagedOriginUnavailable,
    invoke_managed_origin_engine,
)
from branespace.app.services.agents.runs.managed.wire import (
    ManagedWireError,
    decode_engine_result,
    encode_engine_result,
    encode_model_result,
)
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationSession,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunContextualRequest,
    AgentRunRequest,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_REQUEST_SCHEMA_ID
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.agents.runs.invocation import test_external_conversation_history as plugins
from tests.integration.agents.runs.lifecycle.test_managed_wire import wire_client
from tests.integration.agents.runs.lifecycle.test_storage_phases import (
    LifecycleStorageContract,
    child_context,
    child_intent,
    identifier,
    origin,
)
from tests.support.plugins.lifecycle import initialized_home, install_enable_activate_plugin


class _ServiceCallbacks:
    def __init__(self, session, facts, attribution):
        self.session, self.facts, self.origin = session, facts, attribution
        self.operation_id = attribution.operation_id
        self.begins, self.finishes = 0, 0
        self.begin_unknown = self.finish_unknown = False
        self.tamper_lifecycle_field = None
        self.after_begin = None
        with session.transactions.transaction() as scope:
            self.lifecycle = LifecycleStorageContract.initialize(self, session, scope)

    def begin_model(self, request):
        self.begins += 1
        self.context = replace(
            child_context(self.facts),
            invocation_id=request.invocation_id,
            command_name=request.command_name,
            command_origin=request.command_origin,
            request_schema_id=(
                MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID
                if self.facts.execution_profile
                == AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE
                else MODEL_INFER_REQUEST_SCHEMA_ID
            ),
        )
        with self.session.transactions.transaction() as scope:
            intent = append_model_intent_in_current_transaction(
                session=self.session,
                scope=scope,
                context=self.context,
                intent_payload=child_intent(
                    self.facts, self.lifecycle, self.operation_id, self.context
                ),
            )
            started = append_model_started_in_current_transaction(
                session=self.session,
                scope=scope,
                context=self.context,
            )
        if self.begin_unknown:
            raise TransactionCommitOutcomeUnknownError("injected lost acknowledgement")
        if self.after_begin is not None:
            self.after_begin()
        if self.tamper_lifecycle_field is not None:
            intent = replace(
                intent, payload=dict(intent.payload) | {self.tamper_lifecycle_field: identifier()}
            )
        return ManagedModelDispatch(request.invocation_id, intent, started, identifier(), 1)

    def finish_model(self, dispatch, result):
        self.finishes += 1
        self.received_result = result
        if self.finish_unknown:
            raise TransactionCommitOutcomeUnknownError("injected unavailable service")
        with self.session.transactions.transaction() as scope:
            normalized, terminal, trace = append_model_terminal_and_trace_in_current_transaction(
                session=self.session,
                scope=scope,
                context=self.context,
                result=result,
            )
        return AgentRunBoundModelAttemptResult(
            attempt_state="succeeded" if normalized.invocation_state == "succeeded" else "failed",
            provider_result=bound_provider_result(normalized, trace=trace),
            child_model_invocation_id=dispatch.child_model_invocation_id,
            intent_event=dispatch.intent_event,
            started_event=dispatch.started_event,
            terminal_event=terminal,
            trace_event=trace,
        )


class ManagedOriginExecutorTests(unittest.TestCase):
    def setUp(
        self,
        *,
        origin_home=None,
        origin_storage=None,
        execution_profile=AGENT_RUN_EXECUTION_PROFILE,
    ):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.sources, self.calls = self.root / "plugins", self.root / "model-calls.jsonl"
        plugins._write_capturing_model_provider(self.sources, call_log=self.calls)
        source = self.sources / "external_history_model" / "external_history_model_runtime.py"
        model_source = source.read_text()
        if execution_profile == AGENT_RUN_EXECUTION_PROFILE:
            model_source = model_source.replace(
                repr(MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID), repr(MODEL_INFER_REQUEST_SCHEMA_ID)
            )
        source.write_text(
            model_source.replace(
                "provider_class='cloud_api'", "provider_class='deterministic_test'"
            ).replace("data_egress_class='external_provider'", "data_egress_class='none'")
        )
        self.home = initialized_home(self.root) if origin_home is None else origin_home
        for plugin_id, source_root in (
            ("ai.branespace.core.models", plugins.CORE_PLUGIN_SOURCE_ROOT),
            ("ai.branespace.core.agent_runtime", plugins.CORE_PLUGIN_SOURCE_ROOT),
            (plugins.MODEL_PLUGIN_ID, self.sources),
            ("ai.branespace.context.compaction", plugins.EXTERNAL_PLUGIN_SOURCE_ROOT),
            (plugins.EXTERNAL_AGENT_PLUGIN_ID, plugins.EXTERNAL_PLUGIN_SOURCE_ROOT),
        ):
            if origin_storage is None:
                install_enable_activate_plugin(self.home, plugin_id, source_root)
            else:
                from branespace.app.services.extensions.management.lifecycle.commands import (
                    activate_plugin,
                    enable_plugin,
                    install_plugin,
                )

                options = dict(
                    home=self.home,
                    plugin_id=plugin_id,
                    plugin_source_roots=(source_root,),
                    command_origin="local.cli",
                    storage_provider=origin_storage,
                )
                install_plugin(**options)
                enable_plugin(**options)
                activation = activate_plugin(**options)
                if plugin_id in (plugins.MODEL_PLUGIN_ID, plugins.EXTERNAL_AGENT_PLUGIN_ID):
                    self.assertTrue(activation.activated, activation)
        self.roots = (
            plugins.CORE_PLUGIN_SOURCE_ROOT,
            self.sources,
            plugins.EXTERNAL_PLUGIN_SOURCE_ROOT,
        )
        if origin_storage is None:
            self.mounted = load_and_mount_plugin_runtime(
                home=self.home, plugin_source_roots=self.roots
            )
        else:
            from branespace.app.services.extensions.runtime import (
                load_plugin_runtime_providers,
                mount_plugin_runtime,
            )

            loading = load_plugin_runtime_providers(
                home=self.home, plugin_source_roots=self.roots, storage_provider=origin_storage
            )
            self.mounted = mount_plugin_runtime(
                home=self.home, loading_result=loading, source_roots=self.roots
            )
        self.addCleanup(lambda: asyncio.run(self.mounted.stop()))
        self.origin_storage = self.mounted.loading_result._publication_metadata.storage_provider
        grant = grant_agent_run_model_authority(
            home=self.home,
            storage_provider=self.origin_storage,
            runtime_snapshot=self.mounted.loading_result,
            command_origin="local.http",
            actor_id="local.node.operator",
            agent_provider_id=plugins.EXTERNAL_AGENT_PROVIDER_ID,
            expected_agent_provider_plugin_id=plugins.EXTERNAL_AGENT_PLUGIN_ID,
            model_provider_id=plugins.MODEL_PROVIDER_ID,
            expected_model_provider_plugin_id=plugins.MODEL_PLUGIN_ID,
            model_id=plugins.MODEL_ID,
            execution_profile=execution_profile,
        )
        self.assertTrue(grant.conjunction_active, grant)
        self.origin = origin()
        self.facts = prepare_managed_agent_run_binding(
            runtime_snapshot=self.mounted.loading_result,
            origin=self.origin,
            agent_provider_id=plugins.EXTERNAL_AGENT_PROVIDER_ID,
            model_provider_id=plugins.MODEL_PROVIDER_ID,
            model_id=plugins.MODEL_ID,
            execution_profile=execution_profile,
        ).facts
        self.service_path = initialize_database(self.root / "service")
        connection = self.enterContext(closing(connect_database(self.service_path)))
        self.service = SQLiteConversationSession(connection)
        self.callbacks = _ServiceCallbacks(self.service, self.facts, self.origin)
        self.request = AgentRunRequest.from_payload(
            {
                "schema_version": 1,
                "goal": [{"type": "text", "text": "origin private goal"}],
                "metadata": {},
            }
        )

    def run_origin(self, **overrides):
        return invoke_managed_origin_engine(
            **(
                dict(
                    app_home=self.home,
                    mounted_runtime=self.mounted,
                    plugin_source_roots=self.roots,
                    origin=self.origin,
                    facts=self.facts,
                    lifecycle=self.callbacks.lifecycle,
                    request=self.request,
                    callbacks=self.callbacks,
                    storage_provider=self.origin_storage,
                )
                | overrides
            )
        )

    def test_real_engine_and_model_use_managed_origin_without_local_canonical_mirror(self):
        def committed_before_effect():
            self.assertFalse(self.calls.exists())
            with closing(connect_database(self.service_path)) as connection:
                self.assertEqual(
                    SQLiteEventStore(connection).list_events()[-1].event_type,
                    "kernel.model.invocation.started",
                )

        self.callbacks.after_begin = committed_before_effect
        result = self.run_origin()
        self.assertFalse(result.provider_failed, result)
        self.assertIsNotNone(result.provider_result, result)
        self.assertEqual(result.provider_result.text_outputs, ("captured history",))
        self.assertEqual(result.snapshot.callback_attempt_count, 1)
        self.assertEqual(result.snapshot.attempt.attempt_state, "succeeded")
        decoded = decode_engine_result(json.loads(json.dumps(encode_engine_result(result))))
        self.assertEqual(decoded, result)
        for field in ("intent_event", "started_event", "terminal_event", "trace_event"):
            self.assertEqual(
                getattr(decoded.snapshot.attempt, field), getattr(result.snapshot.attempt, field)
            )
        self.assertEqual((self.callbacks.begins, self.callbacks.finishes), (1, 1))
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)
        self.assertEqual(
            self.callbacks.received_result.request_envelope.command_origin, "managed.http"
        )
        self.assertEqual(self.callbacks.received_result.command_origin, "managed.http")
        child = result.snapshot.attempt
        self.assertLess(child.intent_event.sequence, child.started_event.sequence)
        self.assertLess(child.started_event.sequence, child.terminal_event.sequence)
        with closing(connect_database(database_path(self.home))) as connection:
            self.assertEqual(SQLiteRuntimeStore(connection).list_jobs(), ())
            self.assertFalse(
                any(
                    event.id
                    in {
                        child.intent_event.id,
                        child.started_event.id,
                        child.terminal_event.id,
                        child.trace_event.id,
                    }
                    for event in SQLiteEventStore(connection).list_events()
                )
            )
        self.assertNotIn("origin private goal", repr(self.service.events.list_events()))

    def test_uncertain_start_acknowledgement_prevents_model_effect(self):
        self.callbacks.begin_unknown = True
        result = self.run_origin()
        self.assertEqual(result.snapshot.attempt.attempt_state, "outcome_unknown")
        self.assertFalse(self.calls.exists())
        self.assertEqual((self.callbacks.begins, self.callbacks.finishes), (1, 0))

    def test_dispatch_cannot_substitute_admitted_lifecycle_identity(self):
        for field in ("job_id", "run_id", "move_id"):
            with self.subTest(field=field):
                self.callbacks.tamper_lifecycle_field = field
                result = self.run_origin()
                self.assertEqual(result.snapshot.attempt.attempt_state, "unavailable")
                self.assertIsNone(result.snapshot.attempt.intent_event)
                self.assertFalse(self.calls.exists())
                self.assertEqual(self.callbacks.finishes, 0)

    def test_production_client_malformed_start_ack_keeps_unknown_without_model_effect(self):
        client = wire_client(self.origin)
        client.assignment = dict(
            job_id=self.callbacks.lifecycle.job_id,
            retained_authority_id=identifier(),
            retained_authority_revision=1,
        )

        def corrupt_ack(path, payload, **kwargs):
            self.assertEqual(path, "/model/start")
            from branespace.app.services.agents.runs.managed.wire import decode_request

            self.callbacks.begin_model(decode_request(payload["request"]))
            return {"malformed": True}

        with patch.object(client, "_exchange", side_effect=corrupt_ack):
            result = self.run_origin(callbacks=client)
        self.assertEqual(result.snapshot.attempt.attempt_state, "outcome_unknown")
        self.assertFalse(self.calls.exists())
        self.assertEqual((self.callbacks.begins, self.callbacks.finishes), (1, 0))
        self.assertEqual(
            self.service.events.list_events()[-1].event_type, "kernel.model.invocation.started"
        )

    def test_lost_result_delivery_retains_unknown_without_model_retry(self):
        self.callbacks.finish_unknown = True
        result = self.run_origin()
        self.assertEqual(result.snapshot.attempt.attempt_state, "outcome_unknown")
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)
        self.assertEqual((self.callbacks.begins, self.callbacks.finishes), (1, 1))
        self.assertIsNone(result.snapshot.attempt.terminal_event)

    def test_local_grant_revocation_after_service_start_prevents_effect(self):
        def revoke():
            revoke_agent_run_model_authority(
                storage_provider=self.mounted.loading_result._publication_metadata.storage_provider,
                home=self.home,
                runtime_snapshot=self.mounted.loading_result,
                command_origin="local.http",
                actor_id="local.node.operator",
                agent_provider_id=plugins.EXTERNAL_AGENT_PROVIDER_ID,
                expected_agent_provider_plugin_id=plugins.EXTERNAL_AGENT_PLUGIN_ID,
                model_provider_id=plugins.MODEL_PROVIDER_ID,
                expected_model_provider_plugin_id=plugins.MODEL_PLUGIN_ID,
                model_id=plugins.MODEL_ID,
            )

        self.callbacks.after_begin = revoke
        result = self.run_origin()
        self.assertEqual(result.snapshot.attempt.attempt_state, "authority_denied")
        self.assertFalse(self.calls.exists())
        self.assertEqual((self.callbacks.begins, self.callbacks.finishes), (1, 0))
        self.assertIsNotNone(result.snapshot.attempt.started_event)

    def test_missing_storage_cannot_enter_origin_or_model_callbacks(self):
        calls = []
        with self.assertRaises(ManagedOriginUnavailable):
            self.run_origin(storage_provider=None, new_work_guard=lambda: calls.append("guard"))
        self.assertEqual(calls, [])
        self.assertEqual((self.callbacks.begins, self.callbacks.finishes), (0, 0))
        self.assertFalse(self.calls.exists())

    def test_other_canonical_origin_cannot_dispatch(self):
        with self.assertRaises(ManagedOriginUnavailable):
            self.run_origin(origin=replace(self.origin, principal_id=identifier()))
        self.assertEqual(self.callbacks.begins, 0)
        self.assertFalse(self.calls.exists())


class ManagedContextualOriginTests(unittest.TestCase):
    """The real Engine preserves accepted exact material at its model boundary.

    Service acceptance, private material release and credential transport remain
    separate obligations; this callback owner proves the origin phase only.
    """

    run_origin = ManagedOriginExecutorTests.run_origin

    def setUp(self):
        ManagedOriginExecutorTests.setUp(
            self, execution_profile=AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE
        )
        content = b"Synthetic private attachment: 37 knots."
        self.material = {
            "type": "artifact",
            "artifact_id": identifier(),
            "artifact_version_id": identifier(),
            "content_object_id": hashlib.sha256(content).hexdigest(),
            "display_name": "reading.txt",
            "media_type": "text/plain",
            "size_bytes": len(content),
            "encoding": "base64",
            "data": base64.b64encode(content).decode("ascii"),
        }
        self.request = AgentRunContextualRequest.from_payload(
            {
                "schema_version": 1,
                "goal": [{"type": "text", "text": "Read the attached measurement."}],
                "attachments": [self.material],
                "metadata": {},
            }
        )

    def test_real_engine_passes_exact_material_to_contextual_model_once(self):
        result = self.run_origin()
        self.assertFalse(result.provider_failed, result)
        self.assertEqual(result.provider_result.text_outputs, ("captured history",))
        self.assertEqual(result.snapshot.callback_attempt_count, 1)
        self.assertEqual(result.snapshot.attempt.attempt_state, "succeeded")
        calls = [json.loads(line) for line in self.calls.read_text().splitlines()]
        self.assertEqual(len(calls), 1)
        artifacts = [block for block in calls[0]["input"] if block["type"] == "artifact"]
        self.assertEqual(artifacts, [self.material])
        self.assertEqual((self.callbacks.begins, self.callbacks.finishes), (1, 1))
        # In-process origin support does not silently widen the old network contract.
        with self.assertRaises(ManagedWireError):
            encode_model_result(self.callbacks.received_result)
        encoded_result = encode_engine_result(result)
        self.assertEqual(decode_engine_result(encoded_result), result)
        self.assertNotIn(self.material["data"], json.dumps(encoded_result))
        events = repr(self.service.events.list_events())
        self.assertNotIn(self.material["data"], events)
        self.assertNotIn("Synthetic private attachment", events)
        with closing(connect_database(database_path(self.home))) as connection:
            self.assertEqual(SQLiteRuntimeStore(connection).list_jobs(), ())

    def test_engine_cannot_replace_remove_duplicate_or_modify_accepted_material(self):
        def change(payload, variant):
            value = to_json_compatible(payload)
            item = next(block for block in value["input"] if block["type"] == "artifact")
            if variant == "foreign_version":
                item["artifact_version_id"] = identifier()
            elif variant == "foreign_artifact":
                item["artifact_id"] = identifier()
            elif variant == "display_name":
                item["display_name"] = "unapproved.txt"
            elif variant == "media_type":
                item["media_type"] = "image/png"
            elif variant == "bytes":
                item["data"] = base64.b64encode(b"unapproved bytes").decode("ascii")
            elif variant == "remove":
                value["input"].remove(item)
            elif variant == "duplicate":
                value["input"].append(dict(item))
            return value

        for variant in (
            "foreign_version",
            "foreign_artifact",
            "display_name",
            "media_type",
            "bytes",
            "remove",
            "duplicate",
        ):
            with self.subTest(variant=variant):

                def controller(callback, *, variant=variant, **kwargs):
                    return BoundModelAttemptController(
                        lambda payload: callback(change(payload, variant)), **kwargs
                    )

                with patch(
                    "branespace.app.services.agents.runs.managed.origin.BoundModelAttemptController",
                    side_effect=controller,
                ):
                    result = self.run_origin()
                self.assertIn(
                    result.snapshot.attempt.attempt_state, {"request_invalid", "unavailable"}
                )
                self.assertEqual((self.callbacks.begins, self.callbacks.finishes), (0, 0))
                self.assertFalse(self.calls.exists())

    def test_duplicate_versions_reject_before_engine_and_model_callbacks(self):
        payload = to_json_compatible(self.request.payload)
        payload["attachments"].append(dict(self.material))
        duplicate = AgentRunContextualRequest.from_payload(payload)
        with self.assertRaises(ManagedOriginUnavailable):
            self.run_origin(request=duplicate)
        self.assertEqual((self.callbacks.begins, self.callbacks.finishes), (0, 0))
        self.assertFalse(self.calls.exists())

    def test_contextual_profile_cannot_execute_a_text_only_request(self):
        plain = AgentRunRequest.from_payload(
            {
                "schema_version": 1,
                "goal": [{"type": "text", "text": "No material"}],
                "metadata": {},
            }
        )
        with self.assertRaises(ManagedOriginUnavailable):
            self.run_origin(request=plain)
        self.assertEqual((self.callbacks.begins, self.callbacks.finishes), (0, 0))
        self.assertFalse(self.calls.exists())

    def test_revocation_after_dispatch_prevents_contextual_provider_custody(self):
        def revoke():
            revoke_agent_run_model_authority(
                storage_provider=self.origin_storage,
                home=self.home,
                runtime_snapshot=self.mounted.loading_result,
                command_origin="local.http",
                actor_id="local.node.operator",
                agent_provider_id=plugins.EXTERNAL_AGENT_PROVIDER_ID,
                expected_agent_provider_plugin_id=plugins.EXTERNAL_AGENT_PLUGIN_ID,
                model_provider_id=plugins.MODEL_PROVIDER_ID,
                expected_model_provider_plugin_id=plugins.MODEL_PLUGIN_ID,
                model_id=plugins.MODEL_ID,
                execution_profile=AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE,
            )

        self.callbacks.after_begin = revoke
        result = self.run_origin()
        self.assertEqual(result.snapshot.attempt.attempt_state, "authority_denied")
        self.assertEqual((self.callbacks.begins, self.callbacks.finishes), (1, 0))
        self.assertFalse(self.calls.exists())

    def test_unknown_dispatch_ack_never_releases_material_to_model(self):
        self.callbacks.begin_unknown = True
        result = self.run_origin()
        self.assertEqual(result.snapshot.attempt.attempt_state, "outcome_unknown")
        self.assertEqual((self.callbacks.begins, self.callbacks.finishes), (1, 0))
        self.assertFalse(self.calls.exists())

    def test_unknown_result_keeps_one_contextual_effect_without_retry(self):
        self.callbacks.finish_unknown = True
        result = self.run_origin()
        self.assertEqual(result.snapshot.attempt.attempt_state, "outcome_unknown")
        self.assertEqual((self.callbacks.begins, self.callbacks.finishes), (1, 1))
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)
        self.assertIsNone(result.snapshot.attempt.terminal_event)
