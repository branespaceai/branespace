"""Process-local custody coordination for active computer challenges.

Selected storage serializes direct and sequential challenge replacement. This registry
mirrors that exact tuple transition for the live mounted-resource owners which
cannot be represented by durable metadata.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import RLock, Timer, current_thread, get_ident
from typing import Any, NoReturn
from uuid import RFC_4122, UUID
from weakref import WeakValueDictionary

from branespace.app.runtime.storage.selection import (
    conversation_storage_scope,
    initial_preparation_provider_original,
)
from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    MountedComputerResourceCatalog,
    PreparedComputerResource,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedChallenge,
)

_OWNER_GUARD = object()
_REGISTRY_PID = os.getpid()
_REGISTRY_LOCK = RLock()
_REGISTRY: dict[tuple[Path, str, str], _LiveComputerChallengeOwner] = {}
_TRANSITION_GATES: WeakValueDictionary[
    tuple[Path, str, str], _LiveComputerChallengeTransitionGate
] = WeakValueDictionary()
_PROFILES = frozenset({"direct", "sequential"})
_MAX_EXPIRY_RECHECK_SECONDS = 30.0
_REVOCATION_RETRY_SECONDS = 1.0


class _LiveComputerChallengeTransitionGate:
    """One bounded-lifetime serialization gate for an exact durable tuple."""

    __slots__ = ("_lock", "__weakref__")

    def __init__(self) -> None:
        self._lock = RLock()

    def __enter__(self) -> None:
        self._lock.acquire()

    def __exit__(
        self,
        _exception_type: object,
        _exception: object,
        _traceback: object,
    ) -> None:
        self._lock.release()

    def is_owned_by_current_thread(self) -> bool:
        return self._lock._is_owned()  # type: ignore[attr-defined]


class LiveComputerChallengeOwnerTransitionCustody:
    """Thread-affine hold over one exact registered owner's transition gate."""

    __slots__ = (
        "_gate",
        "_owner_pid",
        "_owner_thread",
        "_owner_thread_id",
        "_release_started",
        "_released",
    )

    def __init__(
        self,
        *,
        gate: _LiveComputerChallengeTransitionGate,
        _guard: object,
    ) -> None:
        if _guard is not _OWNER_GUARD or type(gate) is not _LiveComputerChallengeTransitionGate:
            raise TypeError("live computer challenge transition custody is invalid.")
        self._gate = gate
        self._owner_pid = os.getpid()
        self._owner_thread = current_thread()
        self._owner_thread_id = get_ident()
        self._release_started = False
        self._released = False

    def release(self) -> None:
        if (
            os.getpid() != self._owner_pid
            or current_thread() is not self._owner_thread
            or get_ident() != self._owner_thread_id
        ):
            raise RuntimeError("live computer challenge transition custody is unavailable.")
        if self._released:
            return
        self._release_started = True
        try:
            self._gate.__exit__(None, None, None)
        except RuntimeError:
            # The only exact same-thread retry reaches this branch when an
            # asynchronous exception landed after the RLock released but
            # before terminal publication.
            if self._gate.is_owned_by_current_thread():
                raise
        else:
            self._released = True
            return
        self._released = True

    def __copy__(self) -> NoReturn:
        raise TypeError("live computer challenge transition custody is process-local.")

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError("live computer challenge transition custody is process-local.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("live computer challenge transition custody is process-local.")

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError("live computer challenge transition custody is process-local.")

    def __repr__(self) -> str:
        return "<live computer challenge transition custody token=redacted>"


class _LiveComputerChallengeOwner:
    """One idempotently revocable, nonserializable live challenge owner."""

    __slots__ = (
        "_challenge_id",
        "_expires_at",
        "_expiry_arm_token",
        "_expiry_timer",
        "_lock",
        "_owner",
        "_profile",
        "_registration_token",
        "_state",
        "_utc_clock",
    )

    def __init__(
        self,
        *,
        challenge_id: str,
        expires_at: str,
        profile: str,
        owner: object,
        utc_clock: Callable[[], datetime],
        _guard: object,
    ) -> None:
        if (
            _guard is not _OWNER_GUARD
            or profile not in _PROFILES
            or not callable(utc_clock)
            or not callable(getattr(owner, "_revoke_for_live_challenge_registry", None))
        ):
            raise TypeError("live computer challenge owner is invalid.")
        self._challenge_id = _canonical_uuid(challenge_id)
        self._profile = profile
        self._owner = owner
        self._expires_at = _timestamp("expiry time", expires_at)
        self._utc_clock = utc_clock
        self._lock = RLock()
        self._state = "ready"
        self._expiry_timer: Timer | None = None
        self._expiry_arm_token: object | None = None
        self._registration_token = object()

    @property
    def identity(self) -> tuple[str, str]:
        return (self._profile, self._challenge_id)

    @property
    def registration_token(self) -> object:
        return self._registration_token

    def remaining_expiry_seconds(self) -> float:
        now = _read_utc_clock(self._utc_clock)
        return max(0.0, (self._expires_at - now).total_seconds())

    def replace_expiry_arm(
        self,
        *,
        expected_arm_token: object | None,
        timer: Timer,
        arm_token: object,
    ) -> None:
        with self._lock:
            if (
                self._state in {"released", "revoked"}
                or self._expiry_arm_token is not expected_arm_token
            ):
                raise RuntimeError("live computer challenge expiry is unavailable.")
            prior = self._expiry_timer
            self._expiry_timer = timer
            self._expiry_arm_token = arm_token
        if prior is not None:
            prior.cancel()

    def detach_expiry_arm(self, arm_token: object) -> None:
        with self._lock:
            if self._expiry_arm_token is not arm_token:
                return
            timer = self._expiry_timer
            self._expiry_timer = None
            self._expiry_arm_token = None
        if timer is not None:
            timer.cancel()

    def is_current_expiry_arm(self, arm_token: object) -> bool:
        with self._lock:
            return (
                self._state not in {"released", "revoked"} and self._expiry_arm_token is arm_token
            )

    def current_expiry_arm_token(self) -> object | None:
        with self._lock:
            return self._expiry_arm_token

    def require_claimable(self) -> None:
        with self._lock:
            if self._state != "ready":
                raise RuntimeError("live computer challenge owner is unavailable.")

    def is_ready(self) -> bool:
        with self._lock:
            return self._state == "ready"

    def is_revocation_pending(self) -> bool:
        with self._lock:
            return self._state == "revocation_pending"

    def release(self) -> None:
        with self._lock:
            if self._state == "released":
                return
            if self._state != "ready":
                raise RuntimeError("live computer challenge owner is unavailable.")
            self._state = "released"
            self._cancel_expiry_locked()

    def revoke(self) -> None:
        with self._lock:
            if self._state in {"released", "revoked"}:
                return
            if self._state not in {"ready", "revocation_pending"}:
                raise RuntimeError("live computer challenge owner is unavailable.")
            self._state = "revocation_pending"
        self._owner._revoke_for_live_challenge_registry()  # type: ignore[attr-defined]
        with self._lock:
            self._state = "revoked"
            self._cancel_expiry_locked()

    def _cancel_expiry_locked(self) -> None:
        timer = self._expiry_timer
        self._expiry_timer = None
        self._expiry_arm_token = None
        if timer is not None:
            timer.cancel()

    def __copy__(self) -> NoReturn:
        raise TypeError("live computer challenge owners are process-local.")

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError("live computer challenge owners are process-local.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("live computer challenge owners are process-local.")

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError("live computer challenge owners are process-local.")

    def __repr__(self) -> str:
        return "<live computer challenge owner token=redacted>"


class _DirectComputerChallengeOwner:
    __slots__ = ("_catalog", "_preparation")

    def __init__(
        self,
        *,
        catalog: MountedComputerResourceCatalog,
        preparation: PreparedComputerResource,
    ) -> None:
        if (
            type(catalog) is not MountedComputerResourceCatalog
            or type(preparation) is not PreparedComputerResource
        ):
            raise TypeError("direct computer challenge owner is invalid.")
        self._catalog = catalog
        self._preparation = preparation

    def _revoke_for_live_challenge_registry(self) -> None:
        self._catalog.revoke_prepared_resource_for_challenge(self._preparation)


def register_direct_live_computer_challenge_owner(
    *,
    app_home: Path,
    storage_provider,
    authority_scope: str,
    physical_resource_lock_id: str,
    challenge_id: str,
    expires_at: str,
    utc_clock: Callable[[], datetime],
    catalog: MountedComputerResourceCatalog,
    preparation: PreparedComputerResource,
) -> None:
    """Mirror one strictly confirmed direct preparation into live custody."""

    owner = _DirectComputerChallengeOwner(
        catalog=catalog,
        preparation=preparation,
    )
    _register(
        app_home=app_home,
        storage_provider=storage_provider,
        authority_scope=authority_scope,
        physical_resource_lock_id=physical_resource_lock_id,
        challenge_id=challenge_id,
        expires_at=expires_at,
        profile="direct",
        owner=owner,
        utc_clock=utc_clock,
    )


def register_sequential_live_computer_challenge_owner(
    *,
    app_home: Path,
    authority_scope: str,
    physical_resource_lock_id: str,
    challenge_id: str,
    expires_at: str,
    owner: object,
    utc_clock: Callable[[], datetime],
    storage_provider=None,
    expected_history=None,
) -> None:
    """Mirror one strictly confirmed sequential preparation into live custody."""

    _register(
        app_home=app_home,
        authority_scope=authority_scope,
        physical_resource_lock_id=physical_resource_lock_id,
        challenge_id=challenge_id,
        expires_at=expires_at,
        profile="sequential",
        owner=owner,
        utc_clock=utc_clock,
        storage_provider=storage_provider,
        expected_history=expected_history,
    )


def revoke_live_computer_challenge_owner(
    *,
    app_home: Path,
    authority_scope: str,
    physical_resource_lock_id: str,
    challenge_id: str,
    profile: str,
) -> None:
    """Revoke only the registry entry matching one exact durable identity."""

    _require_registry_process()
    key = _key(
        app_home=app_home,
        authority_scope=authority_scope,
        physical_resource_lock_id=physical_resource_lock_id,
    )
    identity = (_profile(profile), _canonical_uuid(challenge_id))
    with _transition_gate(key):
        with _REGISTRY_LOCK:
            current = _REGISTRY.get(key)
        if current is None or current.identity != identity:
            return
        try:
            current.revoke()
        except Exception:
            _rearm_revocation_retry(
                key=key,
                owner=current,
                expected_arm_token=current.current_expiry_arm_token(),
            )
            raise
        _pop_exact_registry_owner(key, current)


def revoke_direct_live_computer_challenge_owner(
    *,
    app_home: Path,
    challenge: ComputerSupervisedChallenge,
) -> None:
    """Revoke the exact direct owner named by a terminal challenge row."""

    if type(challenge) is not ComputerSupervisedChallenge:
        raise TypeError("direct live computer challenge is invalid.")
    revoke_live_computer_challenge_owner(
        app_home=app_home,
        authority_scope=challenge.authority_scope,
        physical_resource_lock_id=challenge.physical_resource_lock_id,
        challenge_id=challenge.challenge_id,
        profile="direct",
    )


def release_live_computer_challenge_owner(
    *,
    app_home: Path,
    authority_scope: str,
    physical_resource_lock_id: str,
    challenge_id: str,
    profile: str,
) -> None:
    """Forget an exact owner after its live custody transferred successfully."""

    _require_registry_process()
    key = _key(
        app_home=app_home,
        authority_scope=authority_scope,
        physical_resource_lock_id=physical_resource_lock_id,
    )
    identity = (_profile(profile), _canonical_uuid(challenge_id))
    with _transition_gate(key):
        with _REGISTRY_LOCK:
            current = _REGISTRY.get(key)
        if current is None:
            return
        if current.identity != identity:
            raise RuntimeError("live computer challenge owner identity drifted.")
        current.release()
        _pop_exact_registry_owner(key, current)


def reconcile_live_computer_challenge_owner(
    *,
    app_home: Path,
    authority_scope: str,
    physical_resource_lock_id: str,
    storage_provider=None,
    expected_history=None,
) -> None:
    """Revoke a live owner no longer named by the durable active tuple."""

    _require_registry_process()
    key = _key(
        app_home=app_home,
        authority_scope=authority_scope,
        physical_resource_lock_id=physical_resource_lock_id,
    )
    with _transition_gate(key):
        with _REGISTRY_LOCK:
            current = _REGISTRY.get(key)
        if current is None:
            return
        # No durable read is needed to revoke an absent process-local owner.
        # Registration still reads the active tuple freshly under this gate.
        durable_identity = _durable_active_identity(
            key, storage_provider=storage_provider, expected_history=expected_history
        )
        if current.identity == durable_identity and current.is_ready():
            return
        try:
            current.revoke()
        except Exception:
            _rearm_revocation_retry(
                key=key,
                owner=current,
                expected_arm_token=current.current_expiry_arm_token(),
            )
            raise
        _pop_exact_registry_owner(key, current)


@contextmanager
def live_computer_challenge_transition(
    *,
    app_home: Path,
    authority_scope: str,
    physical_resource_lock_id: str,
) -> Iterator[None]:
    """Serialize one preparation or terminal transition for an exact tuple."""

    _require_registry_process()
    key = _key(
        app_home=app_home,
        authority_scope=authority_scope,
        physical_resource_lock_id=physical_resource_lock_id,
    )
    with _transition_gate(key):
        yield


def claim_live_computer_challenge_owner_transition(
    *,
    app_home: Path,
    authority_scope: str,
    physical_resource_lock_id: str,
    challenge_id: str,
    profile: str,
    _response_construction_handoff: object | None = None,
) -> LiveComputerChallengeOwnerTransitionCustody | None:
    """Hold the exact registered owner stable across consumption and transfer."""

    _require_registry_process()
    key = _key(
        app_home=app_home,
        authority_scope=authority_scope,
        physical_resource_lock_id=physical_resource_lock_id,
    )
    identity = (_profile(profile), _canonical_uuid(challenge_id))
    gate = _transition_gate(key)
    gate.__enter__()
    custody = None
    deposited = False
    try:
        with _REGISTRY_LOCK:
            current = _REGISTRY.get(key)
            if current is None or current.identity != identity:
                raise RuntimeError("live computer challenge owner identity drifted.")
        current.require_claimable()
        custody = LiveComputerChallengeOwnerTransitionCustody(
            gate=gate,
            _guard=_OWNER_GUARD,
        )
        if _response_construction_handoff is None:
            return custody
        from branespace.app.services.agents.runs.sequential.construction.session.cleanup import (
            _deposit_live_computer_challenge_transition_from_source,
            _session_initialization_handoff_owns_live_transition,
        )

        deposited = _deposit_live_computer_challenge_transition_from_source(
            _response_construction_handoff,
            transition=custody,
        )
        if not deposited:
            deposited = _session_initialization_handoff_owns_live_transition(
                _response_construction_handoff,
                transition=custody,
            )
            raise RuntimeError("live computer challenge transition custody is unavailable.")
        return None
    except BaseException:
        if not deposited and custody is not None and _response_construction_handoff is not None:
            with suppress(BaseException):
                from branespace.app.services.agents.runs.sequential.construction.session.cleanup import (
                    _session_initialization_handoff_owns_live_transition,
                )

                deposited = _session_initialization_handoff_owns_live_transition(
                    _response_construction_handoff,
                    transition=custody,
                )
        if not deposited:
            gate.__exit__(None, None, None)
        raise


def _register(
    *,
    app_home: Path,
    authority_scope: str,
    physical_resource_lock_id: str,
    challenge_id: str,
    expires_at: str,
    profile: str,
    owner: object,
    utc_clock: Callable[[], datetime],
    storage_provider=None,
    expected_history=None,
) -> None:
    _require_registry_process()
    key = _key(
        app_home=app_home,
        authority_scope=authority_scope,
        physical_resource_lock_id=physical_resource_lock_id,
    )
    replacement = _LiveComputerChallengeOwner(
        challenge_id=challenge_id,
        expires_at=expires_at,
        profile=_profile(profile),
        owner=owner,
        utc_clock=utc_clock,
        _guard=_OWNER_GUARD,
    )
    with _transition_gate(key):
        if (
            _durable_active_identity(
                key, storage_provider=storage_provider, expected_history=expected_history
            )
            != replacement.identity
        ):
            replacement.revoke()
            raise RuntimeError("durable live computer challenge identity drifted.")
        with _REGISTRY_LOCK:
            current = _REGISTRY.get(key)
        if current is not None:
            if current.identity == replacement.identity:
                replacement.revoke()
                raise RuntimeError("live computer challenge owner was already registered.")
            try:
                current.revoke()
            except Exception:
                _rearm_revocation_retry(
                    key=key,
                    owner=current,
                    expected_arm_token=current.current_expiry_arm_token(),
                )
                replacement.revoke()
                raise RuntimeError(
                    "replaced live computer challenge owner could not be revoked."
                ) from None
            _pop_exact_registry_owner(key, current)
        try:
            expiry_delay = replacement.remaining_expiry_seconds()
        except Exception:
            with suppress(Exception):
                replacement.revoke()
            raise RuntimeError("live computer challenge expiry is unavailable.") from None
        with _REGISTRY_LOCK:
            _REGISTRY[key] = replacement
        try:
            _arm_registered_owner_expiry(
                key=key,
                owner=replacement,
                delay_seconds=_bounded_expiry_recheck(expiry_delay),
                expected_arm_token=None,
            )
        except Exception:
            try:
                replacement.revoke()
            except Exception:
                _rearm_revocation_retry(
                    key=key,
                    owner=replacement,
                    expected_arm_token=replacement.current_expiry_arm_token(),
                )
                # Keep failed cleanup tracked and nonclaimable so exact
                # reconciliation can retry instead of orphaning live custody.
                raise RuntimeError("live computer challenge expiry is unavailable.") from None
            _pop_exact_registry_owner(key, replacement)
            raise RuntimeError("live computer challenge expiry is unavailable.") from None


def _expire_registered_owner(
    key: tuple[Path, str, str],
    identity: tuple[str, str],
    registration_token: object,
    arm_token: object,
) -> None:
    """Revoke one exact registration when its process-local deadline arrives."""

    if os.getpid() != _REGISTRY_PID:
        return
    with _transition_gate(key):
        with _REGISTRY_LOCK:
            current = _REGISTRY.get(key)
        if (
            current is None
            or current.identity != identity
            or current.registration_token is not registration_token
            or not current.is_current_expiry_arm(arm_token)
        ):
            return
        if current.is_revocation_pending():
            try:
                current.revoke()
            except Exception:
                _rearm_revocation_retry(
                    key=key,
                    owner=current,
                    expected_arm_token=arm_token,
                )
                return
            _pop_exact_registry_owner(key, current)
            return
        try:
            remaining = current.remaining_expiry_seconds()
        except Exception:
            remaining = 0.0
        if remaining > 0.0:
            try:
                _arm_registered_owner_expiry(
                    key=key,
                    owner=current,
                    delay_seconds=_bounded_expiry_recheck(remaining),
                    expected_arm_token=arm_token,
                )
            except Exception:
                _fail_closed_or_rearm_revocation(
                    key=key,
                    owner=current,
                )
            return
        try:
            current.revoke()
        except Exception:
            _rearm_revocation_retry(
                key=key,
                owner=current,
                expected_arm_token=arm_token,
            )
            return
        _pop_exact_registry_owner(key, current)


def _arm_registered_owner_expiry(
    *,
    key: tuple[Path, str, str],
    owner: _LiveComputerChallengeOwner,
    delay_seconds: float,
    expected_arm_token: object | None,
) -> None:
    if type(delay_seconds) is not float or delay_seconds < 0.0:
        raise RuntimeError("live computer challenge expiry is unavailable.")
    arm_token = object()
    timer = Timer(
        delay_seconds,
        _expire_registered_owner,
        args=(key, owner.identity, owner.registration_token, arm_token),
    )
    timer.daemon = True
    owner.replace_expiry_arm(
        expected_arm_token=expected_arm_token,
        timer=timer,
        arm_token=arm_token,
    )
    try:
        timer.start()
    except Exception:
        owner.detach_expiry_arm(arm_token)
        raise


def _bounded_expiry_recheck(remaining_seconds: float) -> float:
    if type(remaining_seconds) is not float or remaining_seconds < 0.0:
        raise RuntimeError("live computer challenge expiry is unavailable.")
    return min(remaining_seconds, _MAX_EXPIRY_RECHECK_SECONDS)


def _fail_closed_or_rearm_revocation(
    *,
    key: tuple[Path, str, str],
    owner: _LiveComputerChallengeOwner,
) -> None:
    try:
        owner.revoke()
    except Exception:
        _rearm_revocation_retry(
            key=key,
            owner=owner,
            expected_arm_token=owner.current_expiry_arm_token(),
        )
        return
    _pop_exact_registry_owner(key, owner)


def _rearm_revocation_retry(
    *,
    key: tuple[Path, str, str],
    owner: _LiveComputerChallengeOwner,
    expected_arm_token: object | None,
) -> None:
    try:
        _arm_registered_owner_expiry(
            key=key,
            owner=owner,
            delay_seconds=_REVOCATION_RETRY_SECONDS,
            expected_arm_token=expected_arm_token,
        )
    except Exception:
        # The owner remains explicitly nonclaimable in revocation_pending.
        # Later exact reconciliation/replacement may retry destructive cleanup.
        return


def _pop_exact_registry_owner(
    key: tuple[Path, str, str],
    owner: _LiveComputerChallengeOwner,
) -> None:
    with _REGISTRY_LOCK:
        if _REGISTRY.get(key) is owner:
            _REGISTRY.pop(key, None)


def _transition_gate(
    key: tuple[Path, str, str],
) -> _LiveComputerChallengeTransitionGate:
    with _REGISTRY_LOCK:
        gate = _TRANSITION_GATES.get(key)
        if gate is None:
            gate = _LiveComputerChallengeTransitionGate()
            _TRANSITION_GATES[key] = gate
        return gate


def _durable_active_identity(
    key: tuple[Path, str, str], *, storage_provider=None, expected_history=None
) -> tuple[str, str] | None:
    home, authority_scope, physical_resource_lock_id = key
    with conversation_storage_scope(home, storage_provider) as provider, ExitStack() as resources:
        if expected_history is not None and initial_preparation_provider_original(provider):
            owner = resources.enter_context(
                provider.phase_session(
                    readonly=True,
                    expected_history=expected_history,
                )
            )
            session, _ = resources.enter_context(owner.admitted_read())
        else:
            session = resources.enter_context(provider.session(readonly=True))
            resources.enter_context(session.read_snapshot())
        if expected_history is not None:
            session.history.require_current(expected_history)
        return session.sequential_challenges.active_identity_for_tuple(
            authority_scope=authority_scope,
            physical_resource_lock_id=physical_resource_lock_id,
        )


def _key(
    *,
    app_home: Path,
    authority_scope: str,
    physical_resource_lock_id: str,
) -> tuple[Path, str, str]:
    return (
        resolve_home(app_home),
        _text("authority_scope", authority_scope),
        _physical_resource_lock_id(physical_resource_lock_id),
    )


def _profile(value: Any) -> str:
    if value not in _PROFILES:
        raise ValueError("live computer challenge profile is invalid.")
    return value


def _text(field_name: str, value: Any) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or len(value.encode("utf-8")) > 8_192
    ):
        raise ValueError(f"live computer challenge {field_name} is invalid.")
    return value


def _physical_resource_lock_id(value: Any) -> str:
    exact = _text("physical_resource_lock_id", value)
    if (
        len(exact) != 71
        or not exact.startswith("sha256:")
        or any(character not in "0123456789abcdef" for character in exact[7:])
    ):
        raise ValueError("live computer challenge physical_resource_lock_id is invalid.")
    return exact


def _timestamp(field_name: str, value: Any) -> datetime:
    exact = _text(field_name, value)
    try:
        parsed = datetime.strptime(exact, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        raise ValueError(f"live computer challenge {field_name} is invalid.") from None
    if parsed.strftime("%Y-%m-%dT%H:%M:%SZ") != exact:
        raise ValueError(f"live computer challenge {field_name} is invalid.")
    return parsed


def _read_utc_clock(clock: Callable[[], datetime]) -> datetime:
    try:
        value = clock()
    except Exception:
        raise RuntimeError("live computer challenge UTC clock is unavailable.") from None
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise RuntimeError("live computer challenge UTC clock is unavailable.")
    return value.astimezone(UTC)


def _canonical_uuid(value: Any) -> str:
    if type(value) is not str:
        raise ValueError("live computer challenge id is invalid.")
    try:
        parsed = UUID(value)
    except ValueError:
        raise ValueError("live computer challenge id is invalid.") from None
    if parsed.variant != RFC_4122 or str(parsed) != value:
        raise ValueError("live computer challenge id is invalid.")
    return value


def _require_registry_process() -> None:
    if os.getpid() != _REGISTRY_PID:
        raise RuntimeError("live computer challenge owner registry changed process.")


__all__: tuple[str, ...] = ()
