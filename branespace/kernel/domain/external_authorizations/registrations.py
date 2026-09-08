"""One current immutable registration per stable slot; no provider or protocol policy.

The exact-predecessor rule is shared by connection authorization consumers.
Protocol validators own record contents; stores retain canonical history and
enforce global record-identity uniqueness before applying this transition.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from uuid import UUID


class ExternalRegistrationConflict(ValueError):
    def __init__(self):
        super().__init__("external_registration_conflict")


def _digest(value):
    if type(value) is not str or re.fullmatch(r"sha256:[0-9a-f]{64}", value) is None:
        raise ExternalRegistrationConflict


@dataclass(frozen=True, slots=True)
class ExternalRegistrationIdentity:
    registration_id: str
    record_digest: str

    def __post_init__(self):
        try:
            if (
                type(self.registration_id) is not str
                or len(self.registration_id) != 36
                or str(UUID(self.registration_id)) != self.registration_id
            ):
                raise ExternalRegistrationConflict
            _digest(self.record_digest)
        except ValueError:
            raise ExternalRegistrationConflict from None


@dataclass(frozen=True, slots=True)
class ExternalRegistrationSlot:
    slot_digest: str
    revision: int = 0
    current: ExternalRegistrationIdentity | None = None

    def __post_init__(self):
        _digest(self.slot_digest)
        if (
            type(self.revision) is not int
            or not 0 <= self.revision < 2**63
            or (self.current is not None and type(self.current) is not ExternalRegistrationIdentity)
            or (self.revision == 0 and self.current is not None)
        ):
            raise ExternalRegistrationConflict

    def publish(self, *, expected, replacement, supersedes):
        """One transition supersedes the exact current record without an intermediate state."""
        self._require_expected(expected)
        if (
            type(replacement) is not ExternalRegistrationIdentity
            or supersedes != self.current
            or (supersedes is not None and type(supersedes) is not ExternalRegistrationIdentity)
            or (
                self.current is not None
                and replacement.registration_id == self.current.registration_id
            )
        ):
            raise ExternalRegistrationConflict
        return ExternalRegistrationSlot(self.slot_digest, self.revision + 1, replacement)

    def retire(self, *, expected, retiring):
        self._require_expected(expected)
        if (
            self.current is None
            or type(retiring) is not ExternalRegistrationIdentity
            or retiring != self.current
        ):
            raise ExternalRegistrationConflict
        return ExternalRegistrationSlot(self.slot_digest, self.revision + 1, None)

    def _require_expected(self, expected):
        if (
            type(expected) is not ExternalRegistrationSlot
            or expected != self
            or self.revision == 2**63 - 1
        ):
            raise ExternalRegistrationConflict
