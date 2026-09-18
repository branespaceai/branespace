"""Shared ASCII-only scalar rendering for trusted-host presenters."""

from __future__ import annotations


def render_trusted_presenter_field(label: str, value: str) -> bytes:
    """Render one labelled scalar without terminal control characters."""

    if (
        type(label) is not str
        or not label
        or not label.isascii()
        or any(character < " " or character > "~" for character in label)
    ):
        raise ValueError("presenter field label is invalid.")
    return label.encode("ascii") + b" = " + quote_trusted_presenter_value(value)


def quote_trusted_presenter_value(value: str) -> bytes:
    """Escape one Unicode scalar string into printable ASCII bytes."""

    if type(value) is not str:
        raise TypeError("presenter field value is invalid.")
    rendered = ['"']
    for character in value:
        code_point = ord(character)
        if 0xD800 <= code_point <= 0xDFFF:
            raise ValueError("presenter field contains an unpaired surrogate.")
        if 0x20 <= code_point <= 0x7E:
            if character in {'"', "\\"}:
                rendered.append("\\")
            rendered.append(character)
        elif code_point <= 0xFFFF:
            rendered.append(f"\\u{code_point:04X}")
        else:
            supplementary = code_point - 0x10000
            high_surrogate = 0xD800 + (supplementary >> 10)
            low_surrogate = 0xDC00 + (supplementary & 0x3FF)
            rendered.append(f"\\u{high_surrogate:04X}\\u{low_surrogate:04X}")
    rendered.append('"')
    return "".join(rendered).encode("ascii")


__all__ = (
    "quote_trusted_presenter_value",
    "render_trusted_presenter_field",
)
