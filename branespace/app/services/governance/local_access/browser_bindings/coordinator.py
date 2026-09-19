"""Serialized registration, renewal, and revocation authority for browser bindings."""

from __future__ import annotations

import math
import secrets
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import NoReturn
from uuid import uuid4

from branespace.app.services.governance.local_access.trusted_shell_launch import (
    TrustedShellLaunchIssuer,
    TrustedShellLaunchUnavailableError,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterProofRejectedError,
    WebShellPresenterUnavailableError,
)
from branespace.data_layer.sqlite.governance.local_shell_browser_bindings import (
    BINDING_ACTOR_ID,
    BindingConflictError,
    BindingNotFoundError,
    BindingQuotaExceededError,
    BindingStoreError,
    LocalShellBrowserBinding,
    LocalShellBrowserBindingRegistration,
    LocalShellBrowserBindingRevocation,
    SQLiteLocalShellBrowserBindingStore,
)

from .contracts import (
    MANAGEMENT_CHALLENGE_RESULT_SCHEMA,
    PAIRING_CHALLENGE_RESULT_SCHEMA,
    REGISTRATION_CHALLENGE_RESULT_SCHEMA,
    RENEWAL_CHALLENGE_RESULT_SCHEMA,
    BindingInventoryResult,
    BrowserAuthorityGeneration,
    BrowserBindingChallengeResult,
    BrowserBindingProtocolError,
    InventoryProof,
    ManagementChallengeRequest,
    ManagementChallengeResult,
    PairingChallengeRequest,
    PairingProof,
    PairingResult,
    RegistrationChallengeRequest,
    RegistrationProof,
    RegistrationResult,
    RenewalChallengeRequest,
    RenewalProof,
    RenewalResult,
    RevocationProof,
    RevocationResult,
)
from .cryptography import (
    BrowserBindingProofInvalidError,
    encode_canonical_base64url,
    verify_p256_p1363_signature,
)
from .signing import SIGNING_INPUT_SCHEMA, build_signing_frame

BROWSER_BINDING_CHALLENGE_TTL_SECONDS = 30
DEFAULT_ACTIVE_BINDING_LIMIT = 16
DEFAULT_ACTIVE_PRESENTER_LIMIT = 16
LIVE_CHALLENGES_PER_BINDING_OPERATION = 8
MAX_LIVE_BROWSER_BINDING_CHALLENGES = 256
CHALLENGE_ALLOCATIONS_PER_BINDING_WINDOW = 32
CHALLENGE_ALLOCATION_WINDOW_SECONDS = 60
REGISTRATION_ALLOCATIONS_PER_GRANT_WINDOW = 4
REGISTRATION_ALLOCATION_WINDOW_SECONDS = 60
OUTSTANDING_PAIR_LAUNCHES_PER_SOURCE = 4
PAIR_LAUNCH_ALLOCATIONS_PER_SOURCE_WINDOW = 16
PAIR_LAUNCH_ALLOCATION_WINDOW_SECONDS = 3600
PAIR_LAUNCH_TTL_SECONDS = 300
PAIRING_RESULT_TOMBSTONE_TTL_SECONDS = 300
RENEWAL_READBACK_TTL_SECONDS = 300
MAX_RENEWAL_READBACK_RECORDS = 1024


@dataclass(slots=True, repr=False)
class _Challenge:
    challenge_id: str
    operation: str
    binding_id: str
    request_id: str
    signing_input: bytes
    issued_at: str
    expires_at: str
    deadline: float
    public_spki_base64url: str
    launch_presenter_session_id: str | None = None
    registration_grant_id: str | None = None
    credential_schema: str | None = None
    page_instance_id: str | None = None
    target_browser: str | None = None
    target_binding_id: str | None = None
    reason_code: str | None = None
    consumed: bool = False

    def __repr__(self) -> str:
        return f"<_Challenge operation={self.operation!r} material=redacted>"


@dataclass(frozen=True, slots=True)
class _RegistrationGrant:
    grant_id: str
    request: RegistrationChallengeRequest


@dataclass(slots=True, repr=False)
class _RenewalReadback:
    binding_id: str
    page_instance_id: str
    result: RenewalResult | None
    deadline: float

    def __repr__(self) -> str:
        return "<_RenewalReadback authority_generation=redacted>"


class BrowserBindingAuthorityGate:
    """Fail-closed active-binding view shared by every presenter verification path."""

    def __init__(
        self,
        *,
        store: SQLiteLocalShellBrowserBindingStore,
        installation_id: str,
        shell_origin: str,
    ) -> None:
        self._store = store
        self._installation_id = installation_id
        self._shell_origin = shell_origin
        self._healthy = True
        self._lock = threading.Lock()

    @property
    def healthy(self) -> bool:
        with self._lock:
            return self._healthy

    def allows(self, binding_id: str) -> bool:
        with self._lock:
            healthy = self._healthy
        if not healthy:
            return False
        try:
            return self._store.is_active(
                binding_id,
                installation_id=self._installation_id,
                shell_origin=self._shell_origin,
            )
        except Exception:
            return False

    def disable(self) -> None:
        with self._lock:
            self._healthy = False


class BrowserBindingAuthorityCoordinator:
    """Own one process generation's one-use browser-binding challenges."""

    __slots__ = (
        "_active_binding_limit",
        "_active_presenter_limit",
        "_allocation_history",
        "_authority_scope",
        "_authority_token",
        "_challenges",
        "_closed",
        "_gate",
        "_global_challenge_limit",
        "_host_generation_id",
        "_installation_id",
        "_lock",
        "_management_challenges",
        "_management_requests",
        "_monotonic_now",
        "_new_uuid",
        "_pairing_challenges",
        "_expired_pairing_requests",
        "_pairing_history",
        "_pairing_launch_deadlines",
        "_pairing_requests",
        "_pairing_results",
        "_pairing_sources",
        "_presenter_registry",
        "_random_bytes",
        "_registration_challenges",
        "_registration_allocation_history",
        "_registration_grants",
        "_registration_requests",
        "_renewal_challenges",
        "_renewal_result_order",
        "_renewal_requests",
        "_renewal_results",
        "_shell_origin",
        "_store",
        "_supervisor_lifetime_id",
        "_trusted_launch_issuer",
        "_utc_now",
    )

    def __init__(
        self,
        *,
        installation_id: str,
        shell_origin: str,
        authority_scope: str,
        authority_token: str,
        host_generation_id: str,
        supervisor_lifetime_id: str,
        store: SQLiteLocalShellBrowserBindingStore,
        presenter_registry: InMemoryWebShellPresenterRegistry,
        authority_gate: BrowserBindingAuthorityGate,
        trusted_launch_issuer: TrustedShellLaunchIssuer | None = None,
        active_binding_limit: int = DEFAULT_ACTIVE_BINDING_LIMIT,
        active_presenter_limit: int = DEFAULT_ACTIVE_PRESENTER_LIMIT,
        global_challenge_limit: int = MAX_LIVE_BROWSER_BINDING_CHALLENGES,
        monotonic_now: Callable[[], float] = time.monotonic,
        utc_now: Callable[[], datetime] | None = None,
        random_bytes: Callable[[int], bytes] = secrets.token_bytes,
        new_uuid: Callable[[], str] | None = None,
    ) -> None:
        _text(installation_id)
        _text(shell_origin)
        _text(authority_scope)
        _text(authority_token)
        _text(host_generation_id)
        _text(supervisor_lifetime_id)
        if type(store) is not SQLiteLocalShellBrowserBindingStore:
            raise TypeError("browser-binding store is invalid.")
        if type(presenter_registry) is not InMemoryWebShellPresenterRegistry:
            raise TypeError("presenter registry is invalid.")
        if type(authority_gate) is not BrowserBindingAuthorityGate:
            raise TypeError("browser-binding authority gate is invalid.")
        if (
            trusted_launch_issuer is not None
            and type(trusted_launch_issuer) is not TrustedShellLaunchIssuer
        ):
            raise TypeError("trusted Shell launch issuer is invalid.")
        if (
            type(active_binding_limit) is not int
            or not 1 <= active_binding_limit <= 16
            or type(active_presenter_limit) is not int
            or not 1 <= active_presenter_limit <= 1024
            or type(global_challenge_limit) is not int
            or not 1 <= global_challenge_limit <= MAX_LIVE_BROWSER_BINDING_CHALLENGES
        ):
            raise ValueError("browser-binding authority limit is invalid.")
        self._installation_id = installation_id
        self._shell_origin = shell_origin
        self._authority_scope = authority_scope
        self._authority_token = authority_token
        self._host_generation_id = host_generation_id
        self._supervisor_lifetime_id = supervisor_lifetime_id
        self._store = store
        self._presenter_registry = presenter_registry
        self._gate = authority_gate
        self._trusted_launch_issuer = trusted_launch_issuer
        self._active_binding_limit = active_binding_limit
        self._active_presenter_limit = active_presenter_limit
        self._global_challenge_limit = global_challenge_limit
        self._monotonic_now = monotonic_now
        self._utc_now = utc_now or (lambda: datetime.now(UTC))
        self._random_bytes = random_bytes
        self._new_uuid = new_uuid or (lambda: str(uuid4()))
        if not all(
            callable(value)
            for value in (self._monotonic_now, self._utc_now, self._random_bytes, self._new_uuid)
        ):
            raise TypeError("browser-binding coordinator dependencies must be callable.")
        self._challenges: dict[str, _Challenge] = {}
        self._registration_grants: dict[str, _RegistrationGrant] = {}
        self._registration_allocation_history: dict[str, deque[float]] = defaultdict(deque)
        self._registration_requests: dict[str, RegistrationChallengeRequest] = {}
        self._registration_challenges: dict[str, str] = {}
        self._renewal_requests: dict[str, RenewalChallengeRequest] = {}
        self._renewal_challenges: dict[str, str] = {}
        self._renewal_results: dict[str, _RenewalReadback] = {}
        self._renewal_result_order: deque[str] = deque()
        self._pairing_requests: dict[str, PairingChallengeRequest] = {}
        self._pairing_challenges: dict[str, str] = {}
        self._pairing_results: dict[str, PairingResult] = {}
        self._expired_pairing_requests: dict[str, float] = {}
        self._pairing_sources: dict[str, str] = {}
        self._pairing_launch_deadlines: dict[str, float] = {}
        self._pairing_history: dict[str, deque[float]] = defaultdict(deque)
        self._management_requests: dict[str, ManagementChallengeRequest] = {}
        self._management_challenges: dict[str, str] = {}
        self._allocation_history: dict[str, deque[float]] = defaultdict(deque)
        self._closed = False
        self._lock = threading.RLock()

    @property
    def installation_id(self) -> str:
        return self._installation_id

    @property
    def shell_origin(self) -> str:
        return self._shell_origin

    def accepts_origin(self, *, origin: str) -> bool:
        return type(origin) is str and origin == self._shell_origin

    def accepts_shell_host(self, *, shell_host: str) -> bool:
        return type(shell_host) is str and shell_host == self._shell_origin.removeprefix("http://")

    def create_registration_challenge(
        self, request: RegistrationChallengeRequest
    ) -> BrowserBindingChallengeResult:
        if type(request) is not RegistrationChallengeRequest:
            raise BrowserBindingProtocolError("invalid_request")
        with self._lock:
            self._require_healthy()
            committed = self._store.get_by_registration_request(request.registration_request_id)
            if committed is not None:
                if _registration_matches_binding(request, committed):
                    raise BrowserBindingProtocolError("registration_committed")
                raise BrowserBindingProtocolError("registration_conflict")
            prior = self._registration_requests.get(request.registration_request_id)
            if prior is not None and prior != request:
                if not _same_pending_registration(prior, request):
                    raise BrowserBindingProtocolError("idempotency_conflict")
                existing = self._registration_challenges.get(request.registration_request_id)
                if self._reusable_challenge(existing, request=prior) is not None:
                    raise BrowserBindingProtocolError("idempotency_conflict")
            grant = self._registration_grants.get(request.launch_presenter_session_id)
            if grant is not None and grant.request != request:
                raise BrowserBindingProtocolError("idempotency_conflict")
            if not self._presenter_registry.launch_session_is_active(
                presenter_session_id=request.launch_presenter_session_id,
                shell_origin=self._shell_origin,
                actor_id=BINDING_ACTOR_ID,
                authority_scope=self._authority_scope,
                host_generation_id=self._host_generation_id,
            ):
                raise BrowserBindingProtocolError("pairing_not_authorized")
            existing = self._registration_challenges.get(request.registration_request_id)
            reusable = self._reusable_challenge(existing, request=request)
            if reusable is not None:
                return self._challenge_result(reusable, created=False)
            self._admit_challenge_allocation(
                request.binding_id,
                "registration",
                registration_presenter_id=request.launch_presenter_session_id,
            )
            if grant is None:
                grant = _RegistrationGrant(
                    grant_id=self._allocate_uuid(),
                    request=request,
                )
                self._registration_grants[request.launch_presenter_session_id] = grant
            challenge = self._new_registration_challenge(request, grant.grant_id)
            self._registration_requests[request.registration_request_id] = request
            self._registration_challenges[request.registration_request_id] = challenge.challenge_id
            self._challenges[challenge.challenge_id] = challenge
            return self._challenge_result(challenge, created=True)

    def complete_registration(self, proof: RegistrationProof) -> RegistrationResult:
        if type(proof) is not RegistrationProof:
            raise BrowserBindingProtocolError("invalid_request")
        with self._lock:
            challenge = self._consume_challenge(proof.challenge_id, operation="registration")
            if (
                proof.binding_id != challenge.binding_id
                or proof.launch_presenter_session_id != challenge.launch_presenter_session_id
            ):
                raise BrowserBindingProtocolError("proof_invalid")
            self._verify_ecdsa(challenge, proof.ecdsa_signature_base64url)
            assert challenge.registration_grant_id is not None
            assert challenge.launch_presenter_session_id is not None
            assert challenge.credential_schema is not None

            def commit():
                try:
                    return self._store.register(
                        LocalShellBrowserBindingRegistration(
                            binding_id=challenge.binding_id,
                            binding_brane_id=self._allocate_uuid(),
                            installation_id=self._installation_id,
                            shell_origin=self._shell_origin,
                            credential_schema=challenge.credential_schema,
                            public_spki_base64url=challenge.public_spki_base64url,
                            registration_request_id=challenge.request_id,
                            registration_grant_id=challenge.registration_grant_id,
                        ),
                        active_binding_limit=self._active_binding_limit,
                    )
                except BindingQuotaExceededError:
                    raise BrowserBindingProtocolError("quota_exceeded") from None
                except BindingConflictError:
                    raise BrowserBindingProtocolError("registration_conflict") from None
                except BindingStoreError:
                    raise BrowserBindingProtocolError("coordinator_unavailable") from None

            try:
                mutation = self._presenter_registry.apply_launch_registration_proof(
                    presenter_session_id=challenge.launch_presenter_session_id,
                    signing_input=challenge.signing_input,
                    launch_presenter_mac=proof.launch_presenter_mac,
                    durable_commit=commit,
                )
            except WebShellPresenterProofRejectedError:
                raise BrowserBindingProtocolError("proof_invalid") from None
            self._registration_grants.pop(
                challenge.launch_presenter_session_id,
                None,
            )
            self._registration_allocation_history.pop(
                challenge.launch_presenter_session_id,
                None,
            )
            self._registration_requests.pop(challenge.request_id, None)
            self._registration_challenges.pop(challenge.request_id, None)
            return RegistrationResult.from_binding(
                mutation.binding,
                created=mutation.created,
            )

    def create_renewal_challenge(
        self, request: RenewalChallengeRequest
    ) -> BrowserBindingChallengeResult:
        if type(request) is not RenewalChallengeRequest:
            raise BrowserBindingProtocolError("invalid_request")
        with self._lock:
            self._require_healthy()
            binding = self._active_binding(request.binding_id)
            prior = self._renewal_requests.get(request.renewal_request_id)
            if prior is not None and prior != request:
                raise BrowserBindingProtocolError("idempotency_conflict")
            existing = self._renewal_challenges.get(request.renewal_request_id)
            reusable = self._reusable_challenge(existing, request=request)
            if reusable is not None:
                return self._challenge_result(reusable, created=False)
            self._admit_challenge_allocation(request.binding_id, "renewal")
            challenge = self._new_renewal_challenge(request, binding)
            self._renewal_requests[request.renewal_request_id] = request
            self._renewal_challenges[request.renewal_request_id] = challenge.challenge_id
            self._challenges[challenge.challenge_id] = challenge
            return self._challenge_result(challenge, created=True)

    def complete_renewal(self, proof: RenewalProof) -> RenewalResult:
        if type(proof) is not RenewalProof:
            raise BrowserBindingProtocolError("invalid_request")
        with self._lock:
            challenge = self._consume_challenge(proof.challenge_id, operation="renewal")
            if proof.binding_id != challenge.binding_id:
                raise BrowserBindingProtocolError("proof_invalid")
            binding = self._active_binding(challenge.binding_id)
            self._verify_ecdsa(challenge, proof.ecdsa_signature_base64url)
            binding = self._active_binding(challenge.binding_id)
            cached = self._renewal_results.get(challenge.request_id)
            if cached is not None:
                if cached.result is None:
                    raise BrowserBindingProtocolError("expired")
                presenter_session = cached.result.authority_generation.presenter_session
                live = self._presenter_registry.resolve_session(
                    presenter_session_id=presenter_session.presenter_session_id,
                    shell_origin=self._shell_origin,
                    actor_id=BINDING_ACTOR_ID,
                    authority_scope=self._authority_scope,
                    host_generation_id=self._host_generation_id,
                )
                if (
                    live is None
                    or live.browser_binding_id != cached.binding_id
                    or live.page_instance_id != cached.page_instance_id
                ):
                    cached.result = None
                    raise BrowserBindingProtocolError("expired")
                return RenewalResult(
                    binding_id=cached.result.binding_id,
                    installation_id=cached.result.installation_id,
                    shell_origin=cached.result.shell_origin,
                    authority_generation=cached.result.authority_generation,
                    created=False,
                )
            assert challenge.page_instance_id is not None
            readback_started_at = self._monotonic_snapshot()
            try:
                presenter = self._presenter_registry.issue_binding_session(
                    binding_id=binding.binding_id,
                    page_instance_id=challenge.page_instance_id,
                    maximum_active_presenters=self._active_presenter_limit,
                )
            except WebShellPresenterUnavailableError:
                raise BrowserBindingProtocolError("quota_exceeded") from None
            result = RenewalResult(
                binding_id=binding.binding_id,
                installation_id=self._installation_id,
                shell_origin=self._shell_origin,
                authority_generation=BrowserAuthorityGeneration(
                    generation_id=self._host_generation_id,
                    supervisor_lifetime_id=self._supervisor_lifetime_id,
                    authority_token=self._authority_token,
                    presenter_session=presenter,
                ),
                created=True,
            )
            self._retain_renewal_readback(
                request_id=challenge.request_id,
                binding_id=binding.binding_id,
                page_instance_id=challenge.page_instance_id,
                result=result,
                deadline=readback_started_at + RENEWAL_READBACK_TTL_SECONDS,
            )
            self._store.record_last_used(binding_id=binding.binding_id)
            return result

    def create_pairing_challenge(
        self, request: PairingChallengeRequest
    ) -> BrowserBindingChallengeResult:
        if type(request) is not PairingChallengeRequest:
            raise BrowserBindingProtocolError("invalid_request")
        with self._lock:
            self._require_healthy()
            binding = self._active_binding(request.binding_id)
            prior = self._pairing_requests.get(request.pairing_request_id)
            if prior is not None and prior != request:
                raise BrowserBindingProtocolError("idempotency_conflict")
            existing = self._pairing_challenges.get(request.pairing_request_id)
            reusable = self._reusable_challenge(existing, request=request)
            if reusable is not None:
                return self._challenge_result(reusable, created=False)
            self._admit_challenge_allocation(request.binding_id, "pairing")
            challenge = self._new_pairing_challenge(request, binding)
            self._pairing_requests[request.pairing_request_id] = request
            self._pairing_challenges[request.pairing_request_id] = challenge.challenge_id
            self._challenges[challenge.challenge_id] = challenge
            return self._challenge_result(challenge, created=True)

    def complete_pairing(self, proof: PairingProof) -> PairingResult:
        if type(proof) is not PairingProof:
            raise BrowserBindingProtocolError("invalid_request")
        with self._lock:
            challenge = self._consume_challenge(proof.challenge_id, operation="pairing")
            if proof.binding_id != challenge.binding_id:
                raise BrowserBindingProtocolError("proof_invalid")
            self._active_binding(challenge.binding_id)
            self._verify_ecdsa(challenge, proof.ecdsa_signature_base64url)
            self._active_binding(challenge.binding_id)
            if challenge.request_id in self._expired_pairing_requests:
                raise BrowserBindingProtocolError("expired")
            prior = self._pairing_results.get(challenge.request_id)
            if prior is not None:
                deadline = self._pairing_launch_deadlines.get(challenge.request_id)
                now = self._monotonic_snapshot()
                if deadline is None or now >= deadline:
                    self._expire_pairing_launch(challenge.request_id, now=now)
                    raise BrowserBindingProtocolError("expired")
                return PairingResult(
                    pairing_request_id=prior.pairing_request_id,
                    pairing_launch_id=prior.pairing_launch_id,
                    trusted_launch_url=prior.trusted_launch_url,
                    expires_at=prior.expires_at,
                    created=False,
                )
            issuer = self._trusted_launch_issuer
            if issuer is None:
                raise BrowserBindingProtocolError("pairing_not_authorized")
            now = self._monotonic_snapshot()
            self._admit_pair_launch(challenge.binding_id, now=now)
            try:
                issued = issuer.issue_launch()
            except TrustedShellLaunchUnavailableError:
                raise BrowserBindingProtocolError("quota_exceeded") from None
            result = PairingResult(
                pairing_request_id=challenge.request_id,
                pairing_launch_id=issued.launch_id,
                trusted_launch_url=issued.url,
                expires_at=issued.expires_at,
                created=True,
            )
            self._pairing_results[challenge.request_id] = result
            self._pairing_sources[challenge.request_id] = challenge.binding_id
            self._pairing_launch_deadlines[challenge.request_id] = now + PAIR_LAUNCH_TTL_SECONDS
            self._pairing_history[challenge.binding_id].append(now)
            return result

    def create_management_challenge(
        self, request: ManagementChallengeRequest
    ) -> ManagementChallengeResult:
        if type(request) is not ManagementChallengeRequest:
            raise BrowserBindingProtocolError("invalid_request")
        with self._lock:
            self._require_healthy()
            binding = self._active_binding(request.binding_id)
            prior = self._management_requests.get(request.management_request_id)
            if prior is not None and prior != request:
                raise BrowserBindingProtocolError("idempotency_conflict")
            existing = self._management_challenges.get(request.management_request_id)
            reusable = self._reusable_challenge(existing, request=request)
            if reusable is not None:
                return self._management_challenge_result(reusable, created=False)
            self._admit_challenge_allocation(request.binding_id, request.operation)
            challenge = self._new_management_challenge(request, binding)
            self._management_requests[request.management_request_id] = request
            self._management_challenges[request.management_request_id] = challenge.challenge_id
            self._challenges[challenge.challenge_id] = challenge
            return self._management_challenge_result(challenge, created=True)

    def complete_inventory(self, proof: InventoryProof) -> BindingInventoryResult:
        if type(proof) is not InventoryProof:
            raise BrowserBindingProtocolError("invalid_request")
        with self._lock:
            challenge = self._consume_challenge(proof.challenge_id, operation="inventory")
            if proof.binding_id != challenge.binding_id:
                raise BrowserBindingProtocolError("proof_invalid")
            self._active_binding(challenge.binding_id)
            self._verify_ecdsa(challenge, proof.ecdsa_signature_base64url)
            self._active_binding(challenge.binding_id)
            try:
                bindings = self._store.list_for_installation(
                    self._installation_id,
                    limit=self._active_binding_limit,
                )
            except BindingStoreError, ValueError:
                raise BrowserBindingProtocolError("coordinator_unavailable") from None
            return BindingInventoryResult(bindings=bindings)

    def complete_revocation(self, proof: RevocationProof) -> RevocationResult:
        if type(proof) is not RevocationProof:
            raise BrowserBindingProtocolError("invalid_request")
        with self._lock:
            challenge = self._consume_challenge(proof.challenge_id, operation="revocation")
            if proof.binding_id != challenge.binding_id:
                raise BrowserBindingProtocolError("proof_invalid")
            self._active_binding(challenge.binding_id)
            self._verify_ecdsa(challenge, proof.ecdsa_signature_base64url)
            self._active_binding(challenge.binding_id)
            if challenge.target_binding_id is None or challenge.reason_code is None:
                raise BrowserBindingProtocolError("coordinator_unavailable")
            try:
                mutation = self._store.revoke(
                    LocalShellBrowserBindingRevocation(
                        binding_id=challenge.target_binding_id,
                        revocation_request_id=challenge.request_id,
                        reason_code=challenge.reason_code,
                    )
                )
            except BindingConflictError:
                raise BrowserBindingProtocolError("idempotency_conflict") from None
            except BindingStoreError as error:
                if isinstance(error, BindingNotFoundError):
                    raise BrowserBindingProtocolError("not_found") from None
                raise BrowserBindingProtocolError("coordinator_unavailable") from None
            try:
                self._retire_binding_authority(mutation.binding.binding_id)
            except Exception:
                self._gate.disable()
                raise BrowserBindingProtocolError("coordinator_unavailable") from None
            result = RevocationResult.from_binding(
                mutation.binding,
                created=mutation.created,
            )
            return result

    def revoke_all_active(self, *, reason_code: str) -> int:
        """Revoke an old origin under an explicit native control operation."""

        if reason_code not in {"origin_rebound", "installation_replaced"}:
            raise BrowserBindingProtocolError("invalid_request")
        with self._lock:
            self._require_healthy()
            try:
                active = tuple(
                    binding
                    for binding in self._store.list_for_installation(
                        self._installation_id,
                        limit=self._active_binding_limit,
                    )
                    if binding.active
                )
                for binding in active:
                    mutation = self._store.revoke(
                        LocalShellBrowserBindingRevocation(
                            binding_id=binding.binding_id,
                            revocation_request_id=self._allocate_uuid(),
                            reason_code=reason_code,
                        )
                    )
                    self._retire_binding_authority(mutation.binding.binding_id)
            except Exception:
                self._gate.disable()
                raise BrowserBindingProtocolError("coordinator_unavailable") from None
            return len(active)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._gate.disable()
            issuer = self._trusted_launch_issuer
            if issuer is not None:
                for result in self._pairing_results.values():
                    issuer.revoke_launch(result.pairing_launch_id)
            self._challenges.clear()
            self._registration_grants.clear()
            self._registration_allocation_history.clear()
            self._registration_requests.clear()
            self._registration_challenges.clear()
            self._renewal_requests.clear()
            self._renewal_challenges.clear()
            self._renewal_results.clear()
            self._renewal_result_order.clear()
            self._pairing_requests.clear()
            self._pairing_challenges.clear()
            self._pairing_results.clear()
            self._expired_pairing_requests.clear()
            self._pairing_sources.clear()
            self._pairing_launch_deadlines.clear()
            self._pairing_history.clear()
            self._management_requests.clear()
            self._management_challenges.clear()
            self._allocation_history.clear()

    def _new_registration_challenge(
        self,
        request: RegistrationChallengeRequest,
        registration_grant_id: str,
    ) -> _Challenge:
        challenge_id, issued, expires, deadline, nonce = self._challenge_material()
        signing_input = build_signing_frame(
            (
                ("schema", SIGNING_INPUT_SCHEMA.encode()),
                ("operation", b"registration"),
                ("challenge_id", challenge_id.encode()),
                ("binding_id", request.binding_id.encode()),
                ("installation_id", self._installation_id.encode()),
                ("shell_origin", self._shell_origin.encode()),
                ("authority_scope", self._authority_scope.encode()),
                ("expires_at", expires.encode()),
                ("registration_request_id", request.registration_request_id.encode()),
                ("registration_grant_id", registration_grant_id.encode()),
                (
                    "launch_presenter_session_id",
                    request.launch_presenter_session_id.encode(),
                ),
                ("credential_schema", request.credential_schema.encode()),
                ("public_spki", _decode_spki(request.public_spki_base64url)),
                ("nonce", nonce),
            )
        )
        return _Challenge(
            challenge_id=challenge_id,
            operation="registration",
            binding_id=request.binding_id,
            request_id=request.registration_request_id,
            signing_input=signing_input,
            issued_at=issued,
            expires_at=expires,
            deadline=deadline,
            public_spki_base64url=request.public_spki_base64url,
            launch_presenter_session_id=request.launch_presenter_session_id,
            registration_grant_id=registration_grant_id,
            credential_schema=request.credential_schema,
        )

    def _new_renewal_challenge(
        self,
        request: RenewalChallengeRequest,
        binding: LocalShellBrowserBinding,
    ) -> _Challenge:
        challenge_id, issued, expires, deadline, nonce = self._challenge_material()
        signing_input = build_signing_frame(
            (
                ("schema", SIGNING_INPUT_SCHEMA.encode()),
                ("operation", b"renewal"),
                ("challenge_id", challenge_id.encode()),
                ("binding_id", request.binding_id.encode()),
                ("installation_id", self._installation_id.encode()),
                ("shell_origin", self._shell_origin.encode()),
                ("authority_scope", self._authority_scope.encode()),
                ("expires_at", expires.encode()),
                ("renewal_request_id", request.renewal_request_id.encode()),
                ("page_instance_id", request.page_instance_id.encode()),
                ("nonce", nonce),
            )
        )
        return _Challenge(
            challenge_id=challenge_id,
            operation="renewal",
            binding_id=request.binding_id,
            request_id=request.renewal_request_id,
            signing_input=signing_input,
            issued_at=issued,
            expires_at=expires,
            deadline=deadline,
            public_spki_base64url=binding.public_spki_base64url,
            page_instance_id=request.page_instance_id,
        )

    def _new_pairing_challenge(
        self,
        request: PairingChallengeRequest,
        binding: LocalShellBrowserBinding,
    ) -> _Challenge:
        challenge_id, issued, expires, deadline, nonce = self._challenge_material()
        signing_input = build_signing_frame(
            (
                ("schema", SIGNING_INPUT_SCHEMA.encode()),
                ("operation", b"pairing"),
                ("challenge_id", challenge_id.encode()),
                ("binding_id", request.binding_id.encode()),
                ("installation_id", self._installation_id.encode()),
                ("shell_origin", self._shell_origin.encode()),
                ("authority_scope", self._authority_scope.encode()),
                ("expires_at", expires.encode()),
                ("pairing_request_id", request.pairing_request_id.encode()),
                ("page_instance_id", request.page_instance_id.encode()),
                ("target_browser", request.target_browser.encode()),
                ("nonce", nonce),
            )
        )
        return _Challenge(
            challenge_id=challenge_id,
            operation="pairing",
            binding_id=request.binding_id,
            request_id=request.pairing_request_id,
            signing_input=signing_input,
            issued_at=issued,
            expires_at=expires,
            deadline=deadline,
            public_spki_base64url=binding.public_spki_base64url,
            page_instance_id=request.page_instance_id,
            target_browser=request.target_browser,
        )

    def _new_management_challenge(
        self,
        request: ManagementChallengeRequest,
        binding: LocalShellBrowserBinding,
    ) -> _Challenge:
        challenge_id, issued, expires, deadline, nonce = self._challenge_material()
        signing_input = build_signing_frame(
            (
                ("schema", SIGNING_INPUT_SCHEMA.encode()),
                ("operation", request.operation.encode()),
                ("challenge_id", challenge_id.encode()),
                ("binding_id", request.binding_id.encode()),
                ("installation_id", self._installation_id.encode()),
                ("shell_origin", self._shell_origin.encode()),
                ("authority_scope", self._authority_scope.encode()),
                ("expires_at", expires.encode()),
                ("management_request_id", request.management_request_id.encode()),
                ("page_instance_id", request.page_instance_id.encode()),
                ("target_binding_id", request.target_binding_id.encode()),
                ("reason_code", request.reason_code.encode()),
                ("nonce", nonce),
            )
        )
        return _Challenge(
            challenge_id=challenge_id,
            operation=request.operation,
            binding_id=request.binding_id,
            request_id=request.management_request_id,
            signing_input=signing_input,
            issued_at=issued,
            expires_at=expires,
            deadline=deadline,
            public_spki_base64url=binding.public_spki_base64url,
            page_instance_id=request.page_instance_id,
            target_binding_id=request.target_binding_id,
            reason_code=request.reason_code,
        )

    def _challenge_material(self) -> tuple[str, str, str, float, bytes]:
        issued = self._utc_snapshot()
        expires = issued + timedelta(seconds=BROWSER_BINDING_CHALLENGE_TTL_SECONDS)
        nonce = self._random_bytes(32)
        if type(nonce) is not bytes or len(nonce) != 32:
            raise BrowserBindingProtocolError("coordinator_unavailable")
        return (
            self._allocate_uuid(),
            _format_timestamp(issued),
            _format_timestamp(expires),
            self._monotonic_snapshot() + BROWSER_BINDING_CHALLENGE_TTL_SECONDS,
            nonce,
        )

    def _challenge_result(
        self, challenge: _Challenge, *, created: bool
    ) -> BrowserBindingChallengeResult:
        schema = (
            REGISTRATION_CHALLENGE_RESULT_SCHEMA
            if challenge.operation == "registration"
            else PAIRING_CHALLENGE_RESULT_SCHEMA
            if challenge.operation == "pairing"
            else RENEWAL_CHALLENGE_RESULT_SCHEMA
        )
        return BrowserBindingChallengeResult(
            schema=schema,
            challenge_id=challenge.challenge_id,
            binding_id=challenge.binding_id,
            request_id=challenge.request_id,
            signing_input_base64url=encode_canonical_base64url(challenge.signing_input),
            issued_at=challenge.issued_at,
            expires_at=challenge.expires_at,
            created=created,
        )

    def _management_challenge_result(
        self, challenge: _Challenge, *, created: bool
    ) -> ManagementChallengeResult:
        return ManagementChallengeResult(
            schema=MANAGEMENT_CHALLENGE_RESULT_SCHEMA,
            challenge_id=challenge.challenge_id,
            binding_id=challenge.binding_id,
            management_request_id=challenge.request_id,
            operation=challenge.operation,
            signing_input_base64url=encode_canonical_base64url(challenge.signing_input),
            issued_at=challenge.issued_at,
            expires_at=challenge.expires_at,
            created=created,
        )

    def _consume_challenge(self, challenge_id: str, *, operation: str) -> _Challenge:
        self._require_healthy(preserve_challenge_id=challenge_id)
        challenge = self._challenges.get(challenge_id)
        if challenge is None:
            raise BrowserBindingProtocolError("challenge_unknown")
        if challenge.consumed:
            raise BrowserBindingProtocolError("challenge_consumed")
        challenge.consumed = True
        if challenge.operation != operation:
            raise BrowserBindingProtocolError("proof_invalid")
        if self._monotonic_snapshot() >= challenge.deadline:
            self._challenges.pop(challenge_id, None)
            self._discard_challenge_request(challenge_id, challenge)
            raise BrowserBindingProtocolError("expired")
        return challenge

    def _verify_ecdsa(self, challenge: _Challenge, signature: str) -> None:
        try:
            verify_p256_p1363_signature(
                public_spki_base64url=challenge.public_spki_base64url,
                signing_input=challenge.signing_input,
                signature_base64url=signature,
            )
        except BrowserBindingProofInvalidError:
            raise BrowserBindingProtocolError("proof_invalid") from None

    def _active_binding(self, binding_id: str) -> LocalShellBrowserBinding:
        binding = self._store.get(binding_id)
        if binding is None:
            raise BrowserBindingProtocolError("not_found")
        if (
            not binding.active
            or binding.installation_id != self._installation_id
            or binding.shell_origin != self._shell_origin
            or not self._gate.allows(binding_id)
        ):
            raise BrowserBindingProtocolError("binding_revoked")
        return binding

    def _reusable_challenge(
        self,
        challenge_id: str | None,
        *,
        request: (
            RegistrationChallengeRequest
            | RenewalChallengeRequest
            | PairingChallengeRequest
            | ManagementChallengeRequest
        ),
    ) -> _Challenge | None:
        if challenge_id is None:
            return None
        challenge = self._challenges.get(challenge_id)
        if challenge is None or challenge.consumed:
            return None
        if self._monotonic_snapshot() >= challenge.deadline:
            return None
        if challenge.binding_id != request.binding_id:
            raise BrowserBindingProtocolError("idempotency_conflict")
        return challenge

    def _admit_pair_launch(self, binding_id: str, *, now: float) -> None:
        self._purge_pairing_launches(now=now)
        outstanding = sum(
            1
            for request_id, source in self._pairing_sources.items()
            if source == binding_id and request_id in self._pairing_results
        )
        if outstanding >= OUTSTANDING_PAIR_LAUNCHES_PER_SOURCE:
            raise BrowserBindingProtocolError("quota_exceeded")
        history = self._pairing_history[binding_id]
        floor = now - PAIR_LAUNCH_ALLOCATION_WINDOW_SECONDS
        while history and history[0] <= floor:
            history.popleft()
        if len(history) >= PAIR_LAUNCH_ALLOCATIONS_PER_SOURCE_WINDOW:
            raise BrowserBindingProtocolError("quota_exceeded")

    def _purge_pairing_launches(self, *, now: float) -> None:
        for request_id, deadline in tuple(self._pairing_launch_deadlines.items()):
            if now < deadline:
                continue
            self._expire_pairing_launch(request_id, now=now)

    def _expire_pairing_launch(self, request_id: str, *, now: float) -> None:
        result = self._pairing_results.pop(request_id, None)
        self._pairing_launch_deadlines.pop(request_id, None)
        self._expired_pairing_requests[request_id] = now + PAIRING_RESULT_TOMBSTONE_TTL_SECONDS
        issuer = self._trusted_launch_issuer
        if result is not None and issuer is not None:
            issuer.revoke_launch(result.pairing_launch_id)

    def _purge_expired_pairing_tombstones(self, *, now: float) -> None:
        for request_id, deadline in tuple(self._expired_pairing_requests.items()):
            if now < deadline:
                continue
            self._expired_pairing_requests.pop(request_id, None)
            self._pairing_requests.pop(request_id, None)
            self._pairing_challenges.pop(request_id, None)
            self._pairing_sources.pop(request_id, None)

    def _retain_renewal_readback(
        self,
        *,
        request_id: str,
        binding_id: str,
        page_instance_id: str,
        result: RenewalResult,
        deadline: float,
    ) -> None:
        for prior_request_id, prior in self._renewal_results.items():
            if (
                prior_request_id != request_id
                and prior.binding_id == binding_id
                and prior.page_instance_id == page_instance_id
            ):
                prior.result = None
        if request_id not in self._renewal_results:
            self._renewal_result_order.append(request_id)
        self._renewal_results[request_id] = _RenewalReadback(
            binding_id=binding_id,
            page_instance_id=page_instance_id,
            result=result,
            deadline=deadline,
        )
        while len(self._renewal_results) > MAX_RENEWAL_READBACK_RECORDS:
            evicted = self._renewal_result_order.popleft()
            if self._renewal_results.pop(evicted, None) is None:
                continue
            self._renewal_requests.pop(evicted, None)
            challenge_id = self._renewal_challenges.pop(evicted, None)
            if challenge_id is not None:
                self._challenges.pop(challenge_id, None)

    def _purge_expired_renewal_readbacks(self, *, now: float) -> None:
        for readback in self._renewal_results.values():
            if now >= readback.deadline:
                readback.result = None

    def _retire_binding_authority(self, binding_id: str) -> None:
        issuer = self._trusted_launch_issuer
        for request_id, source in tuple(self._pairing_sources.items()):
            if source != binding_id:
                continue
            result = self._pairing_results.pop(request_id, None)
            self._pairing_sources.pop(request_id, None)
            self._pairing_launch_deadlines.pop(request_id, None)
            self._expired_pairing_requests.pop(request_id, None)
            if result is not None and issuer is not None:
                issuer.revoke_launch(result.pairing_launch_id)
        for challenge_id, challenge in tuple(self._challenges.items()):
            if challenge.binding_id == binding_id:
                self._challenges.pop(challenge_id, None)
        for presenter_id, grant in tuple(self._registration_grants.items()):
            if grant.request.binding_id == binding_id:
                self._registration_grants.pop(presenter_id, None)
                self._registration_allocation_history.pop(presenter_id, None)
        retired_renewal_requests: set[str] = set()
        for request_id, request in tuple(self._registration_requests.items()):
            if request.binding_id == binding_id:
                self._registration_requests.pop(request_id, None)
                self._registration_challenges.pop(request_id, None)
        for request_id, request in tuple(self._renewal_requests.items()):
            if request.binding_id == binding_id:
                self._renewal_requests.pop(request_id, None)
                self._renewal_challenges.pop(request_id, None)
                self._renewal_results.pop(request_id, None)
                retired_renewal_requests.add(request_id)
        if retired_renewal_requests:
            self._renewal_result_order = deque(
                request_id
                for request_id in self._renewal_result_order
                if request_id not in retired_renewal_requests
            )
        for request_id, request in tuple(self._pairing_requests.items()):
            if request.binding_id == binding_id:
                self._pairing_requests.pop(request_id, None)
                self._pairing_challenges.pop(request_id, None)
        for request_id, request in tuple(self._management_requests.items()):
            if request.binding_id == binding_id:
                self._management_requests.pop(request_id, None)
                self._management_challenges.pop(request_id, None)
        self._pairing_history.pop(binding_id, None)
        self._allocation_history.pop(binding_id, None)
        self._presenter_registry.retire_binding(binding_id=binding_id)

    def _admit_challenge_allocation(
        self,
        binding_id: str,
        operation: str,
        *,
        registration_presenter_id: str | None = None,
    ) -> None:
        now = self._monotonic_snapshot()
        self._purge_expired_challenges(now=now)
        global_live = sum(
            1
            for challenge in self._challenges.values()
            if not challenge.consumed and now < challenge.deadline
        )
        if global_live >= self._global_challenge_limit:
            raise BrowserBindingProtocolError("quota_exceeded")
        live = sum(
            1
            for challenge in self._challenges.values()
            if challenge.binding_id == binding_id
            and challenge.operation == operation
            and not challenge.consumed
            and now < challenge.deadline
        )
        if live >= LIVE_CHALLENGES_PER_BINDING_OPERATION:
            raise BrowserBindingProtocolError("quota_exceeded")
        history = self._allocation_history[binding_id]
        floor = now - CHALLENGE_ALLOCATION_WINDOW_SECONDS
        while history and history[0] <= floor:
            history.popleft()
        if len(history) >= CHALLENGE_ALLOCATIONS_PER_BINDING_WINDOW:
            raise BrowserBindingProtocolError("quota_exceeded")
        registration_history = None
        if registration_presenter_id is not None:
            registration_history = self._registration_allocation_history[registration_presenter_id]
            registration_floor = now - REGISTRATION_ALLOCATION_WINDOW_SECONDS
            while registration_history and registration_history[0] <= registration_floor:
                registration_history.popleft()
            if len(registration_history) >= REGISTRATION_ALLOCATIONS_PER_GRANT_WINDOW:
                raise BrowserBindingProtocolError("quota_exceeded")
        history.append(now)
        if registration_history is not None:
            registration_history.append(now)

    def _require_healthy(self, *, preserve_challenge_id: str | None = None) -> None:
        if self._closed or not self._gate.healthy:
            raise BrowserBindingProtocolError("coordinator_unavailable")
        now = self._monotonic_snapshot()
        self._purge_expired_challenges(
            now=now,
            preserve_challenge_id=preserve_challenge_id,
        )
        self._purge_expired_renewal_readbacks(now=now)
        self._purge_pairing_launches(now=now)
        self._purge_expired_pairing_tombstones(now=now)
        self._purge_inactive_registration_grants()

    def _purge_expired_challenges(
        self,
        *,
        now: float,
        preserve_challenge_id: str | None = None,
    ) -> None:
        for challenge_id, challenge in tuple(self._challenges.items()):
            if challenge_id == preserve_challenge_id or now < challenge.deadline:
                continue
            self._challenges.pop(challenge_id, None)
            self._discard_challenge_request(challenge_id, challenge)

    def _discard_challenge_request(
        self,
        challenge_id: str,
        challenge: _Challenge,
    ) -> None:
        request_id = challenge.request_id
        if challenge.operation == "registration":
            if self._registration_challenges.get(request_id) == challenge_id:
                self._registration_challenges.pop(request_id, None)
                self._registration_requests.pop(request_id, None)
            return
        if challenge.operation == "renewal":
            if self._renewal_challenges.get(request_id) == challenge_id:
                self._renewal_challenges.pop(request_id, None)
                if request_id not in self._renewal_results:
                    self._renewal_requests.pop(request_id, None)
            return
        if challenge.operation == "pairing":
            if self._pairing_challenges.get(request_id) == challenge_id:
                self._pairing_challenges.pop(request_id, None)
                if (
                    request_id not in self._pairing_results
                    and request_id not in self._expired_pairing_requests
                ):
                    self._pairing_requests.pop(request_id, None)
            return
        if self._management_challenges.get(request_id) == challenge_id:
            self._management_challenges.pop(request_id, None)
            self._management_requests.pop(request_id, None)

    def _purge_inactive_registration_grants(self) -> None:
        for presenter_id in tuple(self._registration_grants):
            try:
                active = self._presenter_registry.launch_session_is_active(
                    presenter_session_id=presenter_id,
                    shell_origin=self._shell_origin,
                    actor_id=BINDING_ACTOR_ID,
                    authority_scope=self._authority_scope,
                    host_generation_id=self._host_generation_id,
                )
            except Exception:
                active = False
            if active:
                continue
            self._registration_grants.pop(presenter_id, None)
            self._registration_allocation_history.pop(presenter_id, None)

    def _allocate_uuid(self) -> str:
        value = self._new_uuid()
        try:
            from uuid import RFC_4122, UUID

            parsed = UUID(value)
        except AttributeError, TypeError, ValueError:
            raise BrowserBindingProtocolError("coordinator_unavailable") from None
        if str(parsed) != value or parsed.variant != RFC_4122:
            raise BrowserBindingProtocolError("coordinator_unavailable")
        return value

    def _monotonic_snapshot(self) -> float:
        value = self._monotonic_now()
        if type(value) not in {int, float} or isinstance(value, bool) or not math.isfinite(value):
            raise BrowserBindingProtocolError("coordinator_unavailable")
        return float(value)

    def _utc_snapshot(self) -> datetime:
        value = self._utc_now()
        if type(value) is not datetime or value.tzinfo is None or value.utcoffset() != timedelta(0):
            raise BrowserBindingProtocolError("coordinator_unavailable")
        return value.astimezone(UTC)

    def __repr__(self) -> str:
        return "<BrowserBindingAuthorityCoordinator material=redacted>"

    def __copy__(self) -> NoReturn:
        raise TypeError("browser-binding coordinator is noncopyable.")

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        raise TypeError("browser-binding coordinator is noncopyable.")


def _decode_spki(value: str) -> bytes:
    from .cryptography import canonical_p256_spki

    return canonical_p256_spki(value)


def _registration_matches_binding(
    request: RegistrationChallengeRequest,
    binding: LocalShellBrowserBinding,
) -> bool:
    return (
        request.binding_id == binding.binding_id
        and request.registration_request_id == binding.registration_request_id
        and request.credential_schema == binding.credential_schema
        and request.public_spki_base64url == binding.public_spki_base64url
    )


def _same_pending_registration(
    prior: RegistrationChallengeRequest,
    candidate: RegistrationChallengeRequest,
) -> bool:
    """Allow a fresh explicit launch to resume one unchanged pending key."""

    return (
        prior.binding_id == candidate.binding_id
        and prior.registration_request_id == candidate.registration_request_id
        and prior.credential_schema == candidate.credential_schema
        and prior.public_spki_base64url == candidate.public_spki_base64url
    )


def _format_timestamp(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _text(value: object) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError("coordinator text value is invalid.")
    return value


__all__ = (
    "BROWSER_BINDING_CHALLENGE_TTL_SECONDS",
    "CHALLENGE_ALLOCATIONS_PER_BINDING_WINDOW",
    "DEFAULT_ACTIVE_BINDING_LIMIT",
    "DEFAULT_ACTIVE_PRESENTER_LIMIT",
    "LIVE_CHALLENGES_PER_BINDING_OPERATION",
    "MAX_LIVE_BROWSER_BINDING_CHALLENGES",
    "REGISTRATION_ALLOCATIONS_PER_GRANT_WINDOW",
    "BrowserBindingAuthorityCoordinator",
    "BrowserBindingAuthorityGate",
)
