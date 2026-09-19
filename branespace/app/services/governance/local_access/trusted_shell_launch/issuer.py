"""Serialize one explicit user-authorized launch across both v1 handoffs."""

from __future__ import annotations

import hmac
import math
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import NoReturn
from uuid import RFC_4122, UUID, uuid4

from branespace.app.services.governance.local_access.shell_authority_handoff import (
    InMemoryShellAuthorityHandoffCommand,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
)

TRUSTED_SHELL_LAUNCH_ALLOCATIONS_PER_WINDOW = 16
TRUSTED_SHELL_LAUNCH_ALLOCATION_WINDOW_SECONDS = 60
TRUSTED_SHELL_LAUNCH_TTL_SECONDS = 300


@dataclass(frozen=True, slots=True, repr=False)
class IssuedTrustedShellLaunch:
    launch_id: str
    url: str = field(repr=False)
    expires_at: str

    def __post_init__(self) -> None:
        _uuid(self.launch_id)
        if type(self.url) is not str or not self.url:
            raise ValueError("trusted Shell launch URL is invalid.")
        _timestamp(self.expires_at)

    def __repr__(self) -> str:
        return (
            "IssuedTrustedShellLaunch(launch_id="
            f"{self.launch_id!r}, url=<redacted>, expires_at={self.expires_at!r})"
        )


@dataclass(slots=True, repr=False)
class _IssuedLaunch:
    launch: IssuedTrustedShellLaunch
    command_code: str = field(repr=False)
    presenter_code: str = field(repr=False)
    deadline: float


class TrustedShellLaunchUnavailableError(RuntimeError):
    """Raised without handoff material when an explicit launch cannot be issued."""


class TrustedShellLaunchIssuer:
    """Issue one paired command/presenter launch, or neither, under one lock."""

    __slots__ = (
        "_allocation_history",
        "_closed",
        "_command_handoffs",
        "_launch_ttl_seconds",
        "_launch_url_builder",
        "_launches",
        "_lock",
        "_monotonic_now",
        "_new_uuid",
        "_presenter_handoffs",
        "_utc_now",
    )

    def __init__(
        self,
        *,
        command_handoffs: InMemoryShellAuthorityHandoffCommand,
        presenter_handoffs: InMemoryWebShellPresenterRegistry,
        launch_url_builder: Callable[[str, str], str],
        monotonic_now: Callable[[], float] = time.monotonic,
        utc_now: Callable[[], datetime] | None = None,
        new_uuid: Callable[[], str] | None = None,
        launch_ttl_seconds: int = TRUSTED_SHELL_LAUNCH_TTL_SECONDS,
    ) -> None:
        if type(command_handoffs) is not InMemoryShellAuthorityHandoffCommand:
            raise TypeError("command handoff registry is invalid.")
        if type(presenter_handoffs) is not InMemoryWebShellPresenterRegistry:
            raise TypeError("presenter handoff registry is invalid.")
        if (
            not callable(launch_url_builder)
            or not callable(monotonic_now)
            or utc_now is not None
            and not callable(utc_now)
            or new_uuid is not None
            and not callable(new_uuid)
        ):
            raise TypeError("trusted launch issuer dependencies must be callable.")
        if type(launch_ttl_seconds) is not int or not 1 <= launch_ttl_seconds <= 3600:
            raise ValueError("trusted launch lifetime is invalid.")
        self._command_handoffs = command_handoffs
        self._presenter_handoffs = presenter_handoffs
        self._launch_url_builder = launch_url_builder
        self._monotonic_now = monotonic_now
        self._utc_now = utc_now or (lambda: datetime.now(UTC))
        self._new_uuid = new_uuid or (lambda: str(uuid4()))
        self._launch_ttl_seconds = launch_ttl_seconds
        self._allocation_history: deque[float] = deque()
        self._launches: dict[str, _IssuedLaunch] = {}
        self._closed = False
        self._lock = threading.Lock()

    def issue_url(self) -> str:
        return self.issue_launch().url

    def issue_launch(self) -> IssuedTrustedShellLaunch:
        with self._lock:
            if self._closed:
                raise TrustedShellLaunchUnavailableError(
                    "trusted Shell launch issuance is unavailable."
                )
            now = self._monotonic_snapshot()
            self._purge_expired_locked(now)
            floor = now - TRUSTED_SHELL_LAUNCH_ALLOCATION_WINDOW_SECONDS
            while self._allocation_history and self._allocation_history[0] <= floor:
                self._allocation_history.popleft()
            if len(self._allocation_history) >= TRUSTED_SHELL_LAUNCH_ALLOCATIONS_PER_WINDOW:
                raise TrustedShellLaunchUnavailableError(
                    "trusted Shell launch issuance is unavailable."
                )

            command_code: str | None = None
            presenter_code: str | None = None
            try:
                command_code = self._command_handoffs.issue_handoff()
                presenter_code = self._presenter_handoffs.issue_handoff()
                if hmac.compare_digest(command_code, presenter_code):
                    raise TrustedShellLaunchUnavailableError(
                        "trusted Shell launch issuance is unavailable."
                    )
                launch_url = self._launch_url_builder(command_code, presenter_code)
                if type(launch_url) is not str or not launch_url:
                    raise TrustedShellLaunchUnavailableError(
                        "trusted Shell launch issuance is unavailable."
                    )
                launch_id = _uuid(self._new_uuid())
                issued_at = self._utc_now()
                if (
                    type(issued_at) is not datetime
                    or issued_at.tzinfo is None
                    or issued_at.utcoffset() != timedelta(0)
                ):
                    raise TrustedShellLaunchUnavailableError(
                        "trusted Shell launch issuance is unavailable."
                    )
                launch = IssuedTrustedShellLaunch(
                    launch_id=launch_id,
                    url=launch_url,
                    expires_at=(
                        issued_at.astimezone(UTC) + timedelta(seconds=self._launch_ttl_seconds)
                    ).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
                )
                if launch_id in self._launches:
                    raise TrustedShellLaunchUnavailableError(
                        "trusted Shell launch issuance is unavailable."
                    )
            except Exception:
                if command_code is not None:
                    self._command_handoffs.revoke_handoff(command_code)
                if presenter_code is not None:
                    self._presenter_handoffs.revoke_handoff(presenter_code)
                raise TrustedShellLaunchUnavailableError(
                    "trusted Shell launch issuance is unavailable."
                ) from None
            assert command_code is not None
            assert presenter_code is not None
            self._allocation_history.append(now)
            self._launches[launch.launch_id] = _IssuedLaunch(
                launch=launch,
                command_code=command_code,
                presenter_code=presenter_code,
                deadline=now + self._launch_ttl_seconds,
            )
            return launch

    def revoke_launch(self, launch_id: str) -> bool:
        try:
            exact_launch_id = _uuid(launch_id)
        except ValueError:
            return False
        with self._lock:
            record = self._launches.pop(exact_launch_id, None)
            if record is None:
                return False
            self._revoke_record_locked(record)
            return True

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._allocation_history.clear()
            for record in self._launches.values():
                self._revoke_record_locked(record)
            self._launches.clear()
            self._command_handoffs.close()

    def _purge_expired_locked(self, now: float) -> None:
        for launch_id, record in tuple(self._launches.items()):
            if now < record.deadline:
                continue
            self._launches.pop(launch_id, None)
            self._revoke_record_locked(record)

    def _revoke_record_locked(self, record: _IssuedLaunch) -> None:
        self._command_handoffs.revoke_handoff(record.command_code)
        self._presenter_handoffs.revoke_handoff(record.presenter_code)

    def _monotonic_snapshot(self) -> float:
        value = self._monotonic_now()
        if type(value) not in {int, float} or isinstance(value, bool) or not math.isfinite(value):
            raise TrustedShellLaunchUnavailableError(
                "trusted Shell launch issuance is unavailable."
            )
        return float(value)

    def __repr__(self) -> str:
        return "<TrustedShellLaunchIssuer material=redacted>"

    def __copy__(self) -> NoReturn:
        raise TypeError("trusted Shell launch issuer is noncopyable.")

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        raise TypeError("trusted Shell launch issuer is noncopyable.")


def _uuid(value: object) -> str:
    if type(value) is not str or len(value) != 36:
        raise ValueError("trusted Shell launch identity is invalid.")
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise ValueError("trusted Shell launch identity is invalid.") from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise ValueError("trusted Shell launch identity is invalid.")
    return value


def _timestamp(value: object) -> str:
    if type(value) is not str:
        raise ValueError("trusted Shell launch expiry is invalid.")
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ")
    except ValueError as exc:
        raise ValueError("trusted Shell launch expiry is invalid.") from exc
    if parsed.strftime("%Y-%m-%dT%H:%M:%S.%fZ") != value:
        raise ValueError("trusted Shell launch expiry is invalid.")
    return value
