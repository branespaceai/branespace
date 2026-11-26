"""Three fixed query audit mutations; these records confer no query authority."""

from dataclasses import dataclass, fields

from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationKind,
    RelevanceQueryOperationRecord,
    RelevanceQueryOperationState,
    _digest,
    _timestamp,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStoreIdentity


class QueryCommandIdentityUnavailable(ValueError):
    """Retained audit coordinates do not identify the current canonical operation."""


def _inert(value):
    kind = type(value)
    if value is None or kind in (
        str,
        int,
        bool,
        RelevanceQueryOperationKind,
        RelevanceQueryOperationState,
    ):
        return
    if kind in (
        CoreHistoryAdmission,
        CoreStoreIdentity,
        PrincipalScope,
        RelevanceQueryOperationRecord,
    ):
        for field in fields(value):
            _inert(getattr(value, field.name))
        return
    raise ValueError("Query command contains a caller-owned value.")


def _require(command):
    if (
        type(command.expected_history) is not CoreHistoryAdmission
        or type(command.principal) is not PrincipalScope
        or type(command.record) is not RelevanceQueryOperationRecord
    ):
        raise ValueError("Query command has foreign selectors.")
    for field in fields(command):
        _inert(getattr(command, field.name))
    command.expected_history.identity.__post_init__()
    command.expected_history.__post_init__()
    command.principal.__post_init__()
    command.record.__post_init__()
    _timestamp("now", command.now)


@dataclass(frozen=True, slots=True)
class QueryOperationCreation:
    expected_history: CoreHistoryAdmission
    principal: PrincipalScope
    record: RelevanceQueryOperationRecord
    now: str

    def __post_init__(self):
        _require(self)
        if (
            self.record.state is not RelevanceQueryOperationState.PREPARED
            or self.record.authority_scope_digest is not None
            or self.record.created_at != self.now
            or self.record.updated_at != self.now
        ):
            raise ValueError("Query creation requires its exact initial record.")


@dataclass(frozen=True, slots=True)
class QueryAuthorityBinding:
    expected_history: CoreHistoryAdmission
    principal: PrincipalScope
    record: RelevanceQueryOperationRecord
    authority_scope_digest: str
    now: str

    def __post_init__(self):
        _require(self)
        _digest("authority_scope_digest", self.authority_scope_digest)


@dataclass(frozen=True, slots=True)
class QueryNonceConsumption:
    expected_history: CoreHistoryAdmission
    principal: PrincipalScope
    record: RelevanceQueryOperationRecord
    authority_scope_digest: str
    now: str

    def __post_init__(self):
        _require(self)
        _digest("authority_scope_digest", self.authority_scope_digest)
