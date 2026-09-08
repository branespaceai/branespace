"""Revisioned external-effect reviews; state validation never supplies consent.

Both review phases use this graph. Trusted presenters and effect coordinators
remain separate admission participants at the persistence boundary.
"""

from __future__ import annotations

from dataclasses import dataclass


class ExternalApprovalConflict(ValueError):
    def __init__(self):
        super().__init__("external_approval_conflict")


_REVISIONS = {
    "prepared": (1,),
    "approved": (2,),
    "denied": (2,),
    "consumed": (3,),
    "expired": (2, 3),
    "invalidated": (2, 3),
}
_SUCCESSORS = {
    "prepared": ("approved", "denied", "expired", "invalidated"),
    "approved": ("consumed", "expired", "invalidated"),
}


@dataclass(frozen=True, slots=True)
class ExternalApprovalState:
    state: str = "prepared"
    revision: int = 1

    def __post_init__(self):
        if (
            type(self.state) is not str
            or type(self.revision) is not int
            or self.revision not in _REVISIONS.get(self.state, ())
        ):
            raise ExternalApprovalConflict

    def transition(self, *, expected, successor):
        if (
            type(expected) is not ExternalApprovalState
            or expected != self
            or type(successor) is not str
            or successor not in _SUCCESSORS.get(self.state, ())
        ):
            raise ExternalApprovalConflict
        return ExternalApprovalState(successor, self.revision + 1)
