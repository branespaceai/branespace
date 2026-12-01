"""Content-free validation of captured Spatial provider inventories."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from tools.compatibility.compatibility_primitives import canonical_json_bytes
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError

_PROVIDER_ID = "ai.branespace.relevance.local_vector.query"
_PROVIDER_PLUGIN_ID = "ai.branespace.relevance.local_vector"
_CAPABILITY_NAME = "relevance.query"


@dataclass(frozen=True, slots=True, repr=False)
class SpatialTargetInventory:
    """Bounded ordered identities retained only for the live Safari journey."""

    identities: tuple[tuple[str, str, str], ...]

    def __post_init__(self) -> None:
        if (
            not self.identities
            or len(self.identities) > 24
            or len({identity[0] for identity in self.identities}) != len(self.identities)
            or any(
                len(identity) != 3 or any(not _bounded_identity(value) for value in identity)
                for identity in self.identities
            )
        ):
            raise WebShellAcceptanceError("Spatial target inventory is invalid")

    @property
    def sha256(self) -> str:
        return sha256_digest(canonical_json_bytes([list(identity) for identity in self.identities]))

    def __repr__(self) -> str:
        return f"SpatialTargetInventory(count={len(self.identities)}, identities=<private>)"


def inventory_from_observer(
    snapshot: object,
    *,
    expected_state: str,
    pending: bool = False,
) -> SpatialTargetInventory | None:
    """Validate a closed observer summary without retaining provider payload data."""

    if type(snapshot) is not dict:
        raise WebShellAcceptanceError("Spatial response observer result is invalid")
    last = snapshot.get("last")
    if (
        type(snapshot.get("count")) is not int
        or snapshot["count"] < 1
        or snapshot.get("pending") is not pending
        or snapshot.get("failure") is not None
        or type(last) is not dict
        or last.get("kind") != "projection"
        or last.get("state") != expected_state
        or last.get("providerId") != _PROVIDER_ID
        or last.get("providerPluginId") != _PROVIDER_PLUGIN_ID
        or last.get("capabilityName") != _CAPABILITY_NAME
        or last.get("cacheNoStore") is not True
        or type(last.get("nodeCount")) is not int
        or type(last.get("edgeCount")) is not int
        or not 0 <= last["nodeCount"] <= 48
        or not 0 <= last["edgeCount"] <= 24
    ):
        raise WebShellAcceptanceError("Spatial validated provider response changed")
    identities = identity_inventory(last.get("identities"))
    if len(identities) != last["edgeCount"] or len(identities) > last["nodeCount"]:
        raise WebShellAcceptanceError("Spatial provider inventory cardinality changed")
    if expected_state == "empty":
        if identities:
            raise WebShellAcceptanceError("Spatial empty response contained targets")
        return None
    return SpatialTargetInventory(identities)


def identity_inventory(value: object) -> tuple[tuple[str, str, str], ...]:
    """Parse an ordered DOM identity triple list without accepting coercions."""

    if type(value) is not list:
        raise WebShellAcceptanceError("Spatial identity inventory is invalid")
    result: list[tuple[str, str, str]] = []
    for raw in value:
        if type(raw) is not list or len(raw) != 3 or any(type(item) is not str for item in raw):
            raise WebShellAcceptanceError("Spatial identity inventory is invalid")
        result.append((raw[0], raw[1], raw[2]))
    return tuple(result)


def is_ordered_identity_subset(
    candidate: tuple[tuple[str, str, str], ...],
    complete: tuple[tuple[str, str, str], ...],
) -> bool:
    """Return whether decorations are a unique ordered subset of the canonical list."""

    if len(set(candidate)) != len(candidate):
        return False
    positions = {identity: index for index, identity in enumerate(complete)}
    indexes = [positions.get(identity) for identity in candidate]
    return all(index is not None for index in indexes) and indexes == sorted(indexes)


def complete_related_identity_observation(
    inventory: SpatialTargetInventory,
    *,
    related_value: object,
    reader_value: object,
) -> dict[str, object]:
    """Validate complete Related parity independently of capped decoration."""

    related = identity_inventory(related_value)
    reader = identity_inventory(reader_value)
    if (
        len(inventory.identities) <= 6
        or related != inventory.identities
        or not is_ordered_identity_subset(reader, inventory.identities)
    ):
        raise WebShellAcceptanceError(
            "Spatial Related targets differ from the complete validated inventory"
        )
    return {
        "inventory_sha256": inventory.sha256,
        "reader_decoration_count": len(reader),
        "target_count": len(related),
    }


def sha256_digest(raw: bytes) -> str:
    return f"sha256:{hashlib.sha256(raw).hexdigest()}"


def _bounded_identity(value: object) -> bool:
    return (
        type(value) is str
        and 1 <= len(value.encode("utf-8")) <= 255
        and not any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    )


__all__ = (
    "SpatialTargetInventory",
    "complete_related_identity_observation",
    "identity_inventory",
    "inventory_from_observer",
    "is_ordered_identity_subset",
    "sha256_digest",
)
