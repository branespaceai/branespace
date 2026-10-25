"""One native launch, one home, and process-local setup-only authority."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import threading
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from branespace.bootstrap.home.paths import resolve_home

GRANT_LIFETIME_SECONDS = 60
BEARER_LIFETIME_SECONDS = 900
RENEWAL_LIFETIME_SECONDS = 4 * 60 * 60
SETUP_PURPOSE = "branespace.storage_setup.v1"


def _canonical_token(value: object) -> bool:
    if type(value) is not str or re.fullmatch(r"[A-Za-z0-9_-]{43}", value) is None:
        return False
    decoded = base64.urlsafe_b64decode(value + "=")
    return base64.urlsafe_b64encode(decoded).rstrip(b"=").decode("ascii") == value


class StorageSetupAuthority:
    """Created only by explicit native composition, never by an HTTP request.

    The instance fixes the home and purpose. Separate memory-only proof permits
    explicit renewal within the original native lifetime, never ordinary Shell
    authority. A fork cannot inherit access.
    """

    def __init__(
        self,
        home: Path,
        shell_origin: str,
        expected_host: str,
        *,
        clock: Callable[[], float] = time.monotonic,
        utc_now: Callable[[], datetime] = lambda: datetime.now(UTC),
        process_id: Callable[[], int] = os.getpid,
    ) -> None:
        valid = False
        try:
            origin = urlsplit(shell_origin)
            valid = (
                origin.scheme == "http"
                and origin.hostname in {"127.0.0.1", "localhost", "::1"}
                and origin.port is not None
                and 0 < origin.port <= 65535
                and origin.username is None
                and origin.password is None
                and shell_origin == f"http://{expected_host}"
                and origin.netloc == expected_host
                and not origin.path
                and not origin.query
                and not origin.fragment
                and not any(character.isspace() for character in shell_origin)
            )
        except TypeError, ValueError:
            pass
        if not valid:
            raise ValueError("Storage setup requires an exact local Shell origin.")
        self.generation_id = str(uuid4())
        self._home = resolve_home(home)
        self._purpose = SETUP_PURPOSE
        self._origin = shell_origin
        self._host = expected_host
        self._clock = clock
        self._utc_now = utc_now
        self._process_id = process_id
        self._pid = process_id()
        self._lock = threading.Lock()
        self._closed = False
        self._started = clock()
        self._started_utc = utc_now().astimezone(UTC)
        self._grant: str | None = secrets.token_urlsafe(32)
        self._grant_expires = self._started + GRANT_LIFETIME_SECONDS
        self._bearer_digest: bytes | None = None
        self._bearer_expires = 0.0
        self._renewal_digest: bytes | None = None
        self._renewal_expires = self._started + RENEWAL_LIFETIME_SECONDS

    @property
    def home(self) -> Path:
        return self._home

    def launch_url(self) -> str:
        with self._lock:
            if not self._live() or self._grant is None or self._clock() >= self._grant_expires:
                raise ValueError("Storage setup launch authority is unavailable.")
            return f"{self._origin}/storage-setup#branespace_storage_setup={self._grant}"

    def _live(self) -> bool:
        return not self._closed and self._process_id() == self._pid

    def _transport(self, origins: Sequence[str], hosts: Sequence[str]) -> bool:
        return (
            self._live()
            and len(origins) == len(hosts) == 1
            and origins[0] == self._origin
            and hosts[0] == self._host
        )

    def check_transport(self, origins: Sequence[str], hosts: Sequence[str]) -> bool:
        with self._lock:
            return self._transport(origins, hosts)

    def redeem(
        self, grant: str, origins: Sequence[str], hosts: Sequence[str]
    ) -> dict[str, str] | None:
        with self._lock:
            if (
                not self._transport(origins, hosts)
                or self._grant is None
                or self._clock() >= self._grant_expires
                or not _canonical_token(grant)
                or not hmac.compare_digest(self._grant, grant)
            ):
                return None
            # Consumption precedes disclosure. Lost replies never authorize replay.
            self._grant = None
            return self._issue(self._clock())

    def _timestamp(self, deadline: float) -> str:
        # Wall-clock changes cannot extend the monotonic native-session bound.
        value = self._started_utc + timedelta(seconds=deadline - self._started)
        return value.strftime("%Y-%m-%dT%H:%M:%SZ")

    def _issue(self, now: float) -> dict[str, str]:
        """Called under the lock; replace both proofs before disclosing either."""
        bearer = secrets.token_urlsafe(32)
        renewal = secrets.token_urlsafe(32)
        self._bearer_digest = hashlib.sha256(bearer.encode("ascii")).digest()
        self._renewal_digest = hashlib.sha256(renewal.encode("ascii")).digest()
        self._bearer_expires = min(now + BEARER_LIFETIME_SECONDS, self._renewal_expires)
        return {
            "schema": "branespace.storage_setup.authority.v2",
            "scheme": "Bearer",
            "authority_token": bearer,
            "expires_at": self._timestamp(self._bearer_expires),
            "generation_id": self.generation_id,
            "renewal_token": renewal,
            "renewal_expires_at": self._timestamp(self._renewal_expires),
        }

    @staticmethod
    def _proof(authorizations: Sequence[str], digest: bytes | None) -> bool:
        if (
            len(authorizations) != 1
            or digest is None
            or not authorizations[0].startswith("Bearer ")
        ):
            return False
        token = authorizations[0][7:]
        return _canonical_token(token) and hmac.compare_digest(
            digest, hashlib.sha256(token.encode("ascii")).digest()
        )

    def _renewal_allowed(
        self,
        authorizations: Sequence[str],
        origins: Sequence[str],
        hosts: Sequence[str],
    ) -> bool:
        return (
            self._transport(origins, hosts)
            and self._clock() < self._renewal_expires
            and self._proof(authorizations, self._renewal_digest)
        )

    def authorize_renewal(
        self,
        authorizations: Sequence[str],
        origins: Sequence[str],
        hosts: Sequence[str],
    ) -> bool:
        with self._lock:
            return self._renewal_allowed(authorizations, origins, hosts)

    def renew(
        self,
        authorizations: Sequence[str],
        origins: Sequence[str],
        hosts: Sequence[str],
    ) -> dict[str, str] | None:
        with self._lock:
            if not self._renewal_allowed(authorizations, origins, hosts):
                return None
            # A lost reply cannot reuse the consumed proof, even while the old
            # action bearer would otherwise remain unexpired.
            return self._issue(self._clock())

    def authorize(
        self,
        authorizations: Sequence[str],
        origins: Sequence[str],
        hosts: Sequence[str],
    ) -> bool:
        with self._lock:
            return (
                self._transport(origins, hosts)
                and self._clock() < self._bearer_expires
                and self._proof(authorizations, self._bearer_digest)
            )

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._grant = None
            self._bearer_digest = None
            self._renewal_digest = None
