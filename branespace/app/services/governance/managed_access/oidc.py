from __future__ import annotations

import math
import secrets
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit

from authlib.oidc.core import CodeIDToken
from joserfc import jwt
from joserfc.jwk import KeySet

from branespace.app.runtime.managed.issuer_transport import (
    ManagedHttpsResponseLimitExceeded,
    issuer_client,
    issuer_document,
)

from .config import ManagedAuthenticationError, OidcClientConfiguration
from .identity import CompletedOidcLogin, VerifiedLoginIdentity

MAX_PENDING_LOGINS = 64


@dataclass(frozen=True)
class LoginChallenge:
    authorization_url: str = field(repr=False)
    expires_at: int


@dataclass(frozen=True)
class _PendingLogin:
    nonce: str = field(repr=False)
    verifier: str = field(repr=False)
    token_endpoint: str
    jwks_uri: str
    expires_at: int
    monotonic_expiry: float


class OidcRelyingClient:
    """A code/PKCE relying client. Restart invalidates outstanding login attempts.

    The owner opens the returned URL in an external browser and supplies the
    exact callback to complete(). State, nonce and verifier are not persisted;
    private issuer IPC and their protocol-defined transmissions are the only
    process boundaries they cross.
    This is not a service endpoint exchanging arbitrary ID tokens for authority.
    """

    def __init__(
        self,
        configuration: OidcClientConfiguration,
        *,
        clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.configuration = configuration
        self._clock = clock
        self._monotonic = monotonic
        self._pending: dict[str, _PendingLogin] = {}
        self._lock = threading.Lock()
        self._closed = False
        self._clients: set = set()

    @contextmanager
    def _issuer(self):
        with issuer_client(self.configuration) as client:
            with self._lock:
                if self._closed:
                    raise ManagedAuthenticationError("The login client is closed.")
                self._clients.add(client)
            try:
                yield client
            finally:
                with self._lock:
                    self._clients.discard(client)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._pending.clear()
            clients = tuple(self._clients)
        for client in clients:
            client.close()

    def begin(self) -> LoginChallenge:
        try:
            with self._issuer() as client:
                metadata = issuer_document(client, self.configuration.discovery_url)
                if metadata.get("issuer") != self.configuration.issuer:
                    raise ManagedAuthenticationError("The issuer does not match configured trust.")
                for field_name, required in (
                    ("response_types_supported", "code"),
                    ("code_challenge_methods_supported", "S256"),
                    ("id_token_signing_alg_values_supported", self.configuration.signing_algorithm),
                ):
                    values = metadata.get(field_name)
                    if not isinstance(values, list) or required not in values:
                        raise ManagedAuthenticationError(
                            "The issuer does not support the required login profile."
                        )
                authorization = self.configuration.validate_endpoint(
                    metadata.get("authorization_endpoint")
                )
                token_endpoint = self.configuration.validate_endpoint(
                    metadata.get("token_endpoint")
                )
                jwks_uri = self.configuration.validate_endpoint(metadata.get("jwks_uri"))
                nonce, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
                url, state = client.create_authorization_url(
                    authorization,
                    code_verifier=verifier,
                    nonce=nonce,
                    response_type="code",
                    **(
                        {"resource": self.configuration.resource}
                        if self.configuration.resource
                        else {}
                    ),
                )
            now = int(self._clock())
            expires = now + self.configuration.login_timeout_seconds
            with self._lock:
                if self._closed:
                    raise ManagedAuthenticationError("The login client is closed.")
                self._prune_pending(now)
                if len(self._pending) >= MAX_PENDING_LOGINS:
                    raise ManagedAuthenticationError("Too many pending login attempts.")
                self._pending[state] = _PendingLogin(
                    nonce,
                    verifier,
                    token_endpoint,
                    jwks_uri,
                    expires,
                    self._monotonic() + self.configuration.login_timeout_seconds,
                )
            return LoginChallenge(url, expires)
        except ManagedAuthenticationError:
            raise
        except Exception:
            raise ManagedAuthenticationError("Unable to begin trusted issuer login.") from None

    def complete(self, callback_url: str) -> CompletedOidcLogin:
        try:
            parsed = urlsplit(callback_url)
            registered = urlsplit(self.configuration.redirect_uri)
            if (parsed.scheme, parsed.netloc, parsed.path) != (
                registered.scheme,
                registered.netloc,
                registered.path,
            ) or parsed.fragment:
                raise ManagedAuthenticationError("The login callback is not registered.")
            parameters = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
            if any(len(values) != 1 for values in parameters.values()):
                raise ManagedAuthenticationError("The login callback is ambiguous.")
            state = parameters.get("state", [""])[0]
            with self._lock:
                self._prune_pending(int(self._clock()))
                pending = self._pending.pop(state, None)
            # Consume before networking. A failed/uncertain exchange needs a new
            # login, never an automatic authorization-code retry.
            if pending is None:
                raise ManagedAuthenticationError(
                    "The login attempt expired or was already consumed."
                )
            if "error" in parameters or not parameters.get("code", [""])[0]:
                raise ManagedAuthenticationError("The issuer did not complete login.")
            if "iss" in parameters and parameters["iss"][0] != self.configuration.issuer:
                raise ManagedAuthenticationError(
                    "The callback issuer does not match configured trust."
                )
            with self._issuer() as client:
                token = client.fetch_token(
                    pending.token_endpoint,
                    authorization_response=callback_url,
                    state=state,
                    code_verifier=pending.verifier,
                    grant_type="authorization_code",
                    **(
                        {"resource": self.configuration.resource}
                        if self.configuration.resource
                        else {}
                    ),
                )
                if token.get("token_type", "").lower() != "bearer" or "refresh_token" in token:
                    raise ManagedAuthenticationError(
                        "The issuer returned an unsupported token profile."
                    )
                id_token, access_token = token.get("id_token"), token.get("access_token")
                if not all(
                    isinstance(value, str) and 0 < len(value) <= 32_768
                    for value in (id_token, access_token)
                ):
                    raise ManagedAuthenticationError("The issuer returned invalid login tokens.")
                keys = issuer_document(client, pending.jwks_uri)
                decoded = jwt.decode(
                    id_token,
                    KeySet.import_key_set(keys),
                    algorithms=[self.configuration.signing_algorithm],
                )
                claims = CodeIDToken(
                    decoded.claims,
                    decoded.header,
                    options={
                        "iss": {"essential": True, "value": self.configuration.issuer},
                        "aud": {"essential": True, "value": self.configuration.client_id},
                        "sub": {"essential": True},
                    },
                    params={
                        "nonce": pending.nonce,
                        "client_id": self.configuration.client_id,
                        "access_token": access_token,
                    },
                )
                now = int(self._clock())
                claims.validate(now=now, leeway=0)
                subject = claims["sub"]
                issued_at, expires_at = claims["iat"], claims["exp"]
                if not isinstance(subject, str) or not subject or len(subject) > 255:
                    raise ManagedAuthenticationError("The issuer returned an invalid subject.")
                if any(type(value) is not int for value in (issued_at, expires_at)):
                    raise ManagedAuthenticationError("The issuer returned invalid token times.")
                if (
                    not now - self.configuration.proof_max_age_seconds
                    < issued_at
                    <= now
                    < expires_at
                ):
                    raise ManagedAuthenticationError(
                        "The login proof is outside its admitted lifetime."
                    )
                lifetime = token.get("expires_in")
                if (
                    type(lifetime) not in (int, float)
                    or not math.isfinite(lifetime)
                    or lifetime <= 0
                ):
                    raise ManagedAuthenticationError("The access token has no finite lifetime.")
                proof_expiry = min(expires_at, issued_at + self.configuration.proof_max_age_seconds)
                if self._closed or self._monotonic() >= pending.monotonic_expiry:
                    raise ManagedAuthenticationError("The login exchange exceeded its lifetime.")
                return CompletedOidcLogin(
                    VerifiedLoginIdentity(
                        self.configuration.context_id,
                        self.configuration.issuer,
                        subject,
                        issued_at,
                        now,
                        proof_expiry,
                    ),
                    access_token,
                    now + int(lifetime),
                )
        except ManagedHttpsResponseLimitExceeded:
            raise ManagedAuthenticationError(
                "Trusted issuer response exceeds the admitted size."
            ) from None
        except ManagedAuthenticationError:
            raise
        except Exception:
            raise ManagedAuthenticationError("Trusted issuer login verification failed.") from None

    def _prune_pending(self, now: int) -> None:
        monotonic = self._monotonic()
        self._pending = {
            key: value
            for key, value in self._pending.items()
            if value.expires_at > now and value.monotonic_expiry > monotonic
        }
