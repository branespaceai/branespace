"""Opt-in presentation custody, separate from ephemeral raw tool transcripts."""

from collections.abc import Mapping
from pathlib import Path

from branespace.app.services.agents.runs.function_tools.inspection.turn_facts import (
    require_function_tool_turn,
)
from branespace.app.services.agents.tools.preparation.services import prepare_tool_services
from branespace.app.services.agents.tools.preparation.tools import resolve_typed_tool_projection
from branespace.app.services.extensions.runtime import current_runtime_loading_result
from branespace.app.services.extensions.views.catalog import (
    activated_plugin_view_type_value,
    list_activated_plugin_view_types,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.agents.delegations.function_tool_turns import (
    function_tool_turn_for_run,
)
from branespace.data_layer.sqlite.agents.delegations.tool_invocations import (
    SQLiteToolInvocationStore,
)
from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    database_path,
)
from branespace.data_layer.sqlite.extensions.views.results import SQLitePluginViewResultStore
from branespace.data_layer.sqlite.relevance.projections.message_source import (
    SQLiteMessageRelevanceSource,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBinding
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id

MAX_PRESENTATION_BYTES = 32768


class ToolViewResultService:
    def __init__(self, *, home, source_roots, mounted_runtime):
        self.home, self.roots, self.runtime = Path(home), tuple(source_roots), mounted_runtime
        self.sessions = SQLiteDatabaseSessionFactory(database_path(self.home))

    def _views(self):
        return tuple(
            view
            for view in list_activated_plugin_view_types(
                app_home=self.home, plugin_source_roots=self.roots
            )
            if view.bridge_version == 4
        )

    def _require_capture_provenance(self, binding, view):
        access = view.tool_result_access
        value = binding.payload
        if (
            access is None
            or value["source_class"] != "typed_capability"
            or value["authentication_class"] != "none"
            or value["schema_version"] != 2
            or value["provider_plugin_id"] != view.declaring_plugin_id
            or value["activated_manifest_digest"] != view.manifest_digest
            or value["runtime_artifact_revision"] != view.runtime_artifact_revision
            or value["provider_id"] != access.provider_id
            or value["capability_name"] != access.capability_name
            or value["contract_id"] != access.contract_reference.contract_id
            or value["contract_digest"] != access.contract_reference.contract_digest
        ):
            raise ValueError("presentation_result_source_changed")

    def _require_binding(self, binding, view):
        self._require_capture_provenance(binding, view)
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
        )
        if any(service.data_egress_class != "none" for _, service in services.services):
            raise ValueError("presentation_result_requires_local_source")
        services.require_current()
        return resolved

    def capture(self, *, binding, settled, response):
        if settled.settlement is None or settled.settlement["settlement"] != "succeeded":
            return
        views = [
            view
            for view in self._views()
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
            data = parse_bounded_json(selected, maximum_bytes=MAX_PRESENTATION_BYTES)
            if not isinstance(data, Mapping):
                raise ValueError("presentation_result_not_object")
            content = canonical_json_bytes(data)
            if len(content) > MAX_PRESENTATION_BYTES:
                raise ValueError("presentation_result_too_large")
            stored = LocalObjectStore(root=self.home / "objects").put(content)
            with self.sessions.existing() as connection:
                transactions = SQLiteUnitOfWork(connection)
                with transactions.transaction() as scope:
                    turn = function_tool_turn_for_run(
                        connection,
                        job_id=settled.reservation.approval.payload["job_id"],
                        run_id=settled.reservation.approval.payload["run_id"],
                    )
                    if turn is None:
                        continue
                    require_function_tool_turn(turn)
                    SQLitePluginViewResultStore(connection, transactions).capture(
                        scope=scope,
                        expected=settled,
                        view=activated_plugin_view_type_value(view),
                        binding=binding,
                        stored=stored,
                    )

    def _eligible(self, connection, event, views):
        value = event.payload
        view = next(
            (
                item
                for item in views
                if activated_plugin_view_type_value(item) == to_json_compatible(value["view"])
            ),
            None,
        )
        if view is None:
            raise ValueError("presentation_result_renderer_changed")
        binding = SavedToolBinding(value["binding"])
        # The canonical capture already proves local service admission. Reading
        # its immutable bytes must not prepare a new invocation against today's
        # settings, connection or tool grants.
        self._require_capture_provenance(binding, view)
        current = SQLiteToolInvocationStore(
            connection, transactions=SQLiteUnitOfWork(connection)
        ).get(value["invocation_id"])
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
        turn = function_tool_turn_for_run(
            connection, job_id=value["job_id"], run_id=value["run_id"]
        )
        if turn is None:
            raise ValueError("presentation_result_conversation_unavailable")
        canonical = require_function_tool_turn(turn)
        if (canonical.conversation_id, canonical.turn_id) != (
            value["conversation_id"],
            value["turn_id"],
        ):
            raise ValueError("presentation_result_conversation_changed")
        _, revision = SQLiteMessageRelevanceSource(connection).focus_revision(
            value["conversation_id"]
        )
        return {
            "focus_version_id": f"{value['conversation_id']}@messages:{revision}",
            "source_binding_digest": binding.digest,
            "result_id": value["result_id"],
            "conversation_id": value["conversation_id"],
            "turn_id": value["turn_id"],
            "captured_at": event.created_at,
            "view": activated_plugin_view_type_value(view),
        }

    def list(self, *, conversation_id):
        require_correlation_id(conversation_id)
        views, items = self._views(), []
        with self.sessions.readonly() as connection:
            for event in SQLitePluginViewResultStore(connection, SQLiteUnitOfWork(connection)).read(
                conversation_id=conversation_id
            ):
                try:
                    items.append(self._eligible(connection, event, views))
                except ValueError, RuntimeError:
                    continue
                if len(items) == 3:
                    break
        return {"schema_version": 1, "items": items}

    def read(self, *, conversation_id, result_id, source_binding_digest, view):
        require_correlation_id(conversation_id)
        require_correlation_id(result_id)
        views = self._views()
        with self.sessions.readonly() as connection:
            rows = SQLitePluginViewResultStore(connection, SQLiteUnitOfWork(connection)).read(
                conversation_id=conversation_id, result_id=result_id
            )
            if len(rows) != 1:
                raise ValueError("presentation_result_unavailable")
            event = rows[0]
            offer = self._eligible(connection, event, views)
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
            raw = LocalObjectStore(root=self.home / "objects").get_bounded(
                ObjectId(event.payload["content_object_id"]), max_bytes=MAX_PRESENTATION_BYTES
            )
            if raw is None or len(raw) != event.payload["content_size_bytes"]:
                raise ValueError("presentation_result_content_unavailable")
            data = parse_bounded_json(raw.decode("utf-8"), maximum_bytes=MAX_PRESENTATION_BYTES)
            self._eligible(connection, event, self._views())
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
        }
