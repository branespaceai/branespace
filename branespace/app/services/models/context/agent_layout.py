"""An Agent places a host-issued history handle; request assembly stays explicit."""

import base64
import json
from dataclasses import dataclass

from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.native_request import native_request_bytes

from .sources import conversation_units, history_texts


def history_text(units, *, refresh=True):
    """Serialize typed data only. The engine supplies instructions and placement."""
    units = tuple(units)
    return native_request_bytes(
        {
            "conversation_history": [
                {"role": unit.role, "text": text}
                for unit, text in zip(units, history_texts(units, refresh=refresh), strict=True)
            ]
        }
    ).decode("utf-8")


def history_reference(source):
    """Issue one opaque placement marker, never the complete transcript body."""
    from branespace.app.services.agents.sessions.context.turn_context import conversation_context

    return native_request_bytes(
        {"deferred_conversation_history": conversation_context(source)}
    ).decode()


def _settled_text(text):
    """Render short output as data on the kept exchange, without changing its stored bytes."""
    document = json.loads(text)
    result = document["tool_exchange"][-1]
    if result["tool_alias"] != "computer_execution":
        return text
    response = result["result"]["response"]
    if response["outcome"] != "completed":
        return text
    streams = {}
    for name in ("stdout", "stderr"):
        # Host admission already verified the canonical base64 and byte count.
        stream = response.get(name)
        if not stream or not stream["complete"] or not 0 < stream["byte_count"] <= 4096:
            continue
        try:
            value = base64.b64decode(stream["data_base64"], validate=True).decode("utf-8")
        except ValueError:
            continue
        if all(char.isprintable() or char in "\r\n\t" for char in value):
            streams[name] = value
    if not streams:
        return text
    result["untrusted_output_utf8"] = streams
    return native_request_bytes(document).decode()


@dataclass(frozen=True, slots=True, repr=False)
class AgentContextLayout:
    owner: object
    units: tuple
    layout: object
    build_request: object
    updates: tuple
    restore_exchange: object = None

    @classmethod
    def capture(
        cls, *, source, layout, build_request, updates=(), tool_units=(), restore_exchange=None
    ):
        positions = [
            index for index, item in enumerate(layout.references) if item.kind == "history"
        ]
        units = conversation_units(source.messages, owner=source.context_owner)
        if (
            len(positions) != 1
            or layout.references[positions[0]].handle_ordinal != 0
            or layout.text_inputs[positions[0]] != history_reference(source)
        ):
            raise ContextBudgetError("exact conversation history handle must occur once")
        return cls(
            source.context_owner,
            (*units, *tool_units),
            layout,
            build_request,
            updates,
            restore_exchange,
        )

    def settled_exchange(self):
        return tuple(
            entry
            for _, text in self.layout.settled_results
            for entry in json.loads(text)["tool_exchange"]
        )

    def render(self, units, *, refresh=True):
        # Raw remaining exchanges retain their native pairing. Derived summaries
        # are labelled context in the engine's explicit history slot.
        history = tuple(unit for unit in units if unit.role != "tool_exchange")
        exchange_texts = tuple(
            unit.materialized_text for unit in units if unit.role == "tool_exchange"
        )
        settled = dict(getattr(self.layout, "settled_results", ()))
        # The engine places settled native results at their transient handles.
        # Only calls from the model's declared tool catalogue belong on its wire.
        settled_texts = set(settled.values())
        exchange = tuple(
            entry
            for text in exchange_texts
            if text not in settled_texts
            for entry in json.loads(text)["tool_exchange"]
        )
        if self.restore_exchange is not None:
            exchange = self.restore_exchange(exchange)
        raw = set(exchange_texts)
        texts = []
        for reference, text in zip(self.layout.references, self.layout.text_inputs, strict=True):
            if reference.kind == "history":
                text = history_text(history, refresh=refresh)
            elif reference.kind == "transient" and reference.handle_ordinal in settled:
                if text != settled[reference.handle_ordinal]:
                    raise ContextBudgetError("settled context handle changed")
                if text not in raw:
                    continue
                text = _settled_text(text)
            texts.append(text)
        payload = self.build_request((*texts, *self.updates)).payload
        return (
            {**payload, "tool_exchange": list(exchange)} if "tool_exchange" in payload else payload
        )
