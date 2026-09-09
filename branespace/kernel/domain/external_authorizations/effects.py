"""One reserved effect, one dispatch marker, one terminal observation."""

from __future__ import annotations

from dataclasses import dataclass

from .operations import ExternalAuthorizationConflict


@dataclass(frozen=True, slots=True)
class ExternalEffectState:
    stage: str = "reserved"
    revision: int = 1

    def __post_init__(self):
        if (
            type(self.stage) is not str
            or type(self.revision) is not int
            or (self.stage, self.revision)
            not in (
                ("reserved", 1),
                ("dispatched", 2),
                ("traced", 2),
                ("traced", 3),
            )
        ):
            raise ExternalAuthorizationConflict

    @property
    def dispatched(self):
        return self.stage == "dispatched" or self.revision == 3

    def dispatch(self, *, expected):
        self._require_current(expected)
        if self.stage != "reserved":
            raise ExternalAuthorizationConflict
        return ExternalEffectState("dispatched", 2)

    def finish(self, *, expected):
        self._require_current(expected)
        return ExternalEffectState("traced", self.revision + 1)

    def _require_current(self, expected):
        if type(expected) is not ExternalEffectState or self != expected or self.stage == "traced":
            raise ExternalAuthorizationConflict


_CUSTODY_TRANSITIONS = {
    "reserved": {"written", "quarantined", "deletion_pending"},
    "written": {"current", "quarantined", "deletion_pending"},
    "current": {"superseded_unretired", "deletion_pending"},
    "superseded_unretired": {"quarantined", "deletion_pending"},
    "quarantined": {"deletion_pending"},
    "deletion_pending": {"proven_deleted"},
    "proven_deleted": set(),
}


@dataclass(frozen=True, slots=True)
class ExternalCustodyState:
    """Shared pending/candidate inventory graph. Evidence and writer admission are external."""

    status: str = "reserved"
    revision: int = 1

    def __post_init__(self):
        if (
            type(self.status) is not str
            or self.status not in _CUSTODY_TRANSITIONS
            or type(self.revision) is not int
            or not 1 <= self.revision < 2**63
            or (self.status == "reserved") != (self.revision == 1)
        ):
            raise ExternalAuthorizationConflict

    def observe(self, *, expected, successor):
        if (
            type(expected) is not ExternalCustodyState
            or self != expected
            or successor not in _CUSTODY_TRANSITIONS[self.status]
        ):
            raise ExternalAuthorizationConflict
        return ExternalCustodyState(successor, self.revision + 1)
