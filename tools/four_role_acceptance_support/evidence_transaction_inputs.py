"""Closed input normalization for four-role evidence transactions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from tools.four_role_acceptance_support.base import FourRoleAcceptanceError


def normalize_records(
    records: Mapping[str, bytes],
    *,
    gate_ids: Sequence[str],
    maximum_bytes: int,
) -> dict[str, bytes]:
    if set(records) != set(gate_ids) or len(records) != len(gate_ids):
        raise FourRoleAcceptanceError("Evidence transaction requires the exact nine gates.")
    normalized: dict[str, bytes] = {}
    for gate_id in gate_ids:
        contents = records[gate_id]
        if type(contents) is not bytes or not contents or len(contents) > maximum_bytes:
            raise FourRoleAcceptanceError("Evidence transaction record is invalid.")
        normalized[gate_id] = contents
    return normalized


def normalize_identities(
    identities: Mapping[str, tuple[int, int]],
    *,
    gate_ids: Sequence[str],
) -> dict[str, tuple[int, int]]:
    if set(identities) != set(gate_ids) or len(identities) != len(gate_ids):
        raise FourRoleAcceptanceError("Evidence transaction identities are incomplete.")
    normalized: dict[str, tuple[int, int]] = {}
    for gate_id in gate_ids:
        identity = identities[gate_id]
        if (
            type(identity) is not tuple
            or len(identity) != 2
            or any(type(item) is not int or item < 0 for item in identity)
            or identity[1] == 0
        ):
            raise FourRoleAcceptanceError("Evidence transaction identity is invalid.")
        normalized[gate_id] = identity
    return normalized


__all__ = ("normalize_identities", "normalize_records")
