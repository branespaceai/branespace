"""Semantic domain record selection under a native projection store."""

import heapq
from itertools import groupby

from branespace.kernel.domain.domain_records.projections import (
    _SHA256_DIGEST_PATTERN,
    DomainRecordProjectionConflict,
    _require_unpadded,
)
from branespace.kernel.domain.extensions.domain_records import MAX_ACTIVATED_DOMAIN_RECORD_TYPES


def snapshot_declarations(
    declaration_identities: tuple[tuple[str, str], ...], limit: int
) -> list[tuple[str, str]]:
    if not isinstance(declaration_identities, tuple) or not declaration_identities:
        raise ValueError("semantic snapshot declarations must be a non-empty tuple.")
    normalized_identities: list[tuple[str, str]] = []
    for identity in declaration_identities:
        if not isinstance(identity, tuple) or len(identity) != 2:
            raise ValueError("semantic snapshot declaration identity is invalid.")
        record_type_id = _require_unpadded("record_type_id", identity[0])
        declaration_digest = identity[1]
        if _SHA256_DIGEST_PATTERN.fullmatch(declaration_digest) is None:
            raise ValueError("declaration_digest must be a sha256 digest.")
        normalized_identities.append((record_type_id, declaration_digest))
    if len(set(normalized_identities)) != len(normalized_identities):
        raise ValueError("semantic snapshot declaration identities must be unique.")
    if type(limit) is not int or not 1 <= limit <= 257:
        raise ValueError("semantic snapshot limit must be between one and 257.")
    return normalized_identities


def count_declarations(
    declaration_identities: tuple[tuple[str, str], ...], expected_corpus_revision: int
) -> list[tuple[str, str]]:
    if (
        type(declaration_identities) is not tuple
        or not 1 <= len(declaration_identities) <= MAX_ACTIVATED_DOMAIN_RECORD_TYPES
        or type(expected_corpus_revision) is not int
        or expected_corpus_revision < 0
    ):
        raise ValueError("active declaration count inputs are invalid.")
    normalized: list[tuple[str, str]] = []
    for identity in declaration_identities:
        if type(identity) is not tuple or len(identity) != 2:
            raise ValueError("active declaration count identity is invalid.")
        record_type_id = _require_unpadded("record_type_id", identity[0])
        declaration_digest = identity[1]
        if (
            type(declaration_digest) is not str
            or _SHA256_DIGEST_PATTERN.fullmatch(declaration_digest) is None
        ):
            raise ValueError("declaration_digest must be a sha256 digest.")
        normalized.append((record_type_id, declaration_digest))
    if len(set(normalized)) != len(normalized):
        raise ValueError("active declaration count identities must be unique.")
    return normalized


def select_candidates(candidates, limit: int):
    """Break sequence ties by record type and ID while the native cursor is open."""
    selected = []
    for _, group in groupby(candidates, key=lambda item: item["changed_event_sequence"]):
        selected.extend(
            heapq.nsmallest(
                limit - len(selected),
                group,
                key=lambda item: (item["record_type_id"], item["record_id"]),
            )
        )
        if len(selected) == limit:
            break
    return selected


def read_selected(store, selected):
    """Read verified coordinates in order under the same coherent read."""
    result = []
    for offset in range(0, len(selected), 100):
        wanted = tuple(
            (item["declaring_plugin_id"], item["record_type_id"], item["record_id"])
            for item in selected[offset : offset + 100]
        )
        current = (
            store.get_many(wanted)
            if store._principal_scope is not None
            else tuple(
                store.get(declaring_plugin_id=plugin, record_type_id=kind, record_id=identity)
                for plugin, kind, identity in wanted
            )
        )
        if any(row is None for row in current):
            raise DomainRecordProjectionConflict("Domain record snapshot disappeared.")
        result.extend(current)
    return tuple(result)
