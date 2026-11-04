"""Retain only complete exchanges already released by the host's settled custody.

This owner neither accepts worker values nor replays tools. It runs after the
existing request validator and source/model release authority have succeeded.
Each source is immutable private structured content in the selected database.
"""

import json
from hashlib import sha256
from threading import get_ident
from uuid import uuid4

from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_EVENT_SOURCE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
)
from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.compaction import ContextSourceSpan, ContextUnit
from branespace.kernel.domain.model_context.native_request import native_request_bytes
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_EVENT_SOURCE,
    CONTEXT_TOOL_SOURCE_BRANE,
    CONTEXT_TOOL_SOURCE_RECORDED,
    CONVERSATION_TOOL_SOURCE,
    TOOL_SOURCE_CONTENT,
    TOOL_SOURCE_FACT,
    TOOL_SOURCE_SCHEMA,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.branes import RelationTargetType
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray
from branespace.kernel.domain.substrate.objects import ObjectId

from .journal import _append, _brane, _journal_transaction, _link, _require_owned
from .readback import _require_link
from .sources import ConversationContextOwner


def _require_disclosure(session, run_id, move_id, invocation_id, *, live=False):
    move = session.runtime.get_move(move_id)
    intents = session.events.list_events_by_type(
        event_types=(AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,), move_id=move_id, limit=2
    )
    starts = session.events.list_events_by_type(
        event_types=(MODEL_INVOCATION_STARTED_EVENT_TYPE,), invocation_id=invocation_id, limit=2
    )
    if (
        move is None
        or move.run_id != run_id
        or move.move_type != AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE
        or (live and move.state.value != "running")
        or len(intents) != 1
        or len(starts) != 1
    ):
        raise ContextBudgetError("tool context disclosure evidence unavailable")
    intent, started = intents[0], starts[0]
    if (
        intent.source != AGENT_RUN_EVENT_SOURCE
        or intent.payload["run_id"] != run_id
        or intent.payload["move_id"] != move_id
        or intent.payload["child_model_invocation_id"] != invocation_id
        or started.source != MODEL_INVOCATION_EVENT_SOURCE
        or started.payload["invocation_id"] != invocation_id
        or started.payload["capability_name"] != "model.infer"
        or intent.sequence >= started.sequence
        or any(
            intent.payload[left] != started.payload[right]
            for left, right in (
                ("agent_provider_plugin_id", "caller_plugin_id"),
                ("model_provider_id", "selected_provider_id"),
                ("model_provider_plugin_id", "selected_provider_plugin_id"),
                ("model_id", "selected_model_id"),
            )
        )
    ):
        raise ContextBudgetError("tool context disclosure evidence invalid")
    return started


def require_settled_native(session, run_id, group):
    result = group[-1]
    move_id = result.get("settled_move_id")
    if move_id is None:
        return
    role = result["tool_alias"]
    move = session.runtime.get_move(move_id)
    if (
        role not in {"computer_execution", "image_generation", "web_search"}
        or move is None
        or move.id != result["model_call_id"]
        or move.run_id != run_id
        or move.move_type != "agent.run." + role + ".v1"
        or move.state.value != "completed"
    ):
        raise ContextBudgetError("settled native context evidence changed")


def settled_groups(exchange):
    """Preserve proposal/result correlation; unknown or partial data rejects."""
    pending, result, seen = None, [], set()
    for entry in exchange:
        identity = (entry["model_call_id"], entry["tool_alias"])
        if entry["kind"] == "proposal":
            if pending is not None or identity[0] in seen:
                raise ContextBudgetError("unsettled context exchange")
            pending = entry
        else:
            if entry["settlement"] not in {"succeeded", "failed"} or (
                entry["kind"] == "failure"
                and entry["effect_certainty"] not in {"no_effect", "confirmed_effect"}
            ):
                raise ContextBudgetError("uncertain context exchange")
            if pending is None:
                if (
                    entry["kind"] != "failure"
                    or entry["stage"] != "proposal"
                    or identity[0] in seen
                ):
                    raise ContextBudgetError("context exchange correlation unavailable")
                result.append((entry,))
            else:
                if (pending["model_call_id"], pending["tool_alias"]) != identity:
                    raise ContextBudgetError("context exchange correlation changed")
                result.append((pending, entry))
            seen.add(identity[0])
            pending = None
    if pending is not None:
        raise ContextBudgetError("unsettled context exchange")
    return tuple(result)


class RetainedToolContext:
    def __init__(self, owner, run_id):
        if type(owner) is not ConversationContextOwner:
            raise ContextBudgetError("tool context owner unavailable")
        self.owner, self.run_id, self._sources = owner, run_id, {}
        self._thread = get_ident()

    def units(self, exchange, *, disclosure_move_id, disclosure_invocation_id, require_authority):
        """Consume host-validated exchange data; an empty value has no effect.

        Custom iterables are not this value contract. Nonempty retention owns
        its fresh source/Run/grant checks inside the publication transaction.
        Later model disclosure always has its own admission.
        """
        if type(exchange) not in (tuple, FrozenJsonArray):
            raise ContextBudgetError("tool context exchange must be host value data")
        captured_run = self.owner.claimed.run_id or self.owner.bound_run_id
        if get_ident() != self._thread or (captured_run is not None and self.run_id != captured_run):
            raise ContextBudgetError("tool context Run binding changed")
        groups = settled_groups(exchange)
        if not groups:
            return ()
        return self._retain_units(
            groups, disclosure_move_id=disclosure_move_id,
            disclosure_invocation_id=disclosure_invocation_id, require_authority=require_authority,
        )

    def _retain_units(
        self, groups, *, disclosure_move_id, disclosure_invocation_id, require_authority
    ):
        result = []
        with _journal_transaction(self.owner.storage_provider) as (session, scope):
            self.owner.require_in_session(session)
            require_authority(session, scope=scope)
            run = session.runtime.get_run(self.run_id)
            turn = self.owner.current_turn(session)
            if (
                run is None
                or run.state.value != "running"
                or (turn.run_id or self.owner.bound_run_id) != self.run_id
            ):
                raise ContextBudgetError("tool context Run binding changed")
            started = _require_disclosure(
                session, self.run_id, disclosure_move_id, disclosure_invocation_id, live=True
            )
            for group in groups:
                require_settled_native(session, self.run_id, group)
                body = native_request_bytes({"tool_exchange": list(group)})
                digest = sha256(body).hexdigest()
                unit = self._sources.get(digest)
                if unit is None:
                    source_id = _brane(
                        session, scope, self.owner.principal, CONTEXT_TOOL_SOURCE_BRANE, None
                    )
                    content = session.structured_content.publish(
                        brane_id=source_id,
                        schema_id=TOOL_SOURCE_SCHEMA,
                        content=body,
                        scope=scope,
                    )
                    _link(
                        session,
                        scope,
                        CONVERSATION_TOOL_SOURCE,
                        None,
                        ("conversation", "brane", self.owner.conversation_id),
                        ("source", "brane", source_id),
                    )
                    _link(
                        session,
                        scope,
                        TOOL_SOURCE_CONTENT,
                        None,
                        ("source", "brane", source_id),
                        ("content", "object", str(content.object_id)),
                    )
                    fact = _append(
                        session,
                        scope,
                        CONTEXT_TOOL_SOURCE_RECORDED,
                        None,
                        {
                            "source_id": source_id,
                            "source_revision": str(content.object_id),
                            "run_id": self.run_id,
                            "turn_id": turn.turn_id,
                            "conversation_id": self.owner.conversation_id,
                            "model_call_id": group[-1]["model_call_id"],
                            "entry_count": len(group),
                            "disclosure_move_id": disclosure_move_id,
                            "disclosure_invocation_id": disclosure_invocation_id,
                            "disclosure_started_event_id": started.id,
                            "portable_schema": TOOL_SOURCE_SCHEMA,
                            "content_digest": digest,
                        },
                    )
                    _link(
                        session,
                        scope,
                        TOOL_SOURCE_FACT,
                        None,
                        ("source", "brane", source_id),
                        ("fact", "event", fact.id),
                    )
                    text = body.decode("utf-8")
                    unit = ContextUnit(
                        uuid4().hex,
                        text,
                        "tool_exchange",
                        (ContextSourceSpan(source_id, str(content.object_id), 0, len(text)),),
                        True,
                        False,
                    )
                result.append((digest, unit))
            require_authority(session, scope=scope)
        # Publish process-local custody only after the selected-store commit.
        self._sources.update(result)
        return tuple(unit for _, unit in result)


def read_tool_source(session, owner, source):
    _require_owned(session, source.source_id, owner.principal, CONTEXT_TOOL_SOURCE_BRANE)
    _require_link(
        session,
        CONVERSATION_TOOL_SOURCE,
        (
            ("conversation", "brane", owner.conversation_id),
            ("source", "brane", source.source_id),
        ),
    )
    relations = session.relations.list_relations_for_target_by_types(
        target_type="brane", target_id=source.source_id, relation_types=(TOOL_SOURCE_FACT,), limit=2
    )
    if len(relations) != 1 or len(relations[0].participants) != 2:
        raise ContextBudgetError("tool context source fact unavailable")
    target = relations[0].participants[1]
    if target.target_type is not RelationTargetType.EVENT:
        raise ContextBudgetError("tool context source fact invalid")
    _require_link(
        session,
        TOOL_SOURCE_FACT,
        (("source", "brane", source.source_id), ("fact", "event", target.target_id)),
    )
    fact = session.events.get_event(target.target_id)
    if (
        fact is None
        or fact.source != CONTEXT_EVENT_SOURCE
        or fact.event_type != CONTEXT_TOOL_SOURCE_RECORDED
        or fact.payload["source_id"] != source.source_id
        or fact.payload["source_revision"] != source.source_revision
        or fact.payload["conversation_id"] != owner.conversation_id
        or fact.payload["portable_schema"] != TOOL_SOURCE_SCHEMA
    ):
        raise ContextBudgetError("tool context source fact invalid")
    started = _require_disclosure(
        session,
        fact.payload["run_id"],
        fact.payload["disclosure_move_id"],
        fact.payload["disclosure_invocation_id"],
    )
    if (
        started.id != fact.payload["disclosure_started_event_id"]
        or started.sequence >= fact.sequence
    ):
        raise ContextBudgetError("tool context source disclosure changed")
    _require_link(
        session,
        TOOL_SOURCE_CONTENT,
        (
            ("source", "brane", source.source_id),
            ("content", "object", source.source_revision),
        ),
    )
    identity = ObjectId(source.source_revision)
    metadata = session.structured_content.inspect_reference(
        brane_id=source.source_id,
        schema_id=TOOL_SOURCE_SCHEMA,
        object_id=identity,
    )
    content = session.structured_content.read(
        brane_id=source.source_id,
        schema_id=TOOL_SOURCE_SCHEMA,
        object_id=identity,
        max_bytes=metadata.size_bytes,
    )
    if (
        content is None
        or len(content) != metadata.size_bytes
        or sha256(content).hexdigest() != fact.payload["content_digest"]
    ):
        raise ContextBudgetError("tool context source unavailable")
    text = content.decode("utf-8")
    if source.start != 0 or source.end != len(text):
        raise ContextBudgetError("tool context source must remain indivisible")
    payload = json.loads(text)
    if set(payload) != {"tool_exchange"} or len(settled_groups(payload["tool_exchange"])) != 1:
        raise ContextBudgetError("tool context source invalid")
    if (
        len(payload["tool_exchange"]) != fact.payload["entry_count"]
        or payload["tool_exchange"][-1]["model_call_id"] != fact.payload["model_call_id"]
    ):
        raise ContextBudgetError("tool context source correlation changed")
    require_settled_native(session, fact.payload["run_id"], tuple(payload["tool_exchange"]))
    return text
