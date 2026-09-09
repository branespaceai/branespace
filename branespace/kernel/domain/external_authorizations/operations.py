"""Exclusive external-authorization writers and closed operation stages.

These reducers validate transitions, not the evidence authorizing them. A
deadline never steals a writer. Unknown settlement retains its exact owner.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID


class ExternalAuthorizationConflict(ValueError):
    def __init__(self):
        super().__init__("external_authorization_conflict")


def _identity(value):
    try:
        if type(value) is str and len(value) == 36 and str(UUID(value)) == value:
            return
    except ValueError:
        pass
    raise ExternalAuthorizationConflict


@dataclass(frozen=True, slots=True)
class ExternalAuthorizationLease:
    generation: int = 0
    operation_id: str | None = None
    unresolved: bool = False

    def __post_init__(self):
        if (
            type(self.generation) is not int
            or not 0 <= self.generation < 2**63
            or type(self.unresolved) is not bool
            or (self.operation_id is None and self.unresolved)
            or (self.generation == 0 and self.operation_id is not None)
        ):
            raise ExternalAuthorizationConflict
        if self.operation_id is not None:
            _identity(self.operation_id)

    def reserve(self, *, expected, operation_id):
        if (
            type(expected) is not ExternalAuthorizationLease
            or expected != self
            or self.operation_id is not None
            or self.generation == 2**63 - 1
        ):
            raise ExternalAuthorizationConflict
        _identity(operation_id)
        return ExternalAuthorizationLease(self.generation + 1, operation_id)

    def settle(self, *, expected, operation_id, outcome_unknown):
        if (
            type(expected) is not ExternalAuthorizationLease
            or expected != self
            or type(outcome_unknown) is not bool
            or self.operation_id is None
            or operation_id != self.operation_id
            or self.unresolved
        ):
            raise ExternalAuthorizationConflict
        return ExternalAuthorizationLease(
            self.generation, operation_id if outcome_unknown else None, outcome_unknown
        )

    def replace_unresolved(self, *, expected, operation_id, predecessor_id, predecessor_state):
        """Explicit replacement of a terminal uncertain owner; never timeout-based stealing."""
        if (
            expected != self
            or not self.unresolved
            or self.operation_id != predecessor_id
            or type(predecessor_state) is not ExternalAuthorizationOperationState
            or predecessor_state.stage != "settled"
            or predecessor_state.outcome not in ("no_effect", "outcome_unknown")
            or self.generation == 2**63 - 1
        ):
            raise ExternalAuthorizationConflict
        _identity(operation_id)
        return ExternalAuthorizationLease(self.generation + 1, operation_id)


_CEREMONY = (
    "reserved",
    "discovery_approval",
    "discovering",
    "ceremony_approval",
    "pending_callback",
    "exchanging",
)
_PATHS = {
    "authorize": _CEREMONY,
    "reauthorize": _CEREMONY,
    "refresh": ("reserved", "refreshing"),
    "reconcile": ("reserved", "reconciling"),
    "disconnect": ("reserved", "disconnecting"),
}


@dataclass(frozen=True, slots=True)
class ExternalAuthorizationOperationState:
    kind: str
    stage: str = "reserved"
    revision: int = 1
    outcome: str | None = None

    def __post_init__(self):
        if (
            type(self.kind) is not str
            or self.kind not in _PATHS
            or type(self.stage) is not str
            or self.stage not in (*_PATHS[self.kind], "settled")
            or type(self.revision) is not int
            or not 1 <= self.revision < 2**63
            or (self.stage == "settled") != (self.outcome is not None)
            or (
                self.outcome is not None
                and (
                    type(self.outcome) is not str
                    or self.outcome
                    not in ("no_effect", "succeeded", "action_required", "outcome_unknown")
                )
            )
        ):
            raise ExternalAuthorizationConflict

    def advance(self, *, expected, successor):
        self._require_expected(expected)
        path = _PATHS[self.kind]
        index = path.index(self.stage)
        if index + 1 == len(path) or successor != path[index + 1]:
            raise ExternalAuthorizationConflict
        return ExternalAuthorizationOperationState(self.kind, successor, self.revision + 1)

    def settle(self, *, expected, outcome):
        self._require_expected(expected)
        if outcome == "succeeded" and self.stage != _PATHS[self.kind][-1]:
            raise ExternalAuthorizationConflict
        return ExternalAuthorizationOperationState(self.kind, "settled", self.revision + 1, outcome)

    def _require_expected(self, expected):
        if (
            type(expected) is not ExternalAuthorizationOperationState
            or self != expected
            or self.stage == "settled"
            or self.revision == 2**63 - 1
        ):
            raise ExternalAuthorizationConflict


@dataclass(frozen=True, slots=True)
class ExternalAuthorizationState:
    state: str = "absent"
    revision: int = 0

    def __post_init__(self):
        if (
            type(self.state) is not str
            or self.state
            not in (
                "absent",
                "authorizing",
                "ready",
                "refreshing",
                "action_required",
                "disconnected",
                "revoked",
                "outcome_unknown",
            )
            or type(self.revision) is not int
            or not 0 <= self.revision < 2**63
            or (self.revision == 0 and self.state != "absent")
        ):
            raise ExternalAuthorizationConflict

    def begin(self, *, expected):
        self._require_current(expected)
        if self.state in ("authorizing", "refreshing"):
            raise ExternalAuthorizationConflict
        return ExternalAuthorizationState("authorizing", self.revision + 1)

    def restore_no_effect(self, *, expected, predecessor):
        """The journal must independently match the retained reservation predecessor."""
        self._require_current(expected)
        if self.state not in ("authorizing", "refreshing") or predecessor in (
            "authorizing",
            "refreshing",
        ):
            raise ExternalAuthorizationConflict
        return ExternalAuthorizationState(predecessor, self.revision + 1)

    def settle(self, *, expected, outcome):
        """The journal supplies exact publication or preserved-outcome evidence."""
        self._require_current(expected)
        if self.state not in ("authorizing", "refreshing") or outcome not in (
            "succeeded",
            "action_required",
            "outcome_unknown",
        ):
            raise ExternalAuthorizationConflict
        return ExternalAuthorizationState(
            "ready" if outcome == "succeeded" else outcome, self.revision + 1
        )

    def begin_refresh(self, *, expected):
        self._require_current(expected)
        if self.state != "ready":
            raise ExternalAuthorizationConflict
        return ExternalAuthorizationState("refreshing", self.revision + 1)

    def disconnect(self, *, expected):
        """The journal must prove complete custody removal under the exclusive writer."""
        self._require_current(expected)
        if self.state in ("authorizing", "refreshing"):
            raise ExternalAuthorizationConflict
        return ExternalAuthorizationState("disconnected", self.revision + 1)

    def _require_current(self, expected):
        if (
            type(expected) is not ExternalAuthorizationState
            or expected != self
            or self.revision == 2**63 - 1
        ):
            raise ExternalAuthorizationConflict
