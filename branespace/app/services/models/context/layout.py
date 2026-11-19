"""Explicit input groups, validated before derived context replaces any text."""

from dataclasses import dataclass

from branespace.kernel.domain.model_context.budgets import ContextBudgetError

from .sources import conversation_units, history_texts


@dataclass(frozen=True, slots=True, repr=False)
class ConversationTextLayout:
    owner: object
    units: tuple
    payload: object
    groups: tuple
    prefix: tuple
    suffix: tuple
    issued: tuple

    @classmethod
    def capture(cls, *, source, messages, payload, groups, protected):
        if (
            source.context_owner is None
            or type(groups) is not tuple
            or len(groups) != len(messages)
            or len(source.messages) != len(messages)
        ):
            raise ContextBudgetError("explicit conversation context layout required")
        inputs = tuple(payload["input"])
        last, captured = None, []
        for message, group in zip(messages, groups, strict=True):
            if (
                type(group) is not tuple
                or len(group) != 2
                or any(type(value) is not int for value in group)
                or not 0 <= group[0] < group[1] <= len(inputs)
                or (last is not None and group[0] != last)
            ):
                raise ContextBudgetError(
                    "conversation context groups must be ordered and contiguous"
                )
            values = inputs[group[0] : group[1]]
            original_ids = tuple(id(block) for block in message.content)
            selected_ids = tuple(id(block) for block in values if id(block) in original_ids)
            if selected_ids != original_ids or any(
                block is current for block in values for current in protected
            ):
                raise ContextBudgetError("conversation context group changed protected input")
            captured.append(values)
            last = group[1]
        start = groups[0][0] if groups else 0
        end = groups[-1][1] if groups else 0
        return cls(
            source.context_owner,
            conversation_units(source.messages, owner=source.context_owner),
            payload,
            tuple(captured),
            inputs[:start],
            inputs[end:],
            tuple(message.content for message in messages),
        )

    def render(self, units, *, refresh=True):
        originals = {
            unit.handle: (unit, group, issued)
            for unit, group, issued in zip(self.units, self.groups, self.issued, strict=True)
        }
        for unit in units:
            original = originals.get(unit.handle)
            if original is not None and original[0] != unit:
                raise ContextBudgetError("original context unit changed")
        blocks = []
        for unit, text in zip(units, history_texts(units, refresh=refresh), strict=True):
            original = originals.get(unit.handle)
            if original is not None:
                if hasattr(unit.text, "read"):
                    issued_ids = {id(block) for block in original[2]}
                    replaced = False
                    for block in original[1]:
                        if id(block) in issued_ids:
                            if not replaced:
                                blocks.append({"type": "text", "text": text})
                                replaced = True
                        else:
                            blocks.append(block)
                else:
                    blocks.extend(original[1])
            else:
                # The typed role prevents a derived summary from impersonating
                # the current request. Strategy and source placement stay with
                # the consumer's explicit group layout.
                blocks.append(
                    {
                        "type": "text",
                        "text": f"[Branespace prior context: {unit.role}]\n{text}",
                    }
                )
        return {**self.payload, "input": [*self.prefix, *blocks, *self.suffix]}
