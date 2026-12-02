from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.computer.resources.resource_primitives import (
    ComputerResourceBindingValidationError,
    _require_identifier,
    _require_sha256,
    _sha256_envelope,
)

COMPUTER_SELECTION_ID_DIGEST_PROTOCOL = "computer.resource.selection_id.v1"
COMPUTER_SHELL_SELECTION_SCOPE = "computer.resource.shell_selection"
COMPUTER_SHELL_SELECTION_KEY = "reviewed_shell"


@dataclass(frozen=True, slots=True, repr=False)
class ComputerSelectionId:
    """Opaque durable identity for one exact provider-owned computer resource.

    The value records selection intent only. It is not a mounted resource
    reference, runtime binding, bearer, approval, or execution authority.
    """

    value: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "value",
            _require_sha256("computer_selection_id", self.value),
        )

    def __str__(self) -> str:
        return self.value

    def __repr__(self) -> str:
        return "<computer selection id>"


def derive_computer_selection_id(
    *,
    provider_plugin_id: str,
    provider_id: str,
    provider_resource_id: str,
) -> ComputerSelectionId:
    """Derive one restart-stable opaque id from an exact private provider route."""

    selection = {
        "provider_plugin_id": _require_identifier(
            "provider_plugin_id",
            provider_plugin_id,
        ),
        "provider_id": _require_identifier("provider_id", provider_id),
        "provider_resource_id": _require_identifier(
            "provider_resource_id",
            provider_resource_id,
        ),
    }
    return ComputerSelectionId(
        _sha256_envelope(
            COMPUTER_SELECTION_ID_DIGEST_PROTOCOL,
            "selection",
            selection,
        )
    )


def parse_computer_selection_id(value: Any) -> ComputerSelectionId:
    """Parse the public opaque digest without accepting typed subclasses."""

    return ComputerSelectionId(_require_sha256("computer_selection_id", value))


def revalidate_computer_selection_id(value: Any) -> ComputerSelectionId:
    if type(value) is not ComputerSelectionId:
        raise ComputerResourceBindingValidationError(
            "computer_selection_id must be a ComputerSelectionId."
        )
    snapshot = parse_computer_selection_id(object.__getattribute__(value, "value"))
    if snapshot != value:
        raise ComputerResourceBindingValidationError("computer_selection_id is invalid.")
    return value


__all__ = (
    "COMPUTER_SELECTION_ID_DIGEST_PROTOCOL",
    "COMPUTER_SHELL_SELECTION_KEY",
    "COMPUTER_SHELL_SELECTION_SCOPE",
    "ComputerSelectionId",
    "derive_computer_selection_id",
    "parse_computer_selection_id",
    "revalidate_computer_selection_id",
)
