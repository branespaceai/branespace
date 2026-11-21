"""Generation-bound in-memory Web Shell presenter handoff and sessions."""

from __future__ import annotations

import hmac
import math
import secrets
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import NoReturn
from uuid import uuid4

from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval

from .dtos import (
    WEB_SHELL_PRESENTER_HANDOFF_BYTES,
    WEB_SHELL_PRESENTER_SESSION_KEY_BYTES,
    WebShellBindingPresenterSession,
    WebShellPresenterBootstrap,
    WebShellPresenterProof,
    WebShellPresenterProofTarget,
    WebShellPresenterSession,
    WebShellPresenterSessionBinding,
    WebShellPresenterValidationError,
    _authority_scope,
    _canonical_base64url_32,
    _decode_canonical_base64url_32,
    _encode_base64url_32,
    _format_timestamp,
    _shell_origin,
    _text,
    _timestamp,
    _uuid,
)
from .oauth_proof import apply_oauth_proof
from .recipient_proof import apply_recipient_proof
from .resolution import resolve_binding
from .session_records import _PresenterHandoff, _PresenterSessionRecord
from .tool_operation_proof import (
    MAX_TOOL_OPERATION_PRESENTER_DECISIONS,
    ToolOperationPresenterProof,
)
from .tool_operation_sessions import _ToolOperationPresenterSessions

WEB_SHELL_PRESENTER_HANDOFF_TTL_SECONDS = 300
WEB_SHELL_PRESENTER_SESSION_TTL_SECONDS = 28_800
MAX_ACTIVE_WEB_SHELL_PRESENTER_HANDOFFS = 16


class WebShellPresenterUnavailableError(RuntimeError):
    """Raised without presenter material when bootstrap/session work is unavailable."""


class WebShellPresenterProofRejectedError(RuntimeError):
    """Raised without presenter material when an exact proof cannot be established."""


class InMemoryWebShellPresenterRegistry:
    """Own one launch handoff and exact presenter sessions for one host generation."""

    __slots__ = (
        "_actor_id",
        "_binding_authority_validator",
        "_binding_observation_validator",
        "_binding_snapshot_validator",
        "_closed",
        "_handoffs",
        "_initial_handoff_code",
        "_host_generation_id",
        "_lock",
        "_monotonic_now",
        "_new_uuid",
        "_random_bytes",
        "_sessions",
        "_successors",
        "_tool_presenters",
        "_shell_origin",
        "_authority_scope",
        "_utc_now",
    )

    def subscribe_retirement(self, presenter_session_id, callback):
        """Wake a live owner on custody loss; this grants no read or proof authority."""
        with self._lock:
            record = self._sessions.get(presenter_session_id)
            child = self._tool_presenters._records.get(presenter_session_id)
            records = [record] if record is not None else []
            if child is not None:
                records.append(child)
                parent = self._sessions.get(child.parent.presenter_session_id)
                if parent is not None:
                    records.append(parent)
            for record in records:
                record.retirement_listeners.add(callback)
            if not records or self._closed:
                callback()

        def remove():
            with self._lock:
                for record in records:
                    record.retirement_listeners.discard(callback)
        return remove

    def __init__(
        self,
        *,
        host_generation_id: str,
        shell_origin: str,
        actor_id: str,
        authority_scope: str,
        handoff_code: str | None = None,
        create_initial_handoff: bool = True,
        monotonic_now: Callable[[], float] = time.monotonic,
        utc_now: Callable[[], datetime] | None = None,
        random_bytes: Callable[[int], bytes] = secrets.token_bytes,
        new_uuid: Callable[[], str] | None = None,
        binding_authority_validator: Callable[[str], bool] | None = None,
        binding_observation_validator: Callable[[str], bool] | None = None,
        binding_snapshot_validator: Callable[[str, object], bool] | None = None,
    ) -> None:
        self._host_generation_id = _uuid("host_generation_id", host_generation_id)
        self._shell_origin = _shell_origin(shell_origin)
        self._actor_id = _text("actor_id", actor_id)
        self._authority_scope = _authority_scope(authority_scope)
        if not callable(monotonic_now) or not callable(random_bytes):
            raise WebShellPresenterValidationError("presenter clocks and entropy must be callable.")
        self._monotonic_now = monotonic_now
        self._utc_now = _default_utc_now if utc_now is None else utc_now
        self._random_bytes = random_bytes
        self._new_uuid = (lambda: str(uuid4())) if new_uuid is None else new_uuid
        if not callable(self._utc_now) or not callable(self._new_uuid):
            raise WebShellPresenterValidationError(
                "presenter clocks and identity must be callable."
            )
        if binding_authority_validator is not None and not callable(binding_authority_validator):
            raise WebShellPresenterValidationError("binding authority validator must be callable.")
        self._binding_authority_validator = binding_authority_validator
        if binding_observation_validator is not None and not callable(binding_observation_validator):
            raise WebShellPresenterValidationError("binding observation validator must be callable.")
        self._binding_observation_validator = binding_observation_validator
        if binding_snapshot_validator is not None and not callable(binding_snapshot_validator):
            raise WebShellPresenterValidationError("binding snapshot validator must be callable.")
        self._binding_snapshot_validator = binding_snapshot_validator
        if type(create_initial_handoff) is not bool or (
            not create_initial_handoff and handoff_code is not None
        ):
            raise WebShellPresenterValidationError(
                "initial presenter handoff configuration is invalid."
            )
        code = (
            (
                generate_web_shell_presenter_handoff_code(random_bytes=random_bytes)
                if handoff_code is None
                else _canonical_base64url_32("handoff_code", handoff_code)
            )
            if create_initial_handoff
            else None
        )
        self._initial_handoff_code = code
        self._handoffs: dict[str, _PresenterHandoff] = {}
        if code is not None:
            handoff_started_at = self._monotonic_snapshot()
            self._handoffs[code] = _PresenterHandoff(
                code=bytearray(_decode_canonical_base64url_32("handoff_code", code)),
                expires_at=(handoff_started_at + WEB_SHELL_PRESENTER_HANDOFF_TTL_SECONDS),
            )
        self._closed = False
        self._sessions: dict[str, _PresenterSessionRecord] = {}
        self._successors: dict[str, str] = {}
        self._lock = threading.Lock()
        self._tool_presenters = _ToolOperationPresenterSessions(self)

    @property
    def handoff_code(self) -> str:
        with self._lock:
            if self._initial_handoff_code is None:
                raise WebShellPresenterUnavailableError(
                    "Web Shell presenter handoff is unavailable."
                )
            handoff = self._handoffs.get(self._initial_handoff_code)
            if self._closed or handoff is None or handoff.consumed or len(handoff.code) != 32:
                raise WebShellPresenterUnavailableError(
                    "Web Shell presenter handoff is unavailable."
                )
            if self._monotonic_snapshot() >= handoff.expires_at:
                handoff.wipe()
                raise WebShellPresenterUnavailableError(
                    "Web Shell presenter handoff is unavailable."
                )
            return _encode_base64url_32("handoff_code", bytes(handoff.code))

    def issue_handoff(self) -> str:
        with self._lock:
            if self._closed:
                raise _unavailable()
            now = self._monotonic_snapshot()
            self._purge_handoffs_locked(now)
            if len(self._handoffs) >= MAX_ACTIVE_WEB_SHELL_PRESENTER_HANDOFFS:
                raise _unavailable()
            for _attempt in range(4):
                code = generate_web_shell_presenter_handoff_code(random_bytes=self._random_bytes)
                if code not in self._handoffs:
                    self._handoffs[code] = _PresenterHandoff(
                        code=bytearray(_decode_canonical_base64url_32("handoff_code", code)),
                        expires_at=now + WEB_SHELL_PRESENTER_HANDOFF_TTL_SECONDS,
                    )
                    return code
            raise _unavailable()

    def revoke_handoff(self, handoff_code: str) -> None:
        try:
            exact = _canonical_base64url_32("handoff_code", handoff_code)
        except WebShellPresenterValidationError:
            return
        with self._lock:
            handoff = self._handoffs.pop(exact, None)
            if handoff is not None:
                handoff.wipe()

    def redeem(
        self,
        *,
        bootstrap: WebShellPresenterBootstrap,
        shell_origin: str,
        actor_id: str,
        authority_scope: str,
        host_generation_id: str,
    ) -> WebShellPresenterSession:
        """Atomically consume the separate handoff and create one memory-only session."""

        exact_bootstrap = _revalidate_bootstrap(bootstrap)
        exact_origin = _shell_origin(shell_origin)
        exact_actor = _text("actor_id", actor_id)
        exact_scope = _authority_scope(authority_scope)
        exact_generation = _uuid("host_generation_id", host_generation_id)
        candidate = _decode_canonical_base64url_32(
            "handoff_code",
            exact_bootstrap.handoff_code,
        )

        with self._lock:
            if self._closed:
                raise _unavailable()
            if (
                exact_origin != self._shell_origin
                or exact_actor != self._actor_id
                or exact_scope != self._authority_scope
                or exact_generation != self._host_generation_id
            ):
                raise _unavailable()
            handoff = self._handoffs.get(exact_bootstrap.handoff_code)
            if handoff is None or handoff.consumed or len(handoff.code) != 32:
                raise _unavailable()
            if not hmac.compare_digest(candidate, bytes(handoff.code)):
                raise _unavailable()
            if self._monotonic_snapshot() >= handoff.expires_at:
                raise _unavailable()

            session = self._issue_session_locked(issued=self._utc_snapshot())
            handoff.consumed = True
            handoff.wipe()
            return session

    def reissue_from_active_session(
        self,
        *,
        presenter_session_id: str,
        shell_origin: str,
        actor_id: str,
        authority_scope: str,
        host_generation_id: str,
    ) -> WebShellPresenterSession:
        """Rotate one already-proven live binding without extending its lifetime."""

        exact_session_id = _uuid("presenter_session_id", presenter_session_id)
        exact_origin = _shell_origin(shell_origin)
        exact_actor = _text("actor_id", actor_id)
        exact_scope = _authority_scope(authority_scope)
        exact_generation = _uuid("host_generation_id", host_generation_id)
        with self._lock:
            if self._binding_authority_validator is not None:
                raise _unavailable()
            now = self._utc_snapshot()
            source = self._active_record(exact_session_id, now=now)
            if source is None or not _binding_matches(
                source.binding,
                shell_origin=exact_origin,
                actor_id=exact_actor,
                authority_scope=exact_scope,
                host_generation_id=exact_generation,
            ):
                raise _unavailable()
            session = self._issue_session_locked(
                issued=_timestamp("issued_at", source.binding.issued_at),
                browser_binding_id=source.binding.browser_binding_id,
                page_instance_id=source.binding.page_instance_id,
            )
            retired = self._sessions.pop(exact_session_id, None)
            if retired is None:
                raise _unavailable()
            self._successors[exact_session_id] = session.presenter_session_id
            retired.wipe()
            return session

    def launch_session_is_active(
        self,
        *,
        presenter_session_id: str,
        shell_origin: str,
        actor_id: str,
        authority_scope: str,
        host_generation_id: str,
    ) -> bool:
        """Confirm a live launch presenter without exposing its HMAC key."""

        exact_session_id = _uuid("presenter_session_id", presenter_session_id)
        exact_origin = _shell_origin(shell_origin)
        exact_actor = _text("actor_id", actor_id)
        exact_scope = _authority_scope(authority_scope)
        exact_generation = _uuid("host_generation_id", host_generation_id)
        with self._lock:
            record = self._active_record(exact_session_id, now=self._utc_snapshot())
            return bool(
                record is not None
                and record.binding.browser_binding_id is None
                and _binding_matches(
                    record.binding,
                    shell_origin=exact_origin,
                    actor_id=exact_actor,
                    authority_scope=exact_scope,
                    host_generation_id=exact_generation,
                )
            )

    def apply_launch_registration_proof[T](
        self,
        *,
        presenter_session_id: str,
        signing_input: bytes,
        launch_presenter_mac: str,
        durable_commit: Callable[[], T],
    ) -> T:
        """Verify launch possession and serialize its one durable registration."""

        exact_session_id = _uuid("presenter_session_id", presenter_session_id)
        if type(signing_input) is not bytes or not signing_input:
            raise WebShellPresenterValidationError("registration signing input is invalid.")
        if (
            type(launch_presenter_mac) is not str
            or not launch_presenter_mac.startswith("hmac-sha256:")
            or len(launch_presenter_mac) != 76
        ):
            raise _proof_rejected()
        try:
            supplied = bytes.fromhex(launch_presenter_mac.removeprefix("hmac-sha256:"))
        except ValueError:
            raise _proof_rejected() from None
        if not callable(durable_commit):
            raise WebShellPresenterValidationError("durable_commit must be callable.")
        with plugin_runtime_callback_gate(), self._lock:
            record = self._active_record(exact_session_id, now=self._utc_snapshot())
            if record is None or record.binding.browser_binding_id is not None:
                raise _proof_rejected()
            computed = hmac.digest(bytes(record.key), signing_input, "sha256")
            if not hmac.compare_digest(computed, supplied):
                raise _proof_rejected()
            result = durable_commit()
            retired = self._sessions.pop(exact_session_id)
            retired.wipe()
            return result

    def issue_binding_session(
        self,
        *,
        binding_id: str,
        page_instance_id: str,
    ) -> WebShellBindingPresenterSession:
        """Issue one page-local presenter with immutable durable-binding provenance."""

        exact_binding_id = _uuid("binding_id", binding_id)
        exact_page_id = _uuid("page_instance_id", page_instance_id)
        with self._lock:
            if self._closed or not self._binding_is_active(exact_binding_id):
                raise _unavailable()
            now = self._utc_snapshot()
            # Closed or crashed pages cannot reliably release credentials.
            # Bound retention by expiry and coordinator issuance rate, never by
            # an admission count that abandoned pages can exhaust. Validate the
            # issuing binding once; other live pages are checked on their use.
            superseded = []
            for session_id, record in tuple(self._sessions.items()):
                if now >= record.expires_at:
                    self._sessions.pop(session_id)
                    record.wipe()
                elif (
                    record.binding.browser_binding_id == exact_binding_id
                    and record.binding.page_instance_id == exact_page_id
                ):
                    superseded.append(record)
            session_id, session_key, issued_at, expires_at = self._allocate_session_material(now)
            binding = WebShellPresenterSessionBinding(
                presenter_session_id=session_id,
                shell_origin=self._shell_origin,
                actor_id=self._actor_id,
                authority_scope=self._authority_scope,
                host_generation_id=self._host_generation_id,
                issued_at=issued_at,
                expires_at=expires_at,
                browser_binding_id=exact_binding_id,
                page_instance_id=exact_page_id,
            )
            self._sessions[session_id] = _PresenterSessionRecord(
                binding=binding,
                key=bytearray(session_key),
                expires_at=_timestamp("expires_at", expires_at),
            )
            for record in superseded:
                retired = self._sessions.pop(record.binding.presenter_session_id, None)
                if retired is not None:
                    retired.wipe()
            return WebShellBindingPresenterSession(
                presenter_session_id=session_id,
                presenter_session_key=f"hmac-sha256:{session_key.hex()}",
                binding_id=exact_binding_id,
                page_instance_id=exact_page_id,
                shell_origin=self._shell_origin,
                actor_id=self._actor_id,
                authority_scope=self._authority_scope,
                issued_at=issued_at,
                expires_at=expires_at,
            )

    def retire_binding(self, *, binding_id: str) -> int:
        exact_binding_id = _uuid("binding_id", binding_id)
        with self._lock:
            retired = 0
            for session_id, record in tuple(self._sessions.items()):
                if record.binding.browser_binding_id != exact_binding_id:
                    continue
                self._sessions.pop(session_id)
                record.wipe()
                retired += 1
            for source, successor in tuple(self._successors.items()):
                if source not in self._sessions or successor not in self._sessions:
                    self._successors.pop(source, None)
            return retired

    def resolve_active_successor(
        self,
        *,
        presenter_session_id: str,
        shell_origin: str,
        actor_id: str,
        authority_scope: str,
        host_generation_id: str,
        minimum_remaining_seconds: int = 0,
        minimum_expires_at: str | None = None,
        preliminary: bool = False,
        storage_session=None,
    ) -> WebShellPresenterSessionBinding | None:
        """Resolve an exact active session or its authenticated rotation successor."""

        exact_session_id = _uuid("presenter_session_id", presenter_session_id)
        exact_origin = _shell_origin(shell_origin)
        exact_actor = _text("actor_id", actor_id)
        exact_scope = _authority_scope(authority_scope)
        exact_generation = _uuid("host_generation_id", host_generation_id)
        if (
            type(minimum_remaining_seconds) is not int
            or not 0 <= minimum_remaining_seconds <= WEB_SHELL_PRESENTER_SESSION_TTL_SECONDS
        ):
            raise WebShellPresenterValidationError("minimum_remaining_seconds is invalid.")
        absolute_minimum_expiry = (
            None
            if minimum_expires_at is None
            else _timestamp("minimum_expires_at", minimum_expires_at)
        )
        return resolve_binding(
            self, presenter_session_id=exact_session_id, shell_origin=exact_origin,
            actor_id=exact_actor, authority_scope=exact_scope, host_generation_id=exact_generation,
            preliminary=preliminary, minimum_expiry=absolute_minimum_expiry,
            minimum_remaining_seconds=minimum_remaining_seconds, follow_successors=True,
            storage_session=storage_session,
        )

    def resolve_session(
        self,
        *,
        presenter_session_id: str,
        shell_origin: str,
        actor_id: str,
        authority_scope: str,
        host_generation_id: str,
        minimum_expires_at: str | None = None,
        preliminary: bool = False,
        storage_session=None,
    ) -> WebShellPresenterSessionBinding | None:
        """Resolve one exact non-secret binding; never list, recover, or return its key."""

        exact_session_id = _uuid("presenter_session_id", presenter_session_id)
        exact_origin = _shell_origin(shell_origin)
        exact_actor = _text("actor_id", actor_id)
        exact_scope = _authority_scope(authority_scope)
        exact_generation = _uuid("host_generation_id", host_generation_id)
        minimum_expiry = (
            None
            if minimum_expires_at is None
            else _timestamp("minimum_expires_at", minimum_expires_at)
        )
        return resolve_binding(
            self, presenter_session_id=exact_session_id, shell_origin=exact_origin,
            actor_id=exact_actor, authority_scope=exact_scope, host_generation_id=exact_generation,
            preliminary=preliminary, minimum_expiry=minimum_expiry,
            storage_session=storage_session,
        )

    def apply_verified_proof[T](
        self,
        *,
        proof: WebShellPresenterProof,
        target: WebShellPresenterProofTarget,
        host_generation_id: str,
        approval_cas: Callable[[], T],
    ) -> T:
        """Verify one proof and run its nonce-consuming approval CAS under the same lock.

        The callback is deliberately coupled to verification: it must perform
        only the bounded durable approval CAS and strict readback. It must not
        execute a Run or computer operation, call back into this registry, or
        retain the session key. A callback exception propagates so its caller
        can classify possible CAS/readback uncertainty without retrying.

        Reserve the runtime lane first: currentness may already own that lane
        and SQLite's writer while reading this registry. Keep this lock through
        the callback's commit and strict readback; ordinary reads stay ungated.
        """

        exact_proof = _revalidate_proof(proof)
        exact_target = _revalidate_target(target)
        exact_generation = _uuid("host_generation_id", host_generation_id)
        if not callable(approval_cas):
            raise WebShellPresenterValidationError("approval_cas must be callable.")
        with plugin_runtime_callback_gate(), self._lock:
            now = self._utc_snapshot()
            record = self._live_record(exact_proof.presenter_session_id, now=now)
            if record is None or exact_generation != self._host_generation_id:
                raise _proof_rejected()
            binding = record.binding
            if not self._presenter_authority_is_active(binding) or not _proof_matches_target(
                exact_proof, exact_target, binding=binding
            ):
                raise _proof_rejected()
            if not _proof_time_is_valid(
                proof=exact_proof,
                target=exact_target,
                binding=binding,
                now=now,
            ):
                raise _proof_rejected()
            computed = hmac.digest(
                bytes(record.key),
                canonical_json_bytes(exact_proof.unsigned_payload()),
                "sha256",
            )
            supplied = bytes.fromhex(exact_proof.mac.removeprefix("hmac-sha256:"))
            if not hmac.compare_digest(computed, supplied):
                raise _proof_rejected()
            return approval_cas()

    def issue_tool_operation_session(
        self,
        *,
        parent: WebShellPresenterSessionBinding,
        job_id: str,
        expires_at: str,
        expected_presenter_session_id: str | None = None,
    ) -> WebShellPresenterSession:
        """Explicitly create or rotate a separate Job/page-affine tool-only key."""
        return self._tool_presenters.issue(
            parent=parent,
            job_id=job_id,
            expires_at=expires_at,
            expected_presenter_session_id=expected_presenter_session_id,
        )

    def resolve_tool_operation_session(
        self,
        *,
        job_id: str,
        presenter_session_id: str,
        for_review: bool = False,
        preliminary: bool = False,
    ) -> WebShellPresenterSessionBinding | None:
        return self._tool_presenters.resolve(
            job_id=job_id, presenter_session_id=presenter_session_id, for_review=for_review,
            preliminary=preliminary,
        )

    def retire_tool_operation_session(self, *, job_id: str, presenter_session_id: str) -> bool:
        return self._tool_presenters.retire(
            job_id=job_id, presenter_session_id=presenter_session_id
        )

    def run_while_tool_operation_session_active(
        self, *, job_id, binding, operation, for_review=False, preliminary=False
    ):
        """Serialize bounded host journal admission with presenter retirement.

        The operation may perform durable admission checks, never dispatch an
        external effect, wait for user input, or reenter this registry.
        Journal callers reserve the runtime callback lane before this method.
        """
        return self._tool_presenters.run_while_active(
            job_id=job_id, binding=binding, operation=operation, for_review=for_review,
            preliminary=preliminary,
        )

    def describe_tool_operation_session(self, *, job_id: str, presenter_session_id: str):
        """Public derivation metadata only; reading it cannot supply a signing key."""
        return self._tool_presenters.public_metadata(
            job_id=job_id, presenter_session_id=presenter_session_id
        )

    def _observed_tool_decision(self, *, proof, approval, host_generation_id, decision_writer):
        """A job's local presenter holds its normal lock through the writer and confirmation."""
        with plugin_runtime_callback_gate(), self._lock:
            def resolve(storage):
                child = self._tool_presenters._active_locked(
                    proof.payload["presenter_session_id"], approval.payload["job_id"],
                    self._utc_snapshot(), for_review=True, storage_session=storage,
                )
                return None if child is None else child.binding

            with decision_writer(resolve) as (storage, cas):
                try:
                    exact = ToolOperationPresenterProof(proof.payload)
                    target = ToolOperationApproval(approval.payload)
                    generation = _uuid("host_generation_id", host_generation_id)
                except ValueError, TypeError:
                    raise _proof_rejected() from None
                return self._tool_presenters._apply_locked(
                    proof=exact, approval=target, host_generation_id=generation, approval_cas=cas,
                    now=self._utc_snapshot(), storage_session=storage,
                )

    def apply_verified_tool_operation_proof[T](
        self,
        *,
        proof: ToolOperationPresenterProof,
        approval: ToolOperationApproval,
        host_generation_id: str,
        approval_cas: Callable[[ToolOperationApproval, ToolOperationApproval, str], T],
    ) -> T:
        """Consume a verified nonce before the bounded durable decision CAS.

        The callback may only CAS/read back the approval, never dispatch an
        effect or reenter this registry. Exceptions preserve nonce consumption:
        uncertain persistence is inspected, never retried with the same proof.
        """
        if (
            type(proof) is not ToolOperationPresenterProof
            or type(approval) is not ToolOperationApproval
            or not callable(approval_cas)
        ):
            raise _proof_rejected()
        try:
            exact = ToolOperationPresenterProof(proof.payload)
            target = ToolOperationApproval(approval.payload)
            generation = _uuid("host_generation_id", host_generation_id)
        except ValueError, TypeError:
            raise _proof_rejected() from None
        with plugin_runtime_callback_gate(), self._lock:
            now = self._utc_snapshot()
            if exact.payload["presenter_session_id"] in self._tool_presenters._issued:
                return self._tool_presenters._apply_locked(
                    proof=exact,
                    approval=target,
                    host_generation_id=generation,
                    approval_cas=approval_cas,
                    now=now,
                )
            record = self._live_record(exact.payload["presenter_session_id"], now=now)
            if (
                record is None
                or generation != self._host_generation_id
                or not self._presenter_authority_is_active(record.binding)
                or exact.payload["presenter_nonce"] in record.used_tool_nonces
                or len(record.used_tool_nonces) >= MAX_TOOL_OPERATION_PRESENTER_DECISIONS
            ):
                raise _proof_rejected()
            timestamp = _format_timestamp(now)
            try:
                replacement = exact.decision_record(
                    approval=target, binding=record.binding, now=timestamp
                )
            except ValueError, TypeError:
                raise _proof_rejected() from None
            computed = hmac.digest(bytes(record.key), exact.mac_preimage(), "sha256")
            supplied = bytes.fromhex(exact.payload["mac"].removeprefix("hmac-sha256:"))
            if not hmac.compare_digest(computed, supplied):
                raise _proof_rejected()
            record.used_tool_nonces.add(exact.payload["presenter_nonce"])
            return approval_cas(target, replacement, timestamp)

    def apply_verified_static_mcp_recipient_proof(self, *, proof, review, acceptance_cas):
        with plugin_runtime_callback_gate():
            return apply_recipient_proof(
                self, proof=proof, review=review, acceptance_cas=acceptance_cas
            )

    def apply_verified_computer_artifact_proof(self, **inputs):
        from .artifact_proof import apply_artifact_proof

        with plugin_runtime_callback_gate():
            return apply_artifact_proof(self, **inputs)

    def apply_verified_oauth_proof(self, *, proof, approval, shell_origin, approval_cas):
        with plugin_runtime_callback_gate():
            return apply_oauth_proof(
                self,
                proof=proof,
                approval=approval,
                shell_origin=shell_origin,
                approval_cas=approval_cas,
            )

    def close(self) -> None:
        """Invalidate the generation and wipe retained key bytes best-effort."""

        with self._lock:
            if self._closed:
                return
            self._closed = True
            for handoff in self._handoffs.values():
                handoff.wipe()
            self._handoffs.clear()
            for record in self._sessions.values():
                record.wipe()
            self._sessions.clear()
            self._successors.clear()
            self._tool_presenters._close_locked()

    def _purge_handoffs_locked(self, now: float) -> None:
        for code, handoff in tuple(self._handoffs.items()):
            if handoff.consumed or now >= handoff.expires_at:
                self._handoffs.pop(code)
                handoff.wipe()

    def _active_record(
        self,
        presenter_session_id: str,
        *,
        now: datetime,
    ) -> _PresenterSessionRecord | None:
        record = self._live_record(presenter_session_id, now=now)
        if record is None:
            return None
        binding_id = record.binding.browser_binding_id
        if binding_id is not None and not self._binding_is_active(binding_id):
            # Failed currentness is not proof of revocation. Deny this use;
            # expiry and explicit binding retirement still destroy the key.
            return None
        return record

    def _live_record(self, presenter_session_id: str, *, now: datetime):
        """Local custody only; the caller separately owes fresh binding authority."""
        if self._closed:
            return None
        record = self._sessions.get(presenter_session_id)
        if record is None:
            return None
        if now >= record.expires_at:
            self._sessions.pop(presenter_session_id, None)
            record.wipe()
            return None
        return record

    def _issue_session_locked(
        self,
        *,
        issued: datetime,
        browser_binding_id: str | None = None,
        page_instance_id: str | None = None,
    ) -> WebShellPresenterSession:
        session_id, session_key, issued_at, expires_at = self._allocate_session_material(issued)
        session_key_text = _encode_base64url_32("presenter_session_key", session_key)
        session = WebShellPresenterSession(
            presenter_session_id=session_id,
            presenter_session_key=session_key_text,
            shell_origin=self._shell_origin,
            actor_id=self._actor_id,
            authority_scope=self._authority_scope,
            issued_at=issued_at,
            expires_at=expires_at,
        )
        binding = WebShellPresenterSessionBinding(
            presenter_session_id=session_id,
            shell_origin=self._shell_origin,
            actor_id=self._actor_id,
            authority_scope=self._authority_scope,
            host_generation_id=self._host_generation_id,
            issued_at=issued_at,
            expires_at=expires_at,
            browser_binding_id=browser_binding_id,
            page_instance_id=page_instance_id,
        )
        self._sessions[session_id] = _PresenterSessionRecord(
            binding=binding,
            key=bytearray(session_key),
            expires_at=_timestamp("expires_at", expires_at),
        )
        return session

    def _allocate_session_material(self, issued: datetime) -> tuple[str, bytes, str, str]:
        expires = issued + timedelta(seconds=WEB_SHELL_PRESENTER_SESSION_TTL_SECONDS)
        session_id = _uuid("presenter_session_id", self._new_uuid())
        if session_id in self._sessions or session_id in self._tool_presenters._issued:
            raise _unavailable()
        session_key = self._entropy(WEB_SHELL_PRESENTER_SESSION_KEY_BYTES)
        return session_id, session_key, _format_timestamp(issued), _format_timestamp(expires)

    def _binding_is_active(self, binding_id: str, *, preliminary=False, storage_session=None) -> bool:
        validator = (self._binding_observation_validator if preliminary
                     and self._binding_observation_validator is not None
                     else self._binding_authority_validator)
        if validator is None:
            return False
        try:
            result = (self._binding_snapshot_validator(binding_id, storage_session)
                if storage_session is not None and self._binding_snapshot_validator is not None
                else validator(binding_id))
        except Exception:
            return False
        return type(result) is bool and result

    def _presenter_authority_is_active(
        self,
        binding: WebShellPresenterSessionBinding,
        *, preliminary=False, storage_session=None,
    ) -> bool:
        """Require durable provenance when this host enables binding authority."""

        if self._binding_authority_validator is None:
            return True
        binding_id = binding.browser_binding_id
        return binding_id is not None and self._binding_is_active(
            binding_id, preliminary=preliminary, storage_session=storage_session)

    def _monotonic_snapshot(self) -> float:
        value = self._monotonic_now()
        if type(value) not in {int, float} or isinstance(value, bool) or not math.isfinite(value):
            raise WebShellPresenterValidationError("host monotonic time is invalid.")
        return float(value)

    def _utc_snapshot(self) -> datetime:
        value = self._utc_now()
        _format_timestamp(value)
        return value

    def _entropy(self, count: int) -> bytes:
        value = self._random_bytes(count)
        if type(value) is not bytes or len(value) != count:
            raise WebShellPresenterValidationError(
                "Web Shell presenter entropy did not return the requested bytes."
            )
        return value

    def __repr__(self) -> str:
        return "<InMemoryWebShellPresenterRegistry material=redacted>"

    def __copy__(self) -> NoReturn:
        raise TypeError("Web Shell presenter registry is noncopyable.")

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        raise TypeError("Web Shell presenter registry is noncopyable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("Web Shell presenter registry is nonserializable.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("Web Shell presenter registry is nonserializable.")


def generate_web_shell_presenter_handoff_code(
    *,
    random_bytes: Callable[[int], bytes] = secrets.token_bytes,
) -> str:
    if not callable(random_bytes):
        raise WebShellPresenterValidationError("presenter entropy must be callable.")
    value = random_bytes(WEB_SHELL_PRESENTER_HANDOFF_BYTES)
    return _encode_base64url_32("handoff_code", value)


def _revalidate_bootstrap(value: object) -> WebShellPresenterBootstrap:
    if type(value) is not WebShellPresenterBootstrap:
        raise WebShellPresenterValidationError("presenter bootstrap is not exact.")
    snapshot = WebShellPresenterBootstrap.from_payload(value.to_payload())
    if snapshot != value:
        raise WebShellPresenterValidationError("presenter bootstrap is invalid.")
    return value


def _revalidate_proof(value: object) -> WebShellPresenterProof:
    if type(value) is not WebShellPresenterProof:
        raise WebShellPresenterValidationError("presenter proof is not exact.")
    snapshot = WebShellPresenterProof.from_payload(value.to_payload())
    if snapshot != value:
        raise WebShellPresenterValidationError("presenter proof is invalid.")
    return value


def _revalidate_target(value: object) -> WebShellPresenterProofTarget:
    if type(value) is not WebShellPresenterProofTarget:
        raise WebShellPresenterValidationError("presenter proof target is not exact.")
    return value


def _binding_matches(
    binding: WebShellPresenterSessionBinding,
    *,
    shell_origin: str,
    actor_id: str,
    authority_scope: str,
    host_generation_id: str,
) -> bool:
    return (
        binding.shell_origin == shell_origin
        and binding.actor_id == actor_id
        and binding.authority_scope == authority_scope
        and binding.host_generation_id == host_generation_id
    )


def _proof_matches_target(
    proof: WebShellPresenterProof,
    target: WebShellPresenterProofTarget,
    *,
    binding: WebShellPresenterSessionBinding,
) -> bool:
    return (
        proof.presenter_session_id == binding.presenter_session_id
        and target.presenter_session_id == binding.presenter_session_id
        and proof.target_kind == target.target_kind
        and proof.target_id == target.target_id
        and proof.decision == target.decision
        and proof.target_commitment == target.target_commitment
        and proof.fingerprint == target.fingerprint
        and proof.actor_id == binding.actor_id == target.actor_id
        and proof.authority_scope == binding.authority_scope == target.authority_scope
        and proof.shell_origin == binding.shell_origin == target.shell_origin
        and proof.presenter_nonce == target.presenter_nonce
    )


def _proof_time_is_valid(
    *,
    proof: WebShellPresenterProof,
    target: WebShellPresenterProofTarget,
    binding: WebShellPresenterSessionBinding,
    now: datetime,
) -> bool:
    session_issued = _timestamp("issued_at", binding.issued_at)
    session_expires = _timestamp("expires_at", binding.expires_at)
    target_issued = _timestamp("issued_at", target.issued_at)
    target_expires = _timestamp("expires_at", target.expires_at)
    proof_issued = _timestamp("issued_at", proof.issued_at)
    proof_expires = _timestamp("expires_at", proof.expires_at)
    return (
        max(session_issued, target_issued)
        <= proof_issued
        <= now
        < proof_expires
        <= min(session_expires, target_expires)
    )


def _default_utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _wipe(value: bytearray) -> None:
    for index in range(len(value)):
        value[index] = 0
    value.clear()


def _unavailable() -> WebShellPresenterUnavailableError:
    return WebShellPresenterUnavailableError("Web Shell presenter bootstrap is unavailable.")


def _proof_rejected() -> WebShellPresenterProofRejectedError:
    return WebShellPresenterProofRejectedError("Web Shell presenter proof is unavailable.")


_SNAPSHOT_DISPATCH = tuple((name, vars(InMemoryWebShellPresenterRegistry)[name]) for name in (
    "resolve_active_successor", "_live_record", "_utc_snapshot", "_binding_is_active",
    "_presenter_authority_is_active",
))

_DECISION_READERS = tuple((name, vars(InMemoryWebShellPresenterRegistry)[name]) for name in (
    "apply_verified_tool_operation_proof", "resolve_tool_operation_session", "_observed_tool_decision",
    "_monotonic_snapshot",
))


def original_decision_writer(registry):
    from branespace.app.services.agents.tools.authority.binding_observation import (
        _original_dispatch,
    )

    from .resolution import original_snapshot_resolution
    from .tool_operation_sessions import _DECISION_METHODS, _ToolOperationPresenterSessions

    return (original_snapshot_resolution(registry)
            and registry._monotonic_now is time.monotonic
            and _original_dispatch(registry, InMemoryWebShellPresenterRegistry, _DECISION_READERS)
            and _original_dispatch(registry._tool_presenters, _ToolOperationPresenterSessions, _DECISION_METHODS))


__all__ = (
    "WEB_SHELL_PRESENTER_HANDOFF_TTL_SECONDS",
    "WEB_SHELL_PRESENTER_SESSION_TTL_SECONDS",
    "InMemoryWebShellPresenterRegistry",
    "WebShellPresenterProofRejectedError",
    "WebShellPresenterUnavailableError",
    "generate_web_shell_presenter_handoff_code",
)
