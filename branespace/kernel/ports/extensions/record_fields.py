"""Host-only native record ports; feature handlers keep the closed record service."""

from collections.abc import Callable, Mapping
from typing import Any, Protocol

from branespace.kernel.domain.domain_records.storage import (
    RecordSchemaPreparationInputs,
    RecordSchemaReceipt,
    RecordSchemaRequest,
    RecordVersion,
    RecordVersionKey,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.ports.substrate.transactions import TransactionScope


class DomainRecordFieldStore(Protocol):
    """One coherent selected session; this port performs no schema effects."""

    def require_prepared(self, request: RecordSchemaRequest) -> RecordSchemaReceipt:
        """Verify the exact release receipt/catalog in a current read or writer scope."""
        ...

    def for_private_scope(self, principal: PrincipalScope) -> DomainRecordFieldStore: ...

    def publish(
        self,
        *,
        request: RecordSchemaRequest,
        record_type_id: str,
        version: RecordVersion,
        document: Mapping[str, Any],
        scope: TransactionScope,
    ) -> None:
        """Publish fields with graph, encoding, event and outcome in the caller's transaction."""
        ...

    def resolve_version(
        self,
        *,
        request: RecordSchemaRequest,
        record_type_id: str,
        record_id: str,
        revision: int,
    ) -> RecordVersion | None:
        """Resolve a captured revision in this owner/type; never substitute the latest.

        The caller retains its snapshot and must validate the canonical graph for
        its operation. Resolving retained coordinates grants no record authority.
        """
        ...

    def read(
        self,
        *,
        request: RecordSchemaRequest,
        record_type_id: str,
        version: RecordVersionKey,
    ) -> Mapping[str, Any]:
        """Read exactly the requested version; no current-version or JSON substitution."""
        ...


class RecordSchemaMaintenance(Protocol):
    """Independent operator port, never exposed through an ordinary storage session.

    The host retains exclusive maintenance custody for its captured instance. An
    adapter also retains native exclusion through intent, DDL, reconciliation and
    receipt, and validates its exact selected revision. Managed namespaces require
    their own drain/barrier. Construction grants no authority or runtime eligibility.
    """

    def inspect_preparation_inputs(
        self, plugin_id: str, *, activation_failure_event_id: str | None = None
    ) -> RecordSchemaPreparationInputs:
        """Read only closed input facts under explicit maintenance custody.

        Full canonical selected revision/history admission is required even when
        ordinary readiness is absent. No callback, runtime session, or effect is
        exposed; prepare independently rechecks its exact maintenance admission.
        A requested failure ID returns that exact event, the current activation,
        and at most the first two subsequent lifecycle or activation decisions for
        this plugin. All are read in this same admitted snapshot.
        """
        ...

    def prepare(
        self,
        request: RecordSchemaRequest,
        *,
        expected_inputs: RecordSchemaPreparationInputs | None = None,
        progress: Callable[[int, int], None] | None = None,
    ) -> RecordSchemaReceipt:
        """Reuse exact verified objects or prepare missing objects under retained intent.

        Existing unexplained or changed objects are conflicts. Uncertain outcomes
        are reconciled from exact durable intent and native definitions, never
        assumed successful or automatically dropped/rebuilt.
        Supplied preparation facts are reacquired and compared under the same
        native maintenance custody before DDL; they are not an authority token.
        Native checkpoints report completed and total work units for this attempt.
        The host can raise RecordSchemaPreparationStopped at a checkpoint. Counts
        can include transactional work and carry no commit or activation authority.
        """
        ...
