"""Closed key and value types for retained storage observations."""

from dataclasses import dataclass

from branespace.data_layer.common.transactions.schema_current import SchemaManifest
from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsSnapshot,
    validate_plugin_settings_plugin_id,
)
from branespace.kernel.domain.governance.identity import LocalIdentity
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
)
from branespace.kernel.domain.substrate.events import Event, EventValidationError, require_non_empty
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageRevision
from branespace.kernel.ports.models.currentness import (
    ContextCurrentnessFacts,
    ContextCurrentnessRequest,
)
from branespace.kernel.ports.relevance.planning_current import (
    ProjectionPlanningCurrentRequest,
    ProjectionPlanningFixedFacts,
)
from branespace.kernel.ports.tools.currentness import (
    FunctionToolCurrentnessFacts,
    FunctionToolCurrentnessRequest,
    FunctionToolMoveCurrentnessRequest,
)

_MAX_REVISION = 2**63 - 1


GRANT_KEYS = (
    "caller_plugin_id",
    "capability_name",
    "risk_class",
    "authority_scope_schema_id",
    "authority_scope_digest",
)


@dataclass(frozen=True, slots=True)
class EventFactKey:
    """Both public event selectors address the same immutable canonical record."""

    selector: str | int

    def __post_init__(self):
        if type(self.selector) is int:
            if not 0 < self.selector <= _MAX_REVISION:
                raise EventValidationError("event sequence is invalid.")
        elif type(self.selector) is str:
            require_non_empty("event_id", self.selector)
        else:
            raise EventValidationError("event selector is invalid.")


@dataclass(frozen=True, slots=True)
class FunctionToolFactKey:
    """Full semantic selectors; the fresh acquisition UUID is not a dependency."""

    request: FunctionToolCurrentnessRequest | FunctionToolMoveCurrentnessRequest

    def __post_init__(self):
        if type(self.request) not in (
            FunctionToolCurrentnessRequest,
            FunctionToolMoveCurrentnessRequest,
        ):
            raise ValueError("Selected Run fact key requires exact typed selectors.")
        self.request.__post_init__()

    def __hash__(self):
        # Equality still compares every field, including the detached expected
        # payloads. This stable coarse hash does not omit selector validation.
        return hash((self.request.history, self.request.run_id))


@dataclass(frozen=True, slots=True)
class FunctionToolFactValue:
    clock: object
    facts: FunctionToolCurrentnessFacts

    @property
    def head(self):
        if type(self.clock) is int:
            return (self.clock,)
        if (
            type(self.clock) is tuple
            and len(self.clock) in (2, 3)
            and type(self.clock[0]) is str
            and self.clock[0]
        ):
            return self.clock[1:]
        raise ValueError("Selected Run facts require an exact native committed clock.")


@dataclass(frozen=True, slots=True)
class PluginSettingsFactKey:
    plugin_id: str

    def __post_init__(self):
        validate_plugin_settings_plugin_id(self.plugin_id)


def _complete_clock_head(clock):
    if type(clock) is int:
        return (clock,)
    if type(clock) is tuple and len(clock) in (2, 3) and type(clock[0]) is str and clock[0]:
        return clock[1:]
    raise ValueError("Retained operation facts require an exact native committed clock.")


@dataclass(frozen=True, slots=True)
class ContextFactKey:
    request: ContextCurrentnessRequest

    def __post_init__(self):
        if type(self.request) is not ContextCurrentnessRequest:
            raise ValueError("Context fact key requires exact typed selectors.")
        self.request.__post_init__()

    def __hash__(self):
        return hash((self.request.history, self.request.conversation_id))


@dataclass(frozen=True, slots=True)
class ContextFactValue:
    clock: object
    facts: ContextCurrentnessFacts

    @property
    def head(self):
        return _complete_clock_head(self.clock)


@dataclass(frozen=True, slots=True)
class ProjectionPlanningFactKey:
    request: ProjectionPlanningCurrentRequest

    def __post_init__(self):
        if type(self.request) is not ProjectionPlanningCurrentRequest:
            raise ValueError("Projection planning fact key requires exact typed selectors.")
        self.request.__post_init__()

    def __hash__(self):
        return hash((self.request.history, self.request.record.job_id))


@dataclass(frozen=True, slots=True)
class ProjectionPlanningFactValue:
    clock: object
    facts: ProjectionPlanningFixedFacts

    @property
    def head(self):
        return _complete_clock_head(self.clock)


@dataclass(frozen=True, slots=True)
class FactNamespace:
    history: CoreHistoryAdmission
    revision: CoreStorageRevision
    schema: SchemaManifest

    def __post_init__(self):
        if (
            type(self.history) is not CoreHistoryAdmission
            or type(self.revision) is not CoreStorageRevision
            or type(self.schema) is not SchemaManifest
            or self.history.identity != self.revision.identity
        ):
            raise ValueError("Retained facts require exact selected storage coordinates.")


@dataclass(frozen=True, slots=True)
class RetainedFact:
    head: tuple[int, ...]
    value: object


def _validate(key, head, value):
    if type(key) is EventFactKey:
        valid = (
            type(value) is Event
            and head == (value.sequence,)
            and key.selector == (value.id if type(key.selector) is str else value.sequence)
        )
    elif key == "identity":
        valid = (value is None or type(value) is LocalIdentity) and len(head) == 1
    elif type(key) is PluginSettingsFactKey:
        valid = len(head) == 1 and (
            value is None
            or (type(value) is PluginSettingsSnapshot and value.plugin_id == key.plugin_id)
        )
    elif type(key) is FunctionToolFactKey:
        valid = (
            type(value) is FunctionToolFactValue
            and head == value.head
            and type(value.facts) is FunctionToolCurrentnessFacts
            and value.facts.request == key.request
            and value.facts.history == key.request.history
            and (
                value.facts.context is None
                if key.request.context is None
                else type(value.facts.context) is ContextCurrentnessFacts
                and value.facts.context.request == key.request.context
                and value.facts.context.authority.request == key.request.context.authority
            )
        )
    elif type(key) is ContextFactKey:
        valid = (
            type(value) is ContextFactValue
            and head == value.head
            and type(value.facts) is ContextCurrentnessFacts
            and value.facts.request == key.request
            and value.facts.history == key.request.history
            and value.facts.authority.request == key.request.authority
        )
    elif type(key) is ProjectionPlanningFactKey:
        valid = (
            type(value) is ProjectionPlanningFactValue
            and head == value.head
            and type(value.facts) is ProjectionPlanningFixedFacts
            and value.facts.request == key.request
            and value.facts.authority.request == key.request.authority
        )
    else:
        valid = (
            type(key) is ScopedPermissionGrant
            and len(head) == 2
            and type(value) is tuple
            and len(value) == 2
            and type(value[0]) is ScopedPermissionGrantRecord
            and type(value[1]) is int
            and 1 <= value[1] <= _MAX_REVISION
            and all(getattr(value[0], name) == getattr(key, name) for name in GRANT_KEYS)
        )
    if not valid or any(type(item) is not int or not 0 <= item <= _MAX_REVISION for item in head):
        raise ValueError("Retained facts have an invalid typed dependency or value.")
