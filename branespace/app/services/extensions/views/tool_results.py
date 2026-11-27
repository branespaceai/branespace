"""Opt-in presentation custody, separate from ephemeral raw tool transcripts."""

from collections.abc import Mapping

from branespace.app.services.agents.runs.function_tools.inspection.turn_facts import (
    require_function_tool_turn,
)
from branespace.app.services.agents.tools.preparation.services import prepare_tool_services
from branespace.app.services.agents.tools.preparation.tools import resolve_typed_tool_projection
from branespace.app.services.extensions.runtime import current_runtime_loading_result
from branespace.app.services.extensions.views.catalog import (
    activated_plugin_view_type_value,
)
from branespace.app.services.extensions.views.conversation_source import ConversationViewSource
from branespace.app.services.extensions.views.record_labels import historical_result_labels
from branespace.app.services.extensions.views.result_renderers import ResultRenderers
from branespace.kernel.domain.extensions.plugin_views import PLUGIN_VIEW_RESULT_BRANE_TYPE
from branespace.kernel.domain.substrate.json_values import (
    encode_sorted_json_bytes,
    freeze_json_like,
    to_json_compatible,
)
from branespace.kernel.domain.substrate.objects import ObjectId, StoredObject
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBinding
from branespace.kernel.domain.tools.agent.values.json_values import decode_bounded_json
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id

MAX_PRESENTATION_BYTES = 32768


def _presentation_object(source):
    data = decode_bounded_json(
        source, maximum_bytes=MAX_PRESENTATION_BYTES, allow_finite_decimals=True
    )
    if not isinstance(data, dict):
        raise ValueError("presentation_result_not_object")
    return data


class ToolViewResultService(ConversationViewSource):
    def _result_renderers(self, session):
        return ResultRenderers(self.home, session, self._views(session))

    def _require_capture_provenance(self, binding, captured):
        access = captured["tool_result_access"]
        contract = access["contract_reference"]
        value = binding.payload
        if (
            value["source_class"] != "typed_capability"
            or value["authentication_class"] != "none"
            or value["schema_version"] != 2
            or value["provider_plugin_id"] != captured["declaring_plugin_id"]
            or value["activated_manifest_digest"] != captured["manifest_digest"]
            or value["runtime_artifact_revision"] != captured["runtime_artifact_revision"]
            or value["provider_id"] != access["provider_id"]
            or value["capability_name"] != access["capability_name"]
            or value["contract_steward_plugin_id"] != contract["steward_plugin_id"]
            or value["contract_id"] != contract["contract_id"]
            or value["contract_digest"] != contract["contract_digest"]
        ):
            raise ValueError("presentation_result_source_changed")

    def _require_binding(self, binding, view):
        self._require_capture_provenance(binding, activated_plugin_view_type_value(view))
        value = binding.payload
        resolved = resolve_typed_tool_projection(
            current_runtime_loading_result(self.runtime), projection_id=value["projection_id"]
        )
        resolved.require_saved_binding(binding)
        services = prepare_tool_services(
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.runtime,
            resolved=resolved,
            binding=binding,
            storage_provider=self.storage_provider,
        )
        if any(service.data_egress_class != "none" for _, service in services.services):
            raise ValueError("presentation_result_requires_local_source")
        services.require_current()
        return resolved

    def capture(self, *, binding, settled, response):
        if settled.settlement is None or settled.settlement["settlement"] != "succeeded":
            return
        with self.storage_provider.session(readonly=True) as session, session.read_snapshot():
            self._require_current(session)
            views = [
                view
                for view in self._views(session)
                if view.tool_result_access.provider_id == binding.payload["provider_id"]
                and view.tool_result_access.capability_name == binding.payload["capability_name"]
                and view.tool_result_access.contract_reference.contract_id
                == binding.payload["contract_id"]
                and view.tool_result_access.contract_reference.contract_digest
                == binding.payload["contract_digest"]
            ]
        for view in views[:3]:
            selected = response.get(view.tool_result_access.response_field)
            if selected == "":
                continue
            self._require_binding(binding, view)
            content = encode_sorted_json_bytes(_presentation_object(selected))
            if len(content) > MAX_PRESENTATION_BYTES:
                raise ValueError("presentation_result_too_large")
            with self.storage_provider.session() as session, session.transaction() as scope:
                principal = self._require_current(session, scope)
                turn = session.function_tool_turns.for_run(
                    job_id=settled.reservation.approval.payload["job_id"],
                    run_id=settled.reservation.approval.payload["run_id"],
                )
                if turn is None:
                    continue
                canonical = require_function_tool_turn(turn)
                self._require_conversation(session, canonical.conversation_id)
                stored = StoredObject(ObjectId.from_bytes(content), len(content))
                event = session.plugin_view_results.capture(
                    scope=scope,
                    principal_scope=principal,
                    expected=settled,
                    view=activated_plugin_view_type_value(view),
                    binding=binding,
                    stored=stored,
                )
                if event is not None:
                    session.structured_content.publish(
                        brane_id=event.payload["result_id"],
                        schema_id=PLUGIN_VIEW_RESULT_BRANE_TYPE,
                        content=content,
                        scope=scope,
                    )
                self._require_current(session, scope)

    def _eligible(self, session, event, renderers, conversation_id):
        value = event.payload
        if value["conversation_id"] != conversation_id:
            raise ValueError("presentation_result_conversation_changed")
        captured = to_json_compatible(value["view"])
        view = renderers.resolve(captured, event.sequence)
        binding = SavedToolBinding(value["binding"])
        # The canonical capture already proves local service admission. Reading
        # its immutable bytes must not prepare a new invocation against today's
        # settings, connection or tool grants.
        self._require_capture_provenance(binding, captured)
        current = session.tool_invocations.get(value["invocation_id"])
        if (
            current is None
            or current.settlement is None
            or current.settlement["settlement"] != "succeeded"
            or current.settlement_event_id != value["settlement_event_id"]
            or current.reservation.approval.payload["job_id"] != value["job_id"]
            or current.reservation.approval.payload["run_id"] != value["run_id"]
            or current.reservation.approval.actor_id != event.actor_id
            or current.reservation.approval.payload["saved_profile_tool_binding_digest"]
            != binding.digest
        ):
            raise ValueError("presentation_result_settlement_changed")
        turn = session.function_tool_turns.for_run(job_id=value["job_id"], run_id=value["run_id"])
        if turn is None:
            raise ValueError("presentation_result_conversation_unavailable")
        canonical = require_function_tool_turn(turn)
        if (canonical.conversation_id, canonical.turn_id) != (
            value["conversation_id"],
            value["turn_id"],
        ):
            raise ValueError("presentation_result_conversation_changed")
        return {
            "source_binding_digest": binding.digest,
            "result_id": value["result_id"],
            "conversation_id": value["conversation_id"],
            "turn_id": value["turn_id"],
            "captured_at": event.created_at,
            "view": view,
        }

    def list(self, *, conversation_id):
        require_correlation_id(conversation_id)
        items = []
        with self.storage_provider.session(readonly=True) as session, session.read_snapshot():
            principal = self._require_current(session)
            events = session.plugin_view_results.read(
                principal_scope=principal, conversation_id=conversation_id
            )
            if events:
                try:
                    self._require_conversation(session, conversation_id)
                except ValueError, RuntimeError:
                    events = ()
            # An empty canonical capture inventory has no renderer to resolve.
            # Do not hold scarce storage while validating unrelated UI bundles.
            if events:
                renderers = self._result_renderers(session)
                shown = []
                focus_version_id = None
                for event in events:
                    # The immutable object, source and view identify the same presentation
                    # across separate invocations. The newest eligible capture represents it.
                    value = event.payload
                    presentation = (value["content_object_id"], value["binding"], value["view"])
                    if presentation in shown:
                        continue
                    try:
                        item = self._eligible(session, event, renderers, conversation_id)
                        if focus_version_id is None:
                            _, revision = session.relevance_messages.focus_revision(conversation_id)
                            focus_version_id = f"{conversation_id}@messages:{revision}"
                        items.append({**item, "focus_version_id": focus_version_id})
                    except ValueError, RuntimeError:
                        continue
                    shown.append(presentation)
                    if len(items) == 3:
                        break
            self._require_current(session)
        return {"schema_version": 1, "items": items}

    def _selected_result(self, session, *, conversation_id, result_id, source_binding_digest, view):
        principal = self._require_current(session)
        rows = session.plugin_view_results.read(
            principal_scope=principal, conversation_id=conversation_id, result_id=result_id
        )
        if len(rows) != 1:
            raise ValueError("presentation_result_unavailable")
        event = rows[0]
        self._require_conversation(session, conversation_id)
        offer = self._eligible(session, event, self._result_renderers(session), conversation_id)
        expected = {
            key: offer["view"][key]
            for key in (
                "declaring_plugin_id",
                "plugin_version",
                "view_type_id",
                "declaration_digest",
                "manifest_digest",
                "activation_lifecycle_revision",
                "runtime_artifact_revision",
            )
        }
        if expected != view or offer["source_binding_digest"] != source_binding_digest:
            raise ValueError("presentation_result_renderer_changed")
        self._require_current(session)
        return event, offer

    def read(
        self,
        *,
        conversation_id,
        result_id,
        source_binding_digest,
        view,
        include_record_labels=False,
    ):
        require_correlation_id(conversation_id)
        require_correlation_id(result_id)
        selector = dict(
            conversation_id=conversation_id,
            result_id=result_id,
            source_binding_digest=source_binding_digest,
            view=view,
        )
        with self.storage_provider.session(readonly=True) as session, session.read_snapshot():
            event, offer = self._selected_result(session, **selector)
            raw = session.structured_content.read(
                brane_id=event.payload["result_id"],
                schema_id=PLUGIN_VIEW_RESULT_BRANE_TYPE,
                object_id=ObjectId(event.payload["content_object_id"]),
                max_bytes=MAX_PRESENTATION_BYTES,
            )
            self._require_current(session)
        if raw is None or len(raw) != event.payload["content_size_bytes"]:
            raise ValueError("presentation_result_content_unavailable")
        data = freeze_json_like(_presentation_object(raw.decode("utf-8")))
        # Parsing holds no database snapshot. Recheck the capture, private scope
        # and renderer together in fresh state before disclosure.
        with self.storage_provider.session(readonly=True) as session, session.read_snapshot():
            current, _ = self._selected_result(session, **selector)
            if current != event:
                raise ValueError("presentation_result_changed")
            labels = None
            if include_record_labels and isinstance(data, Mapping):
                try:
                    labels = historical_result_labels(
                        home=self.home,
                        roots=self.roots,
                        runtime=self.runtime,
                        session=session,
                        principal=self._principal,
                        event=current,
                        view=offer["view"],
                        data=data,
                    )
                except ValueError, RuntimeError:
                    # An unavailable name must not cost the user their original table.
                    labels = None
                if labels is not None:
                    self._require_current(session)
        return {
            "schema_version": 1,
            "subject": {
                "kind": "tool_result",
                **{
                    key: offer[key]
                    for key in ("result_id", "conversation_id", "turn_id", "captured_at")
                },
            },
            "data": data,
            **({"record_labels": labels} if labels is not None else {}),
        }
