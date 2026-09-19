from __future__ import annotations

import hashlib
from dataclasses import dataclass

from branespace.app.services.extensions.domain_records.dtos import (
    DomainRecordSemanticRow,
    DomainRecordSemanticSnapshot,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes


class DomainRecordSemanticAuthorityError(RuntimeError):
    """Raised when one authority cannot contribute a current bounded snapshot."""


@dataclass(frozen=True, slots=True)
class DomainRecordSemanticAuthorityPartition:
    authority_id: str
    authority_coordinate_digest: str
    corpus_revision: int
    latest_local_event_sequence: int
    rows: tuple[DomainRecordSemanticRow, ...]
    truncated: bool = False


def domain_record_corpus_watermark(
    authority_revisions: tuple[tuple[str, int], ...],
) -> str:
    ordered = tuple(sorted(authority_revisions))
    if len({coordinate for coordinate, _revision in ordered}) != len(ordered):
        raise DomainRecordSemanticAuthorityError("semantic authority ids must be unique.")
    for coordinate, revision in ordered:
        if not _sha256(coordinate) or type(revision) is not int or revision < 1:
            raise DomainRecordSemanticAuthorityError(
                "semantic authority watermark input is invalid."
            )
    encoded = canonical_json_bytes(
        {
            "protocol": "branespace.domain_record_corpus_watermark.v1",
            "authorities": [
                {
                    "authority_coordinate_digest": coordinate,
                    "corpus_revision": revision,
                }
                for coordinate, revision in ordered
            ],
        }
    )
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


EMPTY_DOMAIN_RECORD_CORPUS_WATERMARK = domain_record_corpus_watermark(())


def compose_domain_record_semantic_authorities(
    partitions: tuple[DomainRecordSemanticAuthorityPartition, ...],
    *,
    limit: int,
) -> DomainRecordSemanticSnapshot:
    """Fairly merge exact authority snapshots without comparing their clocks."""

    if type(limit) is not int or not 1 <= limit <= 257:
        raise DomainRecordSemanticAuthorityError("semantic authority limit is invalid.")
    if not all(type(item) is DomainRecordSemanticAuthorityPartition for item in partitions):
        raise DomainRecordSemanticAuthorityError(
            "one semantic domain-record authority is unavailable."
        )
    ordered = tuple(sorted(partitions, key=lambda item: item.authority_id))
    if len({item.authority_id for item in ordered}) != len(ordered):
        raise DomainRecordSemanticAuthorityError("semantic authority ids must be unique.")
    for item in ordered:
        if type(item.authority_id) is not str or not item.authority_id:
            raise DomainRecordSemanticAuthorityError("semantic authority id is invalid.")
        if type(item.corpus_revision) is not int or item.corpus_revision < 1:
            raise DomainRecordSemanticAuthorityError(
                "semantic authority corpus revision must be positive."
            )
        if (
            type(item.latest_local_event_sequence) is not int
            or item.latest_local_event_sequence < 0
            or type(item.truncated) is not bool
        ):
            raise DomainRecordSemanticAuthorityError(
                "semantic authority local evidence is invalid."
            )
        if not _sha256(item.authority_coordinate_digest):
            raise DomainRecordSemanticAuthorityError(
                "semantic authority coordinate digest is invalid."
            )
        if not isinstance(item.rows, tuple) or not all(
            type(row) is DomainRecordSemanticRow
            and type(row.changed_event_sequence) is int
            and row.changed_event_sequence >= 1
            and row.authority_coordinate_digest in {None, item.authority_coordinate_digest}
            for row in item.rows
        ):
            raise DomainRecordSemanticAuthorityError("semantic authority rows are invalid.")

    stable_brane_ids = tuple(row.record_id for item in ordered for row in item.rows)
    version_brane_ids = tuple(row.current_version_brane_id for item in ordered for row in item.rows)
    if len(set(stable_brane_ids)) != len(stable_brane_ids):
        raise DomainRecordSemanticAuthorityError(
            "semantic authority rows contain duplicate stable brane ids."
        )
    if len(set(version_brane_ids)) != len(version_brane_ids):
        raise DomainRecordSemanticAuthorityError(
            "semantic authority rows contain duplicate version brane ids."
        )
    if not set(stable_brane_ids).isdisjoint(version_brane_ids):
        raise DomainRecordSemanticAuthorityError(
            "semantic authority stable and version brane ids overlap."
        )

    lanes = tuple(
        tuple(
            sorted(
                item.rows,
                key=lambda row: (
                    -row.changed_event_sequence,
                    row.record_type_id,
                    row.record_id,
                ),
            )
        )
        for item in ordered
    )
    admitted: list[DomainRecordSemanticRow] = []
    offset = 0
    while len(admitted) < limit:
        admitted_this_round = False
        for partition, lane in zip(ordered, lanes, strict=True):
            if offset >= len(lane):
                continue
            row = lane[offset]
            admitted.append(
                DomainRecordSemanticRow(
                    declaring_plugin_id=row.declaring_plugin_id,
                    record_type_id=row.record_type_id,
                    declaration_digest=row.declaration_digest,
                    record_id=row.record_id,
                    revision=row.revision,
                    current_version_brane_id=row.current_version_brane_id,
                    content_object_id=row.content_object_id,
                    label=row.label,
                    summary=row.summary,
                    semantic_text=row.semantic_text,
                    created_event_sequence=row.created_event_sequence,
                    changed_event_sequence=row.changed_event_sequence,
                    changed_at=row.changed_at,
                    authority_coordinate_digest=partition.authority_coordinate_digest,
                )
            )
            admitted_this_round = True
            if len(admitted) == limit:
                break
        if not admitted_this_round:
            break
        offset += 1

    watermark = domain_record_corpus_watermark(
        tuple((item.authority_coordinate_digest, item.corpus_revision) for item in ordered)
    )
    return DomainRecordSemanticSnapshot(
        corpus_revision=None,
        latest_event_sequence=max(
            (item.latest_local_event_sequence for item in ordered),
            default=0,
        ),
        rows=tuple(admitted),
        corpus_watermark=watermark,
        truncated=(
            any(item.truncated for item in ordered)
            or sum(len(lane) for lane in lanes) > len(admitted)
        ),
    )


def _sha256(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 71
        and value.startswith("sha256:")
        and all(character in "0123456789abcdef" for character in value[7:])
    )


__all__ = (
    "EMPTY_DOMAIN_RECORD_CORPUS_WATERMARK",
    "DomainRecordSemanticAuthorityError",
    "DomainRecordSemanticAuthorityPartition",
    "compose_domain_record_semantic_authorities",
    "domain_record_corpus_watermark",
)
