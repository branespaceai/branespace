from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class MemoryProviderDatabaseSessionMode(StrEnum):
    """Closed application mode for one selected-corpus transaction."""

    READ = "read"
    WRITE = "write"
    MAINTENANCE = "maintenance"


class MemoryProviderDatabaseSessionOutcome(StrEnum):
    """Closed application truth for one selected-corpus transaction."""

    KNOWN_READ = "known_read"
    KNOWN_COMMITTED = "known_committed"
    KNOWN_ROLLED_BACK = "known_rolled_back"
    OUTCOME_UNKNOWN = "outcome_unknown"


@dataclass(frozen=True, slots=True, repr=False)
class MemoryProviderDatabaseSessionSnapshot:
    ordinal: int
    mode: MemoryProviderDatabaseSessionMode
    outcome: MemoryProviderDatabaseSessionOutcome
    cleanup_confirmed: bool = True

    def __post_init__(self) -> None:
        if (
            type(self.ordinal) is not int
            or self.ordinal < 1
            or type(self.mode) is not MemoryProviderDatabaseSessionMode
            or type(self.outcome) is not MemoryProviderDatabaseSessionOutcome
            or type(self.cleanup_confirmed) is not bool
            or (
                self.mode is MemoryProviderDatabaseSessionMode.READ
                and self.outcome is MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED
            )
            or (
                self.mode is not MemoryProviderDatabaseSessionMode.READ
                and self.outcome is MemoryProviderDatabaseSessionOutcome.KNOWN_READ
            )
        ):
            raise ValueError("Memory provider database session snapshot unavailable.")

    def __repr__(self) -> str:
        return "<memory provider database session snapshot>"


@dataclass(frozen=True, slots=True, repr=False)
class MemoryProviderDatabaseOperationSnapshot:
    sessions: tuple[MemoryProviderDatabaseSessionSnapshot, ...]
    revoked: bool
    outcome_unknown: bool

    def __post_init__(self) -> None:
        sessions_valid = type(self.sessions) is tuple and all(
            type(session) is MemoryProviderDatabaseSessionSnapshot for session in self.sessions
        )
        expected_outcome_unknown = sessions_valid and any(
            session.outcome is MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN
            for session in self.sessions
        )
        if (
            not sessions_valid
            or tuple(session.ordinal for session in self.sessions)
            != tuple(range(1, len(self.sessions) + 1))
            or (
                self.sessions
                and any(session.mode is not self.sessions[0].mode for session in self.sessions)
            )
            or type(self.revoked) is not bool
            or not self.revoked
            or type(self.outcome_unknown) is not bool
            or self.outcome_unknown is not expected_outcome_unknown
        ):
            raise ValueError("Memory provider database operation snapshot unavailable.")

    def __repr__(self) -> str:
        return "<memory provider database operation snapshot>"
