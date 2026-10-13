"""Engine-independent current-row values for canonical Core-local domain records."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_SHA256_OBJECT_ID_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class DomainRecordProjectionConflict(RuntimeError):
    """Raised when a disposable record projection is no longer current."""


class DomainRecordCorpusAdvanced(DomainRecordProjectionConflict):
    """A committed source revision overtook a read-only cardinality snapshot."""


class DomainRecordLifecycleState(StrEnum):
    ACTIVE = "active"
    TOMBSTONED = "tombstoned"


@dataclass(frozen=True, slots=True)
class DomainRecordCurrentRow:
    declaring_plugin_id: str
    record_type_id: str
    record_id: str
    declaration_digest: str
    stable_brane_type: str
    version_brane_type: str
    revision: int
    current_version_brane_id: str
    content_object_id: str
    lifecycle_state: DomainRecordLifecycleState
    label: str
    summary: str
    semantic_text: str
    created_event_id: str
    created_event_sequence: int
    created_event_at: str
    changed_event_id: str
    changed_event_sequence: int
    changed_event_at: str

    def __post_init__(self) -> None:
        for field_name in (
            "declaring_plugin_id",
            "record_type_id",
            "record_id",
            "stable_brane_type",
            "version_brane_type",
            "current_version_brane_id",
            "created_event_id",
            "created_event_at",
            "changed_event_id",
            "changed_event_at",
        ):
            _require_unpadded(field_name, getattr(self, field_name))
        if _SHA256_DIGEST_PATTERN.fullmatch(self.declaration_digest) is None:
            raise ValueError("declaration_digest must be a sha256 digest.")
        if _SHA256_OBJECT_ID_PATTERN.fullmatch(self.content_object_id) is None:
            raise ValueError("content_object_id must be a SHA-256 object id.")
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError("revision must be a positive integer.")
        if type(self.created_event_sequence) is not int or self.created_event_sequence < 1:
            raise ValueError("created_event_sequence must be a positive integer.")
        if (
            type(self.changed_event_sequence) is not int
            or self.changed_event_sequence < self.created_event_sequence
        ):
            raise ValueError("changed_event_sequence must not precede record creation.")
        if not isinstance(self.lifecycle_state, DomainRecordLifecycleState):
            object.__setattr__(
                self,
                "lifecycle_state",
                DomainRecordLifecycleState(self.lifecycle_state),
            )
        _require_bounded_text("label", self.label, maximum_utf8_bytes=4_096, allow_empty=False)
        _require_bounded_text("summary", self.summary, maximum_utf8_bytes=4_096)
        _require_bounded_text("semantic_text", self.semantic_text, maximum_utf8_bytes=2_048)


def _next_revision(expected_revision: int) -> int:
    if type(expected_revision) is not int or not 1 <= expected_revision < (1 << 63) - 1:
        raise ValueError("expected_revision is outside the supported range.")
    return expected_revision + 1


def _require_unpadded(field_name: str, value: object) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError(f"{field_name} must be an unpadded string.")
    return value


def _require_bounded_text(
    field_name: str,
    value: object,
    *,
    maximum_utf8_bytes: int,
    allow_empty: bool = True,
) -> str:
    if type(value) is not str or (not allow_empty and not value):
        raise ValueError(f"{field_name} must be a string.")
    try:
        encoded = value.encode("utf-8", errors="strict")
    except UnicodeEncodeError:
        raise ValueError(f"{field_name} must contain Unicode scalar values.") from None
    if len(encoded) > maximum_utf8_bytes:
        raise ValueError(f"{field_name} exceeds its UTF-8 limit.")
    return value


def _identity_values(
    declaring_plugin_id: str,
    record_type_id: str,
    record_id: str,
) -> tuple[str, str, str]:
    return (
        _require_unpadded("declaring_plugin_id", declaring_plugin_id),
        _require_unpadded("record_type_id", record_type_id),
        _require_unpadded("record_id", record_id),
    )
