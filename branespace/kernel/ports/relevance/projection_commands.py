"""Two fixed projection writers; inputs describe exact facts, never a permit."""

from dataclasses import dataclass, fields
from types import MappingProxyType

from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.relevance._host_projection_common import _digest, _timestamp
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionCheckpoint,
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionFacetDeclaration,
    RelevanceHostProjectionFacetSet,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionOperation,
    RelevanceHostProjectionOperationKind,
    RelevanceHostProjectionPromotionMetadata,
    RelevanceHostProjectionReadinessState,
)
from branespace.kernel.domain.relevance.host_projection_maintenance_authority import (
    RelevanceHostProjectionMaintenanceAuthorityScope,
)
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStoreIdentity
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)

_RECORDS = (
    CoreHistoryAdmission,
    CoreStoreIdentity,
    PrincipalScope,
    RelevanceHostProjectionCoordinationRecord,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionCheckpoint,
    RelevanceHostProjectionOperation,
    RelevanceHostProjectionPromotionMetadata,
    RelevanceHostProjectionMaintenanceAuthorityScope,
    RelevanceHostProjectionFacetSet,
    RelevanceHostProjectionFacetDeclaration,
)
_STATES = (
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionOperationKind,
    RelevanceHostProjectionReadinessState,
)


class ProjectionCommandPermissionDenied(ValueError):
    """A fixed writer could not validate its exact current maintenance grant."""


def _inert(value):
    """Only these closed records and owned primitive containers enter a writer."""
    kind = type(value)
    if value is None or kind in (str, int, bool, float) or kind in _STATES:
        return
    if kind is MappingProxyType:
        for key, item in value.items():
            if type(key) is not str:
                raise ValueError("Projection command contains a caller-owned key.")
            _inert(item)
    elif kind in (tuple, FrozenJsonArray):
        for item in value:
            _inert(item)
    elif kind in _RECORDS:
        for field in fields(value):
            _inert(getattr(value, field.name))
    else:
        raise ValueError("Projection command contains a caller-owned value.")


def _require_common(command):
    if (
        type(command.expected_history) is not CoreHistoryAdmission
        or type(command.principal) is not PrincipalScope
        or type(command.record) is not RelevanceHostProjectionCoordinationRecord
        or command.authority_scope is not None
        and type(command.authority_scope) is not RelevanceHostProjectionMaintenanceAuthorityScope
        or type(command.now) is not str
    ):
        raise ValueError("Projection command has foreign selectors.")
    for field in fields(command):
        _inert(getattr(command, field.name))
    command.expected_history.__post_init__()
    command.principal.__post_init__()
    command.record.__post_init__()
    _timestamp("now", command.now)
    if command.authority_scope is not None:
        command.authority_scope.__post_init__()
        if (
            command.authority_scope.digest
            != command.record.authorization.payload["maintenance_authority_scope_digest"]
        ):
            raise ValueError("Projection command authority differs from its sealed Job.")


@dataclass(frozen=True, slots=True)
class ProjectionJobAcquisition:
    expected_history: CoreHistoryAdmission
    principal: PrincipalScope
    record: RelevanceHostProjectionCoordinationRecord
    authority_scope: RelevanceHostProjectionMaintenanceAuthorityScope | None
    now: str

    def __post_init__(self):
        self.require_inert_data()
        if self.authority_scope is None and self.record.inflight_operation is None:
            raise ValueError("Ordinary Job acquisition requires exact maintenance authority.")

    def require_inert_data(self):
        _require_common(self)


@dataclass(frozen=True, slots=True)
class ProjectionReceiptSettlement:
    expected_history: CoreHistoryAdmission
    principal: PrincipalScope
    record: RelevanceHostProjectionCoordinationRecord
    authority_scope: RelevanceHostProjectionMaintenanceAuthorityScope | None
    operation: RelevanceHostProjectionOperation
    indexed_through_revision: int
    coverage: RelevanceHostProjectionCoverageState
    provider_receipt_digest: str
    recovered: bool
    now: str

    def __post_init__(self):
        self.require_inert_data()
        if (
            type(self.operation) is not RelevanceHostProjectionOperation
            or type(self.indexed_through_revision) is not int
            or not 0 <= self.indexed_through_revision <= 2**53 - 1
            or type(self.coverage) is not RelevanceHostProjectionCoverageState
            or type(self.provider_receipt_digest) is not str
            or type(self.recovered) is not bool
            or self.operation != self.record.inflight_operation
            or (self.authority_scope is None) != self.recovered
        ):
            raise ValueError("Projection receipt differs from its sealed operation.")
        self.operation.__post_init__()
        _digest("provider_receipt_digest", self.provider_receipt_digest)

    def require_inert_data(self):
        _require_common(self)
