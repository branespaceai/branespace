"""Host-authored handles for exactly delivered, completed native callbacks."""

from dataclasses import replace

from branespace.kernel.domain.model_context.native_request import native_request_bytes
from branespace.kernel.domain.substrate.json_values import to_json_compatible

from .session_values import _json_object, _require_handle_ordinals, _text_blocks


class SettledContextHandles:
    def __init__(self):
        self.results, self.handles = {}, {}

    def record(self, role, ordinal, move, request, result):
        if move is None or move.state.value != "completed":
            raise ValueError("Only completed callbacks can supply context.")
        # The plugin selects the per-role result ordinal, not the worker's
        # global protocol frame ordinal. Only completed callbacks enter here.
        identity = (role, 1 + sum(key[0] == role for key in self.results))
        if identity in self.results:
            raise ValueError("Settled callback context already exists.")
        exchange = [
            {
                "kind": "proposal",
                "model_call_id": move.id,
                "tool_alias": role,
                "arguments": to_json_compatible(request),
            },
            {
                "kind": "result",
                "model_call_id": move.id,
                "tool_alias": role,
                "settlement": "succeeded",
                "settled_move_id": move.id,
                "result": to_json_compatible(result),
            },
        ]
        self.results[identity] = native_request_bytes({"tool_exchange": exchange}).decode()

    def select(self, selection, ordinal):
        if type(selection) is not dict or set(selection) != {"role", "operation_ordinal"}:
            raise ValueError("Invalid settled callback selection.")
        key = (selection["role"], selection["operation_ordinal"])
        if type(key[1]) is not int or key not in self.results or ordinal in self.handles:
            raise ValueError("Settled callback context is unavailable.")
        text = self.results[key]
        if text in self.handles.values():
            raise ValueError("Settled callback already has a handle.")
        self.handles[ordinal] = text
        return text

    def layout(self, layout):
        selected = tuple(
            (ref.handle_ordinal, text)
            for ref, text in zip(layout.references, layout.text_inputs, strict=True)
            if ref.kind == "transient" and self.handles.get(ref.handle_ordinal) == text
        )
        if any(ref.handle_ordinal in self.handles for ref in layout.instruction_references):
            raise ValueError("Tool results cannot become model instructions.")
        return replace(layout, settled_results=selected)

    def transient_blocks(self, value, start):
        if set(value) == {"settled_result", "handle_ordinals"}:
            _require_handle_ordinals(value["handle_ordinals"], count=1, start=start)
            return (self.select(value["settled_result"], start),)
        if set(value) != {"blocks", "handle_ordinals"}:
            raise ValueError
        texts = _text_blocks(value["blocks"])
        _require_handle_ordinals(value["handle_ordinals"], count=len(texts), start=start)
        return texts

    def clear(self):
        self.results.clear()
        self.handles.clear()


def seal_blocks(host, operation, ordinal, payload):
    host._callback_protocol.begin_operation(operation, ordinal)
    try:
        value = _json_object(payload)
        with host._lock:
            if operation == "seal_base":
                if set(value) != {"blocks", "handle_ordinals"}:
                    raise ValueError
                texts = _text_blocks(value["blocks"])
                _require_handle_ordinals(value["handle_ordinals"], count=len(texts), start=0)
                if host._base_text is not None or texts != host._original_input:
                    raise ValueError
                host._base_text = texts
            else:
                host._transient_text.extend(
                    host._settled_context.transient_blocks(value, len(host._transient_text))
                )
        return host._callback_protocol.finish_success(
            operation=operation,
            semantic_ordinal=ordinal,
            role=None,
            durable_ordinal=None,
            requires_durable_currentness=False,
            result={},
        )
    except Exception:
        host._callback_protocol.finish_raised_protocol_failure(
            operation=operation, semantic_ordinal=ordinal
        )
