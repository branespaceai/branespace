"""Job-specific tool-decision keys derived from an existing live page presenter.

Children use separate keys and are absent from the ordinary presenter registry.
They cannot authorize computer, launch, browser-binding, or generic decisions.
Unavailable parent verification denies use. Parent retirement, expiry, or
changed provenance destroys its children.
"""

from __future__ import annotations

import hmac
from dataclasses import dataclass, field

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

from .dtos import (
    WebShellPresenterSession,
    WebShellPresenterSessionBinding,
    _encode_base64url_32,
    _format_timestamp,
    _timestamp,
    _uuid,
)
from .session_records import notify_retirement
from .tool_operation_proof import MAX_TOOL_OPERATION_PRESENTER_DECISIONS

MAX_TOOL_OPERATION_PRESENTER_SESSIONS = 32
MAX_ISSUED_TOOL_OPERATION_PRESENTER_SESSIONS = 4096
TOOL_OPERATION_SESSION_SCHEMA_ID = "agent.run.web_shell_tool_operation_session.v1"
TOOL_OPERATION_SESSION_KEY_PROTOCOL = "agent.run.web_shell_tool_operation_session_key.v1"


class WebShellPresenterVerificationUnavailableError(RuntimeError):
    """The exact retained session has no currently verified authority."""


@dataclass(slots=True, repr=False)
class _ToolPresenter:
    job_id: str
    parent: WebShellPresenterSessionBinding
    binding: WebShellPresenterSessionBinding
    key: bytearray
    deadline: float
    last_monotonic: float
    used_nonces: set[str] = field(default_factory=set)
    retirement_listeners: set = field(default_factory=set)

    def wipe(self):
        for index in range(len(self.key)):
            self.key[index] = 0
        self.key.clear()
        self.used_nonces.clear()
        notify_retirement(self.retirement_listeners)


class _ToolOperationPresenterSessions:
    """Private subordinate custody; all access uses the parent's non-reentrant lock."""

    def __init__(self, owner):
        self._owner = owner
        self._records: dict[str, _ToolPresenter] = {}
        self._issued: set[str] = set()

    def issue(self, *, parent, job_id, expires_at, expected_presenter_session_id=None):
        if type(parent) is not WebShellPresenterSessionBinding:
            raise _unavailable()
        job_id = _uuid("job_id", job_id)
        requested_expiry = _timestamp("expires_at", expires_at)
        if expected_presenter_session_id is not None:
            _uuid("presenter_session_id", expected_presenter_session_id)
        owner = self._owner
        with owner._lock:
            monotonic = owner._monotonic_snapshot()
            now = owner._utc_snapshot()
            for identity, record in tuple(self._records.items()):
                self._active_locked(identity, record.job_id, now, preliminary=True)
            if not self._parent_current_locked(parent, now):
                raise _unavailable()
            existing = [record for record in self._records.values() if record.job_id == job_id]
            if (
                len(existing) > 1
                or (existing[0].binding.presenter_session_id if existing else None)
                != expected_presenter_session_id
                or len(self._records) - len(existing) >= MAX_TOOL_OPERATION_PRESENTER_SESSIONS
                or len(self._issued) >= MAX_ISSUED_TOOL_OPERATION_PRESENTER_SESSIONS
            ):
                raise _unavailable()
            expiry = min(requested_expiry, _timestamp("expires_at", parent.expires_at))
            if expiry <= now:
                raise _unavailable()
            identity, _, issued_at, _ = owner._allocate_session_material(now)
            deadline = monotonic + (expiry - now).total_seconds()
            binding = WebShellPresenterSessionBinding(
                presenter_session_id=identity,
                shell_origin=parent.shell_origin,
                actor_id=parent.actor_id,
                authority_scope=parent.authority_scope,
                host_generation_id=parent.host_generation_id,
                issued_at=issued_at,
                expires_at=_format_timestamp(expiry),
                browser_binding_id=parent.browser_binding_id,
                page_instance_id=parent.page_instance_id,
            )
            metadata = _public_metadata(job_id, parent, binding)
            info = (TOOL_OPERATION_SESSION_KEY_PROTOCOL + "\0").encode(
                "ascii"
            ) + canonical_json_bytes(metadata)
            # One block of HKDF-Expand with the existing uniform parent key.
            # The public descriptor alone is never a credential.
            key = hmac.digest(
                bytes(owner._sessions[parent.presenter_session_id].key), info + b"\x01", "sha256"
            )
            session = WebShellPresenterSession(
                presenter_session_id=identity,
                presenter_session_key=_encode_base64url_32("presenter_session_key", key),
                shell_origin=binding.shell_origin,
                actor_id=binding.actor_id,
                authority_scope=binding.authority_scope,
                issued_at=binding.issued_at,
                expires_at=binding.expires_at,
            )
            record = _ToolPresenter(job_id, parent, binding, bytearray(key), deadline, monotonic)
            # Publish only after every bounded value has been validated. Rotation
            # retires the old child without changing its parent or sibling Jobs.
            for previous in existing:
                self._retire_locked(previous.binding.presenter_session_id)
            self._records[identity] = record
            self._issued.add(identity)
            return session

    def resolve(self, *, job_id, presenter_session_id, for_review=False, preliminary=False):
        job_id = _uuid("job_id", job_id)
        identity = _uuid("presenter_session_id", presenter_session_id)
        with self._owner._lock:
            record = self._active_locked(
                identity,
                job_id,
                self._owner._utc_snapshot(),
                for_review=for_review,
                preliminary=preliminary and not for_review,
            )
            return None if record is None else record.binding

    def public_metadata(self, *, job_id, presenter_session_id):
        job_id = _uuid("job_id", job_id)
        identity = _uuid("presenter_session_id", presenter_session_id)
        with self._owner._lock:
            record = self._active_locked(
                identity, job_id, self._owner._utc_snapshot(), preliminary=True
            )
            return (
                None if record is None else _public_metadata(job_id, record.parent, record.binding)
            )

    def retire(self, *, job_id, presenter_session_id):
        job_id = _uuid("job_id", job_id)
        identity = _uuid("presenter_session_id", presenter_session_id)
        with self._owner._lock:
            record = self._records.get(identity)
            if record is None or record.job_id != job_id:
                return False
            self._retire_locked(identity)
            return True

    def run_while_active(self, *, job_id, binding, operation, for_review=False, preliminary=False):
        if type(binding) is not WebShellPresenterSessionBinding or not callable(operation):
            raise _unavailable()
        job_id = _uuid("job_id", job_id)
        with self._owner._lock:
            record = self._active_locked(
                binding.presenter_session_id,
                job_id,
                self._owner._utc_snapshot(),
                for_review=for_review,
                preliminary=preliminary and not for_review,
            )
            if record is None or record.binding != binding:
                raise _unavailable()
            return operation()

    def _parent_current_locked(self, parent, now, *, preliminary=False, storage_session=None):
        owner = self._owner
        record = owner._live_record(parent.presenter_session_id, now=now)
        return (
            record is not None
            and record.binding == parent
            and _timestamp("issued_at", parent.issued_at) <= now
            and owner._presenter_authority_is_active(
                parent,
                preliminary=preliminary,
                **({} if storage_session is None else {"storage_session": storage_session}),
            )
        )

    def _active_locked(
        self, identity, job_id, now, *, for_review=False, preliminary=False, storage_session=None
    ):
        record = self._records.get(identity)
        if record is None or record.job_id != job_id:
            return None
        monotonic = self._owner._monotonic_snapshot()
        if (
            not _timestamp("issued_at", record.binding.issued_at)
            <= now
            < _timestamp("expires_at", record.binding.expires_at)
            or not record.last_monotonic <= monotonic < record.deadline
        ):
            self._retire_locked(identity)
            return None
        record.last_monotonic = monotonic
        if not self._parent_current_locked(
            record.parent,
            now,
            preliminary=preliminary,
            **({} if storage_session is None else {"storage_session": storage_session}),
        ):
            # A failed binding read denies this use without proving retirement.
            # Keep the original deadline and nonces; never follow a new parent.
            parent = self._owner._sessions.get(record.parent.presenter_session_id)
            if parent is None or parent.binding != record.parent:
                self._retire_locked(identity)
            elif for_review:
                raise WebShellPresenterVerificationUnavailableError(
                    "tool_operation_presenter_verification_unavailable"
                )
            return None
        return record

    def _apply_locked(
        self, *, proof, approval, host_generation_id, approval_cas, now, storage_session=None
    ):
        """Called only under the parent lock; CAS must not reenter this registry."""
        record = self._active_locked(
            proof.payload["presenter_session_id"],
            approval.payload["job_id"],
            now,
            **({} if storage_session is None else {"storage_session": storage_session}),
        )
        if (
            record is None
            or host_generation_id != record.binding.host_generation_id
            or proof.payload["presenter_nonce"] in record.used_nonces
            or len(record.used_nonces) >= MAX_TOOL_OPERATION_PRESENTER_DECISIONS
        ):
            raise _rejected()
        timestamp = _format_timestamp(now)
        try:
            replacement = proof.decision_record(
                approval=approval, binding=record.binding, now=timestamp
            )
        except ValueError, TypeError:
            raise _rejected() from None
        computed = hmac.digest(bytes(record.key), proof.mac_preimage(), "sha256")
        supplied = bytes.fromhex(proof.payload["mac"].removeprefix("hmac-sha256:"))
        if not hmac.compare_digest(computed, supplied):
            raise _rejected()
        record.used_nonces.add(proof.payload["presenter_nonce"])
        return approval_cas(approval, replacement, timestamp)

    def _retire_locked(self, identity):
        record = self._records.pop(identity, None)
        if record is not None:
            record.wipe()

    def _close_locked(self):
        for record in self._records.values():
            record.wipe()
        self._records.clear()
        self._issued.clear()


def _public_metadata(job_id, parent, binding):
    value = {
        "schema_id": TOOL_OPERATION_SESSION_SCHEMA_ID,
        "schema_version": 1,
        "job_id": job_id,
        "parent_presenter_session_id": parent.presenter_session_id,
        **{
            name: getattr(binding, name)
            for name in (
                "presenter_session_id",
                "shell_origin",
                "actor_id",
                "authority_scope",
                "host_generation_id",
                "issued_at",
                "expires_at",
            )
        },
    }
    if len(canonical_json_bytes(value)) > 16_384:
        raise _unavailable()
    return value


def _unavailable():
    # Registry owns the established error identities. Lazy imports avoid a
    # module cycle; these functions run only after its class is initialized.
    from .registry import WebShellPresenterUnavailableError

    return WebShellPresenterUnavailableError("Tool operation presenter is unavailable.")


def _rejected():
    from .registry import WebShellPresenterProofRejectedError

    return WebShellPresenterProofRejectedError("Tool operation presenter proof is unavailable.")


_DECISION_METHODS = tuple(
    (name, vars(_ToolOperationPresenterSessions)[name])
    for name in (
        "resolve",
        "_parent_current_locked",
        "_active_locked",
        "_apply_locked",
        "_retire_locked",
    )
)
