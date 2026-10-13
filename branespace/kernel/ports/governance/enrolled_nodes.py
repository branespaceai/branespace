"""Coherent executor authority and existing operation-owner evidence contracts."""

from typing import Protocol

from branespace.kernel.domain.governance.managed_identity import (
    NodeAuthorityScope,
    NodeEnrollment,
    PriorAttemptAuthority,
    PriorAttemptBinding,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope


class EnrolledNodeStore(Protocol):
    """Every method requires the caller's active serialized transaction."""

    def get_node(self, node_id: str, *, scope: TransactionScope) -> NodeEnrollment | None: ...

    def find_node_by_credential(
        self, credential_id: str, *, scope: TransactionScope
    ) -> NodeEnrollment | None:
        """Resolve historical public credential custody; current record may be rotated/revoked."""
        ...

    def require_membership(
        self, authority_scope: NodeAuthorityScope, *, scope: TransactionScope
    ) -> None: ...

    def create_node(self, node: NodeEnrollment, *, scope: TransactionScope) -> None: ...

    def update_node(
        self, node: NodeEnrollment, *, expected_revision: int, scope: TransactionScope
    ) -> None: ...

    def get_attempt(
        self, authority_id: str, *, scope: TransactionScope
    ) -> PriorAttemptAuthority | None: ...

    def list_attempts_for_operation(
        self, operation_id: str, *, scope: TransactionScope
    ) -> tuple[PriorAttemptAuthority, ...]: ...

    def create_attempt(
        self, authority: PriorAttemptAuthority, *, scope: TransactionScope
    ) -> None: ...

    def update_attempt(
        self, authority: PriorAttemptAuthority, *, expected_revision: int, scope: TransactionScope
    ) -> None: ...


class RetainedAttemptOwner(Protocol):
    """An actual dispatch contract owner, never a UUID-based authority factory.

    Checks canonical operation/attempt custody through the same transaction.
    These checks neither authorize dispatch nor change terminal history.
    """

    def require_dispatched_attempt(
        self, binding: PriorAttemptBinding, *, scope: TransactionScope
    ) -> None:
        """Require the exact canonical dispatch authorization and live custody.

        This is the committed dispatch-start fact before an external effect,
        not a claim the effect already happened. Reject foreign, unadmitted or
        already settled attempts. Composition secures the raw evidence credential
        in its vault and commits retained authority before crossing the effect.
        """
        ...

    def require_custody_disposition(
        self, binding: PriorAttemptBinding, *, disposition: str, scope: TransactionScope
    ) -> None:
        """Require owner-proven settlement or explicitly authorized disposition.

        Settlement may already exist in the operation's canonical state. An
        operator disposition grants no claim about success or stopped effects.
        """
        ...
