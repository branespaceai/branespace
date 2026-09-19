from __future__ import annotations

import hashlib
import inspect
import sys
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
)
from tests.system.memory.acceptance.memory_gate_a_database_bindings import (
    MemoryGateAProviderHandlerReference,
    SealedMemoryGateADatabaseBinding,
)
from tests.system.memory.acceptance.memory_gate_a_database_validation import (
    MEMORY_GATE_A_READ_MODE,
    MEMORY_GATE_A_WRITE_MODE,
    MemoryGateADatabaseFaultHook,
)
from tests.system.memory.acceptance.memory_gate_a_graph_materialization import (
    MemoryGateAMaterializationEvidence,
    MemoryGateAMaterializationSelection,
    commit_memory_fact_proposal,
    reconcile_memory_graph,
)
from tests.system.memory.acceptance.memory_gate_a_graph_proof import (
    MemoryGateADeclined,
    MemoryGateAGraphOutcomeUnknown,
    MemoryGateAGraphRequest,
    MemoryGateAProposalProfile,
    ValidatedMemoryFactProposal,
    default_memory_gate_a_proposal_profile,
    memory_gate_a_proposal_profile_digest,
    validate_memory_fact_result,
)
from tests.system.memory.acceptance.memory_gate_a_semantic_host_proof import (
    MEMORY_GATE_A_PROJECTION_PROFILE_TOKEN,
    MEMORY_GATE_A_SEMANTIC_HANDLER_SELECTOR,
    SealedMemoryGateASemanticArtifact,
    canonical_memory_gate_a_json_bytes,
    invoke_memory_gate_a_semantic_artifact,
    memory_gate_a_json_digest,
    seal_memory_gate_a_semantic_artifact,
    validate_memory_gate_a_projection_result,
)

from .memory_gate_a_database_proof import invoke_memory_gate_a_provider
from .memory_gate_a_database_transactions import MemoryGateAProviderInvocationResult

MEMORY_GATE_A_RECEIPT_EVENT_TYPE = "tests.memory_gate_a.projection.receipt"
MEMORY_GATE_A_EVENT_SOURCE = "tests.memory_gate_a"
MEMORY_GATE_A_SEMANTIC_PLUGIN_ID = "tests.memory_gate_a.semantic"
MEMORY_GATE_A_PROVIDER_PLUGIN_ID = "tests.memory_gate_a.provider"
MEMORY_GATE_A_PROVIDER_ID = "tests.memory_gate_a.projection"
MEMORY_GATE_A_TRUSTED_INITIATOR_ID = "tests.memory_gate_a.initiator"
MEMORY_GATE_A_TRUSTED_ORIGIN = "tests.memory_gate_a.local_cli"
_MAPPING_PROXY_TYPE = type(MappingProxyType({}))


class MemoryGateAProofKnownFailure(RuntimeError):
    """A test-only operation stopped with a known non-success outcome."""


class MemoryGateAProofOutcomeUnknown(RuntimeError):
    """Durable state must be reconciled before any retry."""


@dataclass(frozen=True, slots=True)
class SealedMemoryGateAProviderArtifact:
    path: Path
    digest: str
    handler_selector: str
    module_name: str
    device: int
    inode: int
    size_bytes: int

    def __post_init__(self) -> None:
        if not isinstance(self.path, Path) or not self.path.is_absolute():
            raise ValueError("provider artifact path must be absolute.")
        _sha256("provider artifact digest", self.digest)
        for name in ("handler_selector", "module_name"):
            _identifier(name, getattr(self, name))
        for name in ("device", "inode", "size_bytes"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} is invalid.")


def seal_memory_gate_a_provider_artifact(
    *,
    path: Path,
    handler: Callable[[Any, Any], Any],
    reference: MemoryGateAProviderHandlerReference,
) -> SealedMemoryGateAProviderArtifact:
    """Associate one trusted same-process fixture callable with exact source bytes."""
    if type(reference) is not MemoryGateAProviderHandlerReference or not callable(handler):
        raise TypeError("provider reference and handler must be exact proof inputs.")
    source = seal_memory_gate_a_semantic_artifact(
        path,
        handler_selector=reference.handler_selector,
    )
    handler_type = type(handler)
    module_name = handler_type.__module__
    module = sys.modules.get(module_name)
    try:
        module_path_value = None if module is None else inspect.getsourcefile(module)
    except OSError, TypeError:
        module_path_value = None
    if (
        handler_type.__qualname__ != reference.handler_selector
        or type(module_name) is not str
        or module_path_value is None
        or Path(module_path_value).resolve(strict=True) != source.path
        or reference.artifact_digest != source.digest
    ):
        raise MemoryGateAProofKnownFailure("selected provider artifact did not match.")
    return SealedMemoryGateAProviderArtifact(
        path=source.path,
        digest=source.digest,
        handler_selector=reference.handler_selector,
        module_name=module_name,
        device=source.device,
        inode=source.inode,
        size_bytes=source.size_bytes,
    )


@dataclass(frozen=True, slots=True)
class MemoryGateAGateSnapshot:
    semantic_plugin_id: str
    semantic_artifact_digest: str
    semantic_handler_selector: str
    proposal_profile_digest: str
    initiator_id: str
    origin: str
    contract_intersection_digest: str
    provider_plugin_id: str
    provider_id: str
    provider_artifact_digest: str
    provider_handler_selector: str
    provider_contract_digest: str
    provider_operation_binding_digest: str
    provider_binding_digest: str
    provider_database_seal_digest: str
    provider_manifest_path_digest: str
    store_id: str
    generation: str
    permission_allowed: bool
    policy_allowed: bool
    locality_allowed: bool
    trust_allowed: bool
    lifecycle_active: bool
    suppressed: bool


MemoryGateAGateReader = Callable[[], MemoryGateAGateSnapshot]


@dataclass(frozen=True, slots=True)
class MemoryGateASelection:
    semantic_plugin_id: str
    semantic_artifact: SealedMemoryGateASemanticArtifact
    provider_artifact: SealedMemoryGateAProviderArtifact
    provider_database: SealedMemoryGateADatabaseBinding
    initiator_id: str
    origin: str
    contract_intersection_digest: str
    proposal_profile_digest: str
    projection_profile_token: str = MEMORY_GATE_A_PROJECTION_PROFILE_TOKEN

    def __post_init__(self) -> None:
        _identifier("semantic_plugin_id", self.semantic_plugin_id)
        if type(self.semantic_artifact) is not SealedMemoryGateASemanticArtifact:
            raise TypeError("semantic_artifact must be exact.")
        if type(self.provider_artifact) is not SealedMemoryGateAProviderArtifact:
            raise TypeError("provider_artifact must be exact.")
        if type(self.provider_database) is not SealedMemoryGateADatabaseBinding:
            raise TypeError("provider_database must be exact.")
        for name in ("initiator_id", "origin"):
            _identifier(name, getattr(self, name))
        for name in ("contract_intersection_digest", "proposal_profile_digest"):
            _sha256(name, getattr(self, name))
        provider = self.provider_database.provider
        if (
            self.semantic_plugin_id != MEMORY_GATE_A_SEMANTIC_PLUGIN_ID
            or self.semantic_artifact.handler_selector != MEMORY_GATE_A_SEMANTIC_HANDLER_SELECTOR
            or provider.provider_plugin_id != MEMORY_GATE_A_PROVIDER_PLUGIN_ID
            or provider.provider_id != MEMORY_GATE_A_PROVIDER_ID
            or self.initiator_id != MEMORY_GATE_A_TRUSTED_INITIATOR_ID
            or self.origin != MEMORY_GATE_A_TRUSTED_ORIGIN
            or provider.contract_digest != memory_gate_a_projection_provider_contract_digest()
            or provider.operation_binding_digest
            != memory_gate_a_projection_operation_binding_digest()
            or self.contract_intersection_digest
            != memory_gate_a_contract_intersection_digest(provider)
            or self.proposal_profile_digest
            != memory_gate_a_proposal_profile_digest(default_memory_gate_a_proposal_profile())
        ):
            raise ValueError("memory proof admission evidence mismatched.")
        if self.provider_artifact.digest != self.provider_database.provider.artifact_digest:
            raise ValueError("provider artifact evidence mismatched.")
        if (
            self.provider_artifact.handler_selector
            != self.provider_database.provider.handler_selector
        ):
            raise ValueError("provider handler evidence mismatched.")
        if self.projection_profile_token != MEMORY_GATE_A_PROJECTION_PROFILE_TOKEN:
            raise ValueError("projection profile token is invalid.")

    @property
    def provider_binding_digest(self) -> str:
        return memory_gate_a_provider_binding_digest(
            self.provider_database,
            semantic_plugin_id=self.semantic_plugin_id,
            semantic_artifact_digest=self.semantic_artifact.digest,
            semantic_handler_selector=self.semantic_artifact.handler_selector,
            contract_intersection_digest=self.contract_intersection_digest,
        )

    @property
    def graph_selection(self) -> MemoryGateAMaterializationSelection:
        return MemoryGateAMaterializationSelection(
            semantic_plugin_id=self.semantic_plugin_id,
            semantic_artifact_digest=self.semantic_artifact.digest,
            handler_selector=self.semantic_artifact.handler_selector,
            proposal_profile_digest=self.proposal_profile_digest,
            provider_binding_digest=self.provider_binding_digest,
            initiator_id=self.initiator_id,
            origin=self.origin,
            contract_intersection_digest=self.contract_intersection_digest,
        )


@dataclass(frozen=True, slots=True)
class MemoryGateAPhaseOneResult:
    state: Literal["declined", "materialized"]
    decline_reason: str | None
    materialization: MemoryGateAMaterializationEvidence | None


@dataclass(frozen=True, slots=True)
class MemoryGateAReceiptEvidence:
    receipt_event_id: str
    operation_correlation: str
    materialization_event_id: str
    delivery_key: str
    payload_digest: str
    provider_binding_digest: str
    provider_plugin_id: str
    provider_artifact_digest: str
    store_id: str
    generation: str
    acknowledgement_state: Literal["committed", "already_committed"]


@dataclass(frozen=True, slots=True)
class MemoryGateAReceiptReconciliation:
    state: Literal["absent", "committed", "blocked"]
    receipt: MemoryGateAReceiptEvidence | None


@dataclass(frozen=True, slots=True)
class MemoryGateAProofResult:
    state: Literal["completed"]
    materialization: MemoryGateAMaterializationEvidence
    receipt: MemoryGateAReceiptEvidence
    provider_invoked: bool


def gate_snapshot_for_selection(
    selection: MemoryGateASelection,
    *,
    permission_allowed: bool = True,
    policy_allowed: bool = True,
    locality_allowed: bool = True,
    trust_allowed: bool = True,
    lifecycle_active: bool = True,
    suppressed: bool = False,
) -> MemoryGateAGateSnapshot:
    provider = selection.provider_database.provider
    return MemoryGateAGateSnapshot(
        semantic_plugin_id=selection.semantic_plugin_id,
        semantic_artifact_digest=selection.semantic_artifact.digest,
        semantic_handler_selector=selection.semantic_artifact.handler_selector,
        proposal_profile_digest=selection.proposal_profile_digest,
        initiator_id=selection.initiator_id,
        origin=selection.origin,
        contract_intersection_digest=selection.contract_intersection_digest,
        provider_plugin_id=provider.provider_plugin_id,
        provider_id=provider.provider_id,
        provider_artifact_digest=provider.artifact_digest,
        provider_handler_selector=provider.handler_selector,
        provider_contract_digest=provider.contract_digest,
        provider_operation_binding_digest=provider.operation_binding_digest,
        provider_binding_digest=selection.provider_binding_digest,
        provider_database_seal_digest=selection.provider_database.seal_digest,
        provider_manifest_path_digest=_digest(
            {"manifest_path": str(selection.provider_database.manifest_path)}
        ),
        store_id=selection.provider_database.store_id,
        generation=selection.provider_database.generation,
        permission_allowed=permission_allowed,
        policy_allowed=policy_allowed,
        locality_allowed=locality_allowed,
        trust_allowed=trust_allowed,
        lifecycle_active=lifecycle_active,
        suppressed=suppressed,
    )


def run_memory_gate_a_phase_one(
    *,
    app_home: Path,
    request: MemoryGateAGraphRequest,
    selection: MemoryGateASelection,
    read_gates: MemoryGateAGateReader,
    profile: MemoryGateAProposalProfile | None = None,
    graph_fault: Callable[[str], None] | None = None,
) -> MemoryGateAPhaseOneResult:
    profile = default_memory_gate_a_proposal_profile() if profile is None else profile
    _require_selected_profile(selection=selection, profile=profile)
    _require_open_gate(selection=selection, read_gates=read_gates)
    reconciliation = reconcile_memory_graph(
        app_home=app_home,
        operation_correlation=request.operation_correlation,
        selection=selection.graph_selection,
        profile=profile,
    )
    if reconciliation.state == "blocked":
        raise MemoryGateAProofOutcomeUnknown("canonical memory evidence is blocked.")
    if reconciliation.state == "committed":
        evidence = reconciliation.evidence
        if evidence is None or evidence.request_digest != request.digest:
            raise MemoryGateAProofKnownFailure("operation request conflicts with durable truth.")
        return MemoryGateAPhaseOneResult("materialized", None, evidence)

    raw_result = invoke_memory_gate_a_semantic_artifact(
        selection.semantic_artifact,
        request.to_payload(),
    )
    _require_open_gate(selection=selection, read_gates=read_gates)
    validated = validate_memory_fact_result(raw_result, request=request, profile=profile)
    if type(validated) is MemoryGateADeclined:
        return MemoryGateAPhaseOneResult("declined", validated.reason_code, None)
    if type(validated) is not ValidatedMemoryFactProposal:
        raise MemoryGateAProofKnownFailure("memory fact proposal is invalid.")
    try:
        evidence = commit_memory_fact_proposal(
            app_home=app_home,
            request=request,
            selection=selection.graph_selection,
            profile=profile,
            proposal=validated,
            fault=graph_fault,
            revalidate=lambda _stage: _require_open_gate(
                selection=selection,
                read_gates=read_gates,
            ),
        )
    except MemoryGateAGraphOutcomeUnknown as exc:
        raise MemoryGateAProofOutcomeUnknown("canonical memory outcome is unknown.") from exc
    return MemoryGateAPhaseOneResult("materialized", None, evidence)


def resume_memory_gate_a_after_restart(
    *,
    app_home: Path,
    operation_correlation: str,
    selection: MemoryGateASelection,
    provider_handler: Callable[[Any, Any], Any],
    read_gates: MemoryGateAGateReader,
    profile: MemoryGateAProposalProfile | None = None,
    database_fault: MemoryGateADatabaseFaultHook | None = None,
    acknowledgement_fault: Callable[[str], None] | None = None,
    receipt_fault: Callable[[str], None] | None = None,
) -> MemoryGateAProofResult:
    profile = default_memory_gate_a_proposal_profile() if profile is None else profile
    _require_selected_profile(selection=selection, profile=profile)
    _require_open_gate(selection=selection, read_gates=read_gates)
    reconciliation = reconcile_memory_graph(
        app_home=app_home,
        operation_correlation=operation_correlation,
        selection=selection.graph_selection,
        profile=profile,
    )
    if reconciliation.state != "committed" or reconciliation.evidence is None:
        raise MemoryGateAProofOutcomeUnknown("canonical memory is not exactly reconstructable.")
    evidence = reconciliation.evidence
    delivery_key = memory_gate_a_delivery_key(evidence=evidence, selection=selection)

    phase_two_request = {
        "commit_evidence": evidence.to_phase_two_commit_evidence(),
        "operation_correlation": evidence.operation_correlation,
        "phase": "post_commit",
        "projection_profile": {
            "profile_token": selection.projection_profile_token,
            "schema_version": 1,
        },
        "protocol_version": 1,
    }
    _require_open_gate(selection=selection, read_gates=read_gates)
    raw_projection = invoke_memory_gate_a_semantic_artifact(
        selection.semantic_artifact,
        phase_two_request,
    )
    projection_body = validate_memory_gate_a_projection_result(
        raw_projection,
        commit_evidence=phase_two_request["commit_evidence"],
    )
    payload_digest = memory_gate_a_json_digest(projection_body)

    receipt_result = reconcile_memory_gate_a_receipt(
        app_home=app_home,
        evidence=evidence,
        selection=selection,
        delivery_key=delivery_key,
        payload_digest=payload_digest,
    )
    if receipt_result.state == "blocked":
        raise MemoryGateAProofOutcomeUnknown("projection receipt evidence is blocked.")
    if receipt_result.state == "committed" and receipt_result.receipt is not None:
        _require_open_gate(selection=selection, read_gates=read_gates)
        return MemoryGateAProofResult(
            "completed",
            evidence,
            receipt_result.receipt,
            provider_invoked=False,
        )

    _require_provider_callable(
        selection=selection,
        provider_handler=provider_handler,
    )
    _require_open_gate(selection=selection, read_gates=read_gates)
    readiness = invoke_memory_gate_a_provider(
        binding=selection.provider_database,
        mode=MEMORY_GATE_A_READ_MODE,
        handler=provider_handler,
        request={
            "generation": selection.provider_database.generation,
            "operation": "readiness",
            "protocol_version": 1,
            "store_id": selection.provider_database.store_id,
        },
        cancelled=lambda: not _gate_is_open(selection=selection, read_gates=read_gates),
        revalidate=lambda: _require_provider_transaction_authority(
            selection=selection,
            provider_handler=provider_handler,
            read_gates=read_gates,
        ),
    )
    _require_completed_provider(readiness, unknown_is_possible=False)

    _require_provider_callable(selection=selection, provider_handler=provider_handler)
    _require_open_gate(selection=selection, read_gates=read_gates)
    projection = invoke_memory_gate_a_provider(
        binding=selection.provider_database,
        mode=MEMORY_GATE_A_WRITE_MODE,
        handler=provider_handler,
        request={
            "delivery_key": delivery_key,
            "generation": selection.provider_database.generation,
            "operation": "projection",
            "payload_digest": payload_digest,
            "projection_body": projection_body,
            "protocol_version": 1,
            "store_id": selection.provider_database.store_id,
        },
        delivery_key=delivery_key,
        payload_digest=payload_digest,
        fault_hook=database_fault,
        cancelled=lambda: not _gate_is_open(selection=selection, read_gates=read_gates),
        revalidate=lambda: _require_provider_transaction_authority(
            selection=selection,
            provider_handler=provider_handler,
            read_gates=read_gates,
        ),
    )
    try:
        _call_fault(acknowledgement_fault, "after_provider_return")
    except BaseException as exc:
        raise MemoryGateAProofOutcomeUnknown("provider acknowledgement is unavailable.") from exc
    _require_completed_provider(projection, unknown_is_possible=True)
    acknowledgement = projection.acknowledgement
    if type(acknowledgement) is not dict:
        raise MemoryGateAProofKnownFailure("provider acknowledgement is invalid.")
    acknowledgement_state = acknowledgement.get("state")
    if acknowledgement_state not in {"committed", "already_committed"}:
        raise MemoryGateAProofKnownFailure("provider acknowledgement is invalid.")

    _require_open_gate(selection=selection, read_gates=read_gates)
    receipt = _commit_memory_gate_a_receipt(
        app_home=app_home,
        evidence=evidence,
        selection=selection,
        delivery_key=delivery_key,
        payload_digest=payload_digest,
        acknowledgement_state=acknowledgement_state,
        fault=receipt_fault,
    )
    return MemoryGateAProofResult("completed", evidence, receipt, provider_invoked=True)


def memory_gate_a_provider_binding_digest(
    binding: SealedMemoryGateADatabaseBinding,
    *,
    semantic_plugin_id: str,
    semantic_artifact_digest: str,
    semantic_handler_selector: str,
    contract_intersection_digest: str,
) -> str:
    provider = binding.provider
    return _digest(
        {
            "consumer_artifact_digest": semantic_artifact_digest,
            "consumer_handler_selector": semantic_handler_selector,
            "consumer_plugin_id": semantic_plugin_id,
            "contract_intersection_digest": contract_intersection_digest,
            "contract_digest": provider.contract_digest,
            "database_identity": {
                "device": binding.database_identity.device,
                "inode": binding.database_identity.inode,
            },
            "database_seal_digest": binding.seal_digest,
            "generation": binding.generation,
            "handler_selector": provider.handler_selector,
            "manifest_digest": binding.manifest_digest,
            "manifest_path_digest": _digest({"manifest_path": str(binding.manifest_path)}),
            "operation_binding_digest": provider.operation_binding_digest,
            "plugin_version": binding.plugin_version,
            "provider_artifact_digest": provider.artifact_digest,
            "provider_id": provider.provider_id,
            "provider_plugin_id": provider.provider_plugin_id,
            "store_id": binding.store_id,
            "migrations": [
                {
                    "checksum": migration.checksum,
                    "migration_path": migration.migration_path,
                    "name": migration.name,
                }
                for migration in binding.migrations
            ],
        }
    )


def memory_gate_a_projection_provider_contract_digest() -> str:
    """Derive the one fixture-owned provider contract admitted by this proof."""
    return _digest(
        {
            "acknowledgement_fields": [
                "delivery_key",
                "generation",
                "payload_digest",
                "state",
                "store_id",
            ],
            "projection_body_fields": [
                "content_object_digest",
                "content_object_id",
                "item_id",
                "literal_envelope",
                "materialization_event_id",
                "schema_version",
                "scope_anchor",
                "source_anchors",
            ],
            "projection_request_fields": [
                "delivery_key",
                "generation",
                "operation",
                "payload_digest",
                "projection_body",
                "protocol_version",
                "store_id",
            ],
            "protocol_version": 1,
            "readiness_request_fields": [
                "generation",
                "operation",
                "protocol_version",
                "store_id",
            ],
        }
    )


def memory_gate_a_projection_operation_binding_digest() -> str:
    """Derive the exact consumer-to-provider operation binding admitted in Gate A."""
    return _digest(
        {
            "consumer_operation": "post_commit_projection",
            "provider_operations": ["readiness", "projection"],
            "projection_profile_token": MEMORY_GATE_A_PROJECTION_PROFILE_TOKEN,
            "protocol_version": 1,
        }
    )


def memory_gate_a_contract_intersection_digest(
    provider: MemoryGateAProviderHandlerReference,
) -> str:
    """Derive, rather than accept, the exact test consumer/provider intersection."""

    if type(provider) is not MemoryGateAProviderHandlerReference:
        raise TypeError("provider must be exact.")
    return _digest(
        {
            "consumer_projection_profile": MEMORY_GATE_A_PROJECTION_PROFILE_TOKEN,
            "operation_binding_digest": provider.operation_binding_digest,
            "provider_contract_digest": provider.contract_digest,
            "protocol_version": 1,
        }
    )


def memory_gate_a_delivery_key(
    *,
    evidence: MemoryGateAMaterializationEvidence,
    selection: MemoryGateASelection,
) -> str:
    """Derive the stable logical key without the Phase-2 payload digest."""

    return _digest(
        {
            "content_object_id": evidence.content_object_id,
            "handler_selector": evidence.handler_selector,
            "initiator_id": evidence.initiator_id,
            "item_id": evidence.item_id,
            "materialization_event_id": evidence.materialization_event_id,
            "operation_correlation": evidence.operation_correlation,
            "proposal_digest": evidence.proposal_digest,
            "proposal_profile_digest": evidence.proposal_profile_digest,
            "provider_binding_digest": selection.provider_binding_digest,
            "relation_ids": dict(evidence.relation_ids),
            "request_digest": evidence.request_digest,
            "semantic_artifact_digest": evidence.semantic_artifact_digest,
            "semantic_plugin_id": evidence.semantic_plugin_id,
            "origin": evidence.origin,
            "contract_intersection_digest": evidence.contract_intersection_digest,
        }
    )


def reconcile_memory_gate_a_receipt(
    *,
    app_home: Path,
    evidence: MemoryGateAMaterializationEvidence,
    selection: MemoryGateASelection,
    delivery_key: str,
    payload_digest: str,
) -> MemoryGateAReceiptReconciliation:
    _sha256("payload_digest", payload_digest)
    core_path = database_path(app_home)
    if not core_path.is_file():
        return MemoryGateAReceiptReconciliation("blocked", None)
    try:
        with closing(connect_readonly_database(core_path)) as connection:
            events = SQLiteEventStore(connection).list_events()
        receipt_markers = frozenset({"delivery_key", "materialization_event_id", "payload_digest"})
        matches = tuple(
            event
            for event in events
            if event.payload.get("operation_correlation") == evidence.operation_correlation
            and (
                event.event_type == MEMORY_GATE_A_RECEIPT_EVENT_TYPE
                or (
                    event.source == MEMORY_GATE_A_EVENT_SOURCE
                    and bool(receipt_markers.intersection(event.payload))
                )
            )
        )
        if not matches:
            return MemoryGateAReceiptReconciliation("absent", None)
        if len(matches) != 1:
            return MemoryGateAReceiptReconciliation("blocked", None)
        receipt = _receipt_from_event(
            matches[0],
            evidence=evidence,
            selection=selection,
            delivery_key=delivery_key,
            payload_digest=payload_digest,
        )
        return MemoryGateAReceiptReconciliation("committed", receipt)
    except BaseException:
        return MemoryGateAReceiptReconciliation("blocked", None)


def _commit_memory_gate_a_receipt(
    *,
    app_home: Path,
    evidence: MemoryGateAMaterializationEvidence,
    selection: MemoryGateASelection,
    delivery_key: str,
    payload_digest: str,
    acknowledgement_state: str,
    fault: Callable[[str], None] | None,
) -> MemoryGateAReceiptEvidence:
    _sha256("payload_digest", payload_digest)
    if acknowledgement_state not in {"committed", "already_committed"}:
        raise MemoryGateAProofKnownFailure("provider acknowledgement is invalid.")
    payload = _receipt_payload(
        evidence=evidence,
        selection=selection,
        delivery_key=delivery_key,
        payload_digest=payload_digest,
        acknowledgement_state=acknowledgement_state,
    )
    core_path = database_path(app_home)
    try:
        with closing(connect_database(core_path)) as connection:
            events = SQLiteEventStore(connection)
            transactions = SQLiteUnitOfWork(connection)
            with transactions.transaction():
                existing = tuple(
                    event
                    for event in events.list_events_by_type(
                        event_types=(MEMORY_GATE_A_RECEIPT_EVENT_TYPE,)
                    )
                    if event.payload.get("operation_correlation") == evidence.operation_correlation
                )
                if existing:
                    raise MemoryGateAProofKnownFailure("receipt already exists.")
                _call_fault(fault, "before_receipt_append")
                receipt_event = events.append(
                    event_type=MEMORY_GATE_A_RECEIPT_EVENT_TYPE,
                    actor_id=None,
                    source=MEMORY_GATE_A_EVENT_SOURCE,
                    payload=payload,
                )
                _call_fault(fault, "after_receipt_append")
            try:
                _call_fault(fault, "after_receipt_commit")
            except BaseException as exc:
                raise MemoryGateAProofOutcomeUnknown("receipt outcome is unknown.") from exc
    except (TransactionCommitOutcomeUnknownError, TransactionRollbackOutcomeUnknownError) as exc:
        raise MemoryGateAProofOutcomeUnknown("receipt outcome is unknown.") from exc
    result = reconcile_memory_gate_a_receipt(
        app_home=app_home,
        evidence=evidence,
        selection=selection,
        delivery_key=delivery_key,
        payload_digest=payload_digest,
    )
    if (
        result.state != "committed"
        or result.receipt is None
        or result.receipt.receipt_event_id != receipt_event.id
        or result.receipt.payload_digest != payload_digest
    ):
        raise MemoryGateAProofOutcomeUnknown("receipt readback is not exact.")
    try:
        _call_fault(fault, "after_receipt_readback")
    except BaseException as exc:
        raise MemoryGateAProofOutcomeUnknown("receipt readback outcome is unknown.") from exc
    return result.receipt


def _receipt_payload(
    *,
    evidence: MemoryGateAMaterializationEvidence,
    selection: MemoryGateASelection,
    delivery_key: str,
    payload_digest: str,
    acknowledgement_state: str,
) -> dict[str, Any]:
    provider = selection.provider_database.provider
    return {
        "acknowledgement_state": acknowledgement_state,
        "delivery_key": delivery_key,
        "generation": selection.provider_database.generation,
        "materialization_event_id": evidence.materialization_event_id,
        "operation_correlation": evidence.operation_correlation,
        "payload_digest": payload_digest,
        "provider_artifact_digest": provider.artifact_digest,
        "provider_binding_digest": selection.provider_binding_digest,
        "provider_plugin_id": provider.provider_plugin_id,
        "schema_version": 1,
        "store_id": selection.provider_database.store_id,
    }


def _receipt_from_event(
    event: Any,
    *,
    evidence: MemoryGateAMaterializationEvidence,
    selection: MemoryGateASelection,
    delivery_key: str,
    payload_digest: str,
) -> MemoryGateAReceiptEvidence:
    payload = _exact_plain_mapping(
        event.payload,
        frozenset(
            {
                "acknowledgement_state",
                "delivery_key",
                "generation",
                "materialization_event_id",
                "operation_correlation",
                "payload_digest",
                "provider_artifact_digest",
                "provider_binding_digest",
                "provider_plugin_id",
                "schema_version",
                "store_id",
            }
        ),
    )
    acknowledgement_state = payload["acknowledgement_state"]
    if type(acknowledgement_state) is not str or acknowledgement_state not in {
        "committed",
        "already_committed",
    }:
        raise MemoryGateAProofKnownFailure("projection receipt is invalid.")
    expected = _receipt_payload(
        evidence=evidence,
        selection=selection,
        delivery_key=delivery_key,
        payload_digest=payload_digest,
        acknowledgement_state=acknowledgement_state,
    )
    if (
        payload["payload_digest"] != payload_digest
        or dict(payload) != expected
        or event.event_type != MEMORY_GATE_A_RECEIPT_EVENT_TYPE
        or event.source != MEMORY_GATE_A_EVENT_SOURCE
        or event.actor_id is not None
        or type(payload["schema_version"]) is not int
        or payload["schema_version"] != 1
    ):
        raise MemoryGateAProofKnownFailure("projection receipt is invalid.")
    _sha256("delivery_key", payload["delivery_key"])
    _sha256("payload_digest", payload["payload_digest"])
    return MemoryGateAReceiptEvidence(
        receipt_event_id=event.id,
        operation_correlation=payload["operation_correlation"],
        materialization_event_id=payload["materialization_event_id"],
        delivery_key=payload["delivery_key"],
        payload_digest=payload["payload_digest"],
        provider_binding_digest=payload["provider_binding_digest"],
        provider_plugin_id=payload["provider_plugin_id"],
        provider_artifact_digest=payload["provider_artifact_digest"],
        store_id=payload["store_id"],
        generation=payload["generation"],
        acknowledgement_state=acknowledgement_state,
    )


def _require_provider_callable(
    *,
    selection: MemoryGateASelection,
    provider_handler: Callable[[Any, Any], Any],
) -> None:
    current = seal_memory_gate_a_provider_artifact(
        path=selection.provider_artifact.path,
        handler=provider_handler,
        reference=selection.provider_database.provider,
    )
    if current != selection.provider_artifact:
        raise MemoryGateAProofKnownFailure("selected provider artifact changed.")


def _require_provider_transaction_authority(
    *,
    selection: MemoryGateASelection,
    provider_handler: Callable[[Any, Any], Any],
    read_gates: MemoryGateAGateReader,
) -> None:
    _require_provider_callable(
        selection=selection,
        provider_handler=provider_handler,
    )
    _require_open_gate(selection=selection, read_gates=read_gates)


def _require_open_gate(
    *,
    selection: MemoryGateASelection,
    read_gates: MemoryGateAGateReader,
) -> None:
    if not _gate_is_open(selection=selection, read_gates=read_gates):
        raise MemoryGateAProofKnownFailure("memory operation is not authorized.")


def _gate_is_open(
    *,
    selection: MemoryGateASelection,
    read_gates: MemoryGateAGateReader,
) -> bool:
    try:
        snapshot = read_gates()
    except BaseException:
        return False
    if type(snapshot) is not MemoryGateAGateSnapshot:
        return False
    expected = gate_snapshot_for_selection(selection)
    identity_fields = (
        "semantic_plugin_id",
        "semantic_artifact_digest",
        "semantic_handler_selector",
        "proposal_profile_digest",
        "initiator_id",
        "origin",
        "contract_intersection_digest",
        "provider_plugin_id",
        "provider_id",
        "provider_artifact_digest",
        "provider_handler_selector",
        "provider_contract_digest",
        "provider_operation_binding_digest",
        "provider_binding_digest",
        "provider_database_seal_digest",
        "provider_manifest_path_digest",
        "store_id",
        "generation",
    )
    if any(getattr(snapshot, name) != getattr(expected, name) for name in identity_fields):
        return False
    flags = (
        snapshot.permission_allowed,
        snapshot.policy_allowed,
        snapshot.locality_allowed,
        snapshot.trust_allowed,
        snapshot.lifecycle_active,
    )
    return all(type(flag) is bool and flag for flag in flags) and snapshot.suppressed is False


def _require_selected_profile(
    *,
    selection: MemoryGateASelection,
    profile: MemoryGateAProposalProfile,
) -> None:
    if memory_gate_a_proposal_profile_digest(profile) != selection.proposal_profile_digest:
        raise MemoryGateAProofKnownFailure("memory proposal profile changed.")


def _require_completed_provider(
    result: MemoryGateAProviderInvocationResult,
    *,
    unknown_is_possible: bool,
) -> None:
    if result.invocation_state == "outcome_unknown":
        if unknown_is_possible:
            raise MemoryGateAProofOutcomeUnknown("provider database outcome is unknown.")
        raise MemoryGateAProofKnownFailure("provider readiness failed.")
    if result.invocation_state != "completed":
        raise MemoryGateAProofKnownFailure("provider invocation failed.")


def _exact_plain_mapping(value: Any, keys: frozenset[str]) -> Mapping[str, Any]:
    if type(value) not in {dict, _MAPPING_PROXY_TYPE} or frozenset(value) != keys:
        raise MemoryGateAProofKnownFailure("receipt value is invalid.")
    return value


def _digest(value: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical_memory_gate_a_json_bytes(value)).hexdigest()


def _identifier(name: str, value: Any) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or len(value.encode("utf-8")) > 256
        or any(not character.isprintable() for character in value)
    ):
        raise ValueError(f"{name} is invalid.")
    return value


def _sha256(name: str, value: Any) -> str:
    if (
        type(value) is not str
        or len(value) != 71
        or not value.startswith("sha256:")
        or any(character not in "0123456789abcdef" for character in value[7:])
    ):
        raise ValueError(f"{name} is invalid.")
    return value


def _call_fault(fault: Callable[[str], None] | None, stage: str) -> None:
    if fault is not None:
        fault(stage)
