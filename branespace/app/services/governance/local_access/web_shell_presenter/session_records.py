"""Ephemeral presenter secrets and content-free retirement notifications."""

from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime

from .dtos import WebShellPresenterSessionBinding


def notify_retirement(listeners):
    for callback in tuple(listeners):
        with suppress(Exception):
            callback()
    listeners.clear()


@dataclass(slots=True, repr=False)
class _PresenterSessionRecord:
    binding: WebShellPresenterSessionBinding
    key: bytearray
    expires_at: datetime
    used_tool_nonces: set[str] = field(default_factory=set)
    retirement_listeners: set = field(default_factory=set)

    def wipe(self) -> None:
        for index in range(len(self.key)):
            self.key[index] = 0
        self.key.clear()
        self.used_tool_nonces.clear()
        notify_retirement(self.retirement_listeners)

    def __repr__(self) -> str:
        return "<_PresenterSessionRecord key=redacted>"


@dataclass(slots=True, repr=False)
class _PresenterHandoff:
    code: bytearray
    expires_at: float
    consumed: bool = False

    def wipe(self) -> None:
        for index in range(len(self.code)):
            self.code[index] = 0
        self.code.clear()
