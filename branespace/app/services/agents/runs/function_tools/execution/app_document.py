"""Admit an app operation only from the owning Run's settled model proposal."""

from uuid import uuid4

from branespace.app.services.agents.sessions.context.app_history import (
    function_recipients,
    is_protected,
    missing_recipients,
)
from branespace.app.services.agents.tools.execution.local import ToolInvocationOutcomeUnknown
from branespace.app.services.extensions.views.live_document import (
    APP_DOCUMENT_OPERATION_EVENT,
    APP_DOCUMENT_OPERATION_SOURCE,
    AppPreviewOutcomeUnknown,
    LiveDocumentGrant,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.authority.scopes import UNIFIED_FUNCTION_TOOLS_PROFILE
from branespace.kernel.domain.tools.agent.execution.worker_values import (
    TOOL_OBSERVATION_SCHEMA_ID,
    ToolObservation,
)


class AppDocumentRun:
    def __init__(self, grant, callbacks, prepared, turn, claim):
        binding = claim.binding
        if (
            type(grant) is not LiveDocumentGrant
            or binding.payload["execution_profile"] != UNIFIED_FUNCTION_TOOLS_PROFILE
            or grant.review["conversation"] != turn.conversation_id
            or grant.review["profile"] != prepared.profile.record.preset_id
            or grant.review["revision"] != prepared.profile.record.revision
        ):
            raise ValueError("app_profile_changed")
        self.grant, self.binding, self.memory = grant, binding, prepared.memory
        self.run_id, self.conversation = claim.run.id, turn.conversation_id
        self.callbacks = callbacks
        self.profile = prepared.profile
        existing = [item.definition.payload["tool_alias"] for item in callbacks._definitions]
        aliases = [f"tool_{i:04}" for i in range(1, 33) if f"tool_{i:04}" not in existing]
        if len(aliases) < 2 or existing and aliases[0] <= max(existing):
            raise ValueError("app_tool_catalogue_full")
        self.tools = dict(zip(aliases[:2], grant.tools.values(), strict=True))
        self.definitions = [
            tool.model_definition(alias).payload for alias, tool in self.tools.items()
        ]
        self._pending = None
        grant.claim(self.run_id)

    def for_retention(self, exchange):
        return tuple(frame for frame in exchange if frame.get("tool_alias") not in self.tools)

    def restore_live_exchange(self, original, retained):
        # Compaction can retire older saved-tool groups. Keep volatile document replies
        # in their original place, without creating stored context sources for drafts.
        present = {frame["model_call_id"] for frame in retained}
        return [
            frame
            for frame in original
            if frame.get("tool_alias") in self.tools or frame["model_call_id"] in present
        ]

    def require_current(self, session):
        self.grant.require_current()
        recipients = function_recipients(session, self.binding, self.memory, self.profile)
        if (
            not is_protected(session, self.conversation)
            or tuple(r.identity for r in recipients) != self.grant.review["recipients"]
            or missing_recipients(session, self.conversation, recipients)
        ):
            raise ValueError("app_recipients_changed")

    def admit(self, response, source_move, ordinal):
        tool = self.tools[response.tool_alias]
        if self._pending or ordinal > 32:
            raise ValueError("app_tool_budget_exhausted")
        args = tool.request.parse_arguments(response.arguments_json)
        content = canonical_json_bytes(args).decode()
        call_id = str(uuid4())
        self._pending = (
            tool,
            source_move,
            args,
            len(self.callbacks._custody._transcript),
            {
                "schema_version": 1,
                "kind": "proposal",
                "model_call_id": call_id,
                "tool_alias": response.tool_alias,
                "arguments_canonical_json": content,
            },
        )
        return dict(
            schema_id="agent.run.sequential.model_callback_result.v2",
            schema_version=2,
            transcript_ordinal=1,
            response_kind="tool_proposal",
            proposal_ordinal=ordinal,
            tool_ordinal=len(self.callbacks._definitions)
            + list(self.tools).index(response.tool_alias)
            + 1,
            model_call_id=call_id,
            arguments_canonical_json=content,
        )

    @property
    def pending(self):
        return self._pending is not None

    def invoke(self, value):
        tool, move, args, position, proposal = self._pending
        if value["arguments_canonical_json"] != proposal["arguments_canonical_json"]:
            raise ValueError("app_proposal_changed")
        callbacks = self.callbacks
        journal = callbacks._executor._journal

        def record(stage):
            with journal._storage.write("app_document_operation") as phase:
                if stage == "dispatched":
                    callbacks._model._bound.admission.require_model_release(
                        phase=phase, scope=phase.scope, source_binding_digests=()
                    )
                    callbacks._proposal_prefix(move, phase=phase)
                    self.require_current(phase.session)
                phase.session.events.append_in_current_transaction(
                    scope=phase.scope,
                    event_type=APP_DOCUMENT_OPERATION_EVENT,
                    source=APP_DOCUMENT_OPERATION_SOURCE,
                    actor_id="local.node.operator",
                    payload=dict(
                        schema_version=1,
                        source_id=self.run_id,
                        conversation_id=self.conversation,
                        run_id=self.run_id,
                        source_model_move_id=move,
                        model_call_id=proposal["model_call_id"],
                        contract_digest=tool.contract_digest,
                        proposal_ordinal=value["proposal_ordinal"],
                        state=stage,
                    ),
                )

        record("dispatched")
        try:
            result = self.grant.invoke(self.run_id, tool.operation, args)
        except AppPreviewOutcomeUnknown:
            try:
                record("outcome_unknown")
            except Exception as error:
                raise ToolInvocationOutcomeUnknown("app_preview_outcome_unknown") from error
            raise ToolInvocationOutcomeUnknown("app_preview_outcome_unknown") from None
        except Exception:
            record("unavailable")
            raise
        try:
            record(result["status"])
        except Exception as error:
            if result["status"] == "previewed":
                raise ToolInvocationOutcomeUnknown("app_preview_outcome_unknown") from error
            raise
        read_unavailable = result["status"] == "unavailable"
        observation = ToolObservation(
            dict(
                schema_id=TOOL_OBSERVATION_SCHEMA_ID,
                schema_version=1,
                model_call_id=proposal["model_call_id"],
                tool_alias=proposal["tool_alias"],
                settlement="failed" if read_unavailable else "succeeded",
                effect_certainty="confirmed" if result["status"] == "previewed" else "no_effect",
                stage="response",
                recovery="engine_may_replan",
                failure_kind="unavailable" if read_unavailable else None,
                diagnostic_code="presenter_unavailable" if read_unavailable else None,
            )
        )
        if read_unavailable:
            exchange = dict(observation.to_model_frame().payload, kind="failure")
        else:
            exchange = dict(
                schema_version=1,
                kind="success",
                model_call_id=proposal["model_call_id"],
                tool_alias=proposal["tool_alias"],
                settlement="succeeded",
                content_class="canonical_json",
                canonical_json_content=canonical_json_bytes(result).decode(),
            )
        callbacks._unified.add_app_exchange(
            position, proposal, exchange, document_status=result["status"]
        )
        self._pending = None
        return dict(
            schema_id="agent.run.tool_use.response.v1",
            schema_version=1,
            proposal_ordinal=value["proposal_ordinal"],
            transcript_ordinal=1,
            result_ordinal=None if read_unavailable else callbacks._protocol.results + 1,
            observation=dict(observation.payload),
        )

    def close(self):
        self._pending = None
        self.grant.release(self.run_id)
