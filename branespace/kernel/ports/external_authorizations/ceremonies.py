"""Caller-owned authorization journal with protocol-owner-validated records.

The kernel selects transaction participants; the protocol owner validates the
opaque operation, approval, effect and credential records. Reads never admit an
operation, and mutation results acquire authority only after acknowledged commit.
"""

from contextlib import AbstractContextManager
from typing import Protocol

from branespace.kernel.ports.substrate.transactions import TransactionScope


class AuthorizationCeremonyConflict(RuntimeError):
    """The caller's expected authorization custody no longer matches the journal."""

    def __init__(self):
        super().__init__("authorization_ceremony_conflict")


class AuthorizationCeremonyUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("authorization_ceremony_unavailable")


class ExternalAuthorizationEffectStore(Protocol):
    def get(self, *, authorization_id: str, effect_id: str) -> object | None: ...

    def reserve(
        self,
        *,
        scope: TransactionScope,
        invocation: object,
        candidates: object = None,
        pending: object = None,
    ) -> object: ...

    def dispatch(self, *, scope: TransactionScope, expected: object) -> object: ...

    def require_current(self, *, scope: TransactionScope, expected: object) -> None: ...

    def inspect_current(self, *, expected: object) -> tuple[object, object, object]: ...

    def trace(self, *, scope: TransactionScope, expected: object, trace: object) -> object: ...


class ExternalAuthorizationCeremonyStore(Protocol):
    def metadata_effects(
        self, *, require_effect_current: object, require_result: object
    ) -> ExternalAuthorizationEffectStore: ...

    def observe_custody(
        self,
        *,
        scope: TransactionScope,
        expected: object,
        successor: str,
        operation_id: str,
        evidence_digest: str,
        require_evidence: object,
    ) -> object: ...

    def request_disconnect(
        self,
        *,
        scope: TransactionScope,
        expected: object,
        operation_id: str,
        requested_at_epoch_ms: int,
        require_operator: object,
    ) -> object: ...

    def reserve_disconnect(
        self,
        *,
        scope: TransactionScope,
        expected: object,
        operation: object,
        require_owner: object,
    ) -> object: ...

    def settle_disconnect(
        self,
        *,
        scope: TransactionScope,
        expected: object,
        require_owner: object,
    ) -> object: ...

    def cancel_refresh(self, *, scope: TransactionScope, expected_operation: object) -> object: ...

    def reserve_refresh(
        self,
        *,
        scope: TransactionScope,
        expected: object,
        operation: object,
        invocation: object,
        require_current: object,
    ) -> object: ...

    def require_recipient_current(self, binding_digest: str) -> None: ...

    def require_refresh_grant(
        self,
        *,
        authority: object,
        revision: int | None = None,
        before_sequence: int | None = None,
    ) -> int: ...

    def require_connection_custody_removed(
        self,
        *,
        scope: TransactionScope,
        connection_id: str,
    ) -> None: ...

    def get_authorization(self, authorization_id: str) -> object | None: ...

    def get_current_source_inputs(
        self,
        *,
        connection_id: str,
        registration_id: str,
        selection_id: str,
        source_id: str | None = None,
    ) -> object:
        """Read exact current source/registration evidence in one coherent snapshot.

        This observes facts, never grants authority. Every call reads anew; it
        cannot expand the dependency set of an already closed refresh phase.
        """
        ...

    def get_catalog_source_inputs(
        self,
        *,
        connection_id: str,
        registration_id: str,
        selection_id: str,
        source_id: str | None,
        authorization_profile_id: str,
        expected_authorization_id: str,
    ) -> object:
        """Read the same source facts with their unique canonical authorization coordinate."""
        return NotImplemented

    def get_current(self, authorization_id: str) -> object | None:
        """Observe a current head and bounded dependencies, never complete history."""
        ...

    def get_current_operation(self, operation_id: str) -> object | None:
        """Observe the current head plus one exact operation, without admitting it."""
        ...

    def get_current_for_connection(
        self, connection_id: str, authorization_profile_id: str
    ) -> object | None: ...

    def get_operation(self, operation_id: str) -> object | None: ...

    def get_for_connection(
        self, connection_id: str, authorization_profile_id: str
    ) -> object | None: ...

    def get_for_binding_digest(self, binding_digest: str) -> object | None: ...

    def authorization_id_for_connection(
        self, connection_id: str, authorization_profile_id: str
    ) -> str | None: ...

    def find_pending_callback(self, state_digest: str) -> object: ...

    def observe_current_facts(self, facts: object) -> AbstractContextManager[object]:
        """Use coherent facts; a writer may yield its private equality-evidence builder."""
        ...

    def observe_source_facts(self, facts: object) -> AbstractContextManager[None]:
        """Reuse exact source facts only within their owning storage observation."""
        ...

    def coherent_reads(self, scope: TransactionScope) -> AbstractContextManager[None]: ...

    def require_current_connection(self, operation: object) -> object: ...

    def require_current_parents(
        self, *, scope: TransactionScope, expected_operation: object, approval: object
    ) -> None: ...

    def prepare(
        self, *, scope: TransactionScope, operation: object, approval: object
    ) -> object: ...

    def prepare_ceremony(
        self, *, scope: TransactionScope, expected_operation: object, approval: object
    ) -> object: ...

    def decide(
        self,
        *,
        scope: TransactionScope,
        expected: object,
        successor: str,
        presenter_proof_digest: str | None = None,
    ) -> object: ...

    def consume(
        self, *, scope: TransactionScope, expected: object, browser_reservation: object = None
    ) -> object: ...

    def cancel_before_exchange(
        self, *, scope: TransactionScope, expected_operation: object, diagnostic_code: str
    ) -> object: ...

    def rebuild(self, *, scope: TransactionScope, authorization_id: str) -> object: ...

    def admit_callback(
        self,
        *,
        scope: TransactionScope,
        expected_operation: object,
        pending: object,
        callback: object,
        require_received: object,
    ) -> object: ...

    def validate_candidate(
        self,
        *,
        scope: TransactionScope,
        expected_operation: object,
        candidate: object,
        require_evidence: object,
    ) -> object: ...

    def publish_candidate(
        self, *, scope: TransactionScope, validation: object, require_evidence: object
    ) -> object: ...

    def recover_candidate(
        self,
        *,
        scope: TransactionScope,
        validation: object,
        require_evidence: object,
        require_recovery: object,
    ) -> object: ...

    def settle_published(
        self, *, scope: TransactionScope, expected_operation: object
    ) -> object: ...

    def record_exchange_failure(
        self,
        *,
        scope: TransactionScope,
        expected_operation: object,
        candidate: object,
        diagnostic_code: object,
        protocol_error_code: object = None,
        require_evidence: object,
    ) -> object: ...
