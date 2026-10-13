"""Private Run custody for acquired artifact versions and exact model disclosure.

Acquisition, human review and provider dispatch retain their existing owners.
This owner admits an acknowledged byte snapshot into the canonical artifact
graph, then releases only separately approved versions to the bound model.
It never opens a caller-selected path or infers an artifact from tool text.
"""

from __future__ import annotations

import base64
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from threading import get_ident
from typing import Any, NoReturn

from branespace.app.services.artifacts.commands import (
    validate_artifact_content,
    validate_artifact_display_name,
    validate_artifact_media_type,
)
from branespace.app.services.artifacts.publication import (
    record_artifact_graph_in_current_transaction,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_EVENT_SOURCE,
    CORE_CONVERSATION_TURN_BRANE_TYPE,
    AgentSessionTurnAttachment,
)
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceAuthorityError
from branespace.kernel.domain.models.model_inference_contextual import (
    MAX_CONTEXTUAL_ARTIFACT_AGGREGATE_BYTES,
    MAX_CONTEXTUAL_ARTIFACTS,
    ContextualModelInferenceRequest,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.domain.substrate.objects import ObjectId, ObjectStoreIntegrityError
from branespace.kernel.domain.tools.agent.values.primitives import (
    require_correlation_id,
    require_digest,
    require_identifier,
)
from branespace.kernel.ports.governance.resource_ownership import ResourceOwnershipStore
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionOutcomeUnknownError,
    TransactionScope,
)
from branespace.kernel.services.branes.identity_facts import require_relation_fact
from branespace.kernel.services.branes.resource_ownership import record_resource_ownership
from branespace.kernel.services.branes.service import BraneRegistryService

ARTIFACT_ACQUIRED_EVENT = "kernel.conversation.turn.artifact_acquired"
ARTIFACT_DISCLOSURE_ADMITTED_EVENT = "kernel.conversation.turn.artifact_disclosure_admitted"
ACQUIRED_ARTIFACT_RELATION = "core.conversation.turn.acquired_artifact_version"


class RunArtifactCustodyUnavailable(RuntimeError):
    """A fixed, content-free refusal with no new model disclosure."""


@dataclass(frozen=True, slots=True)
class RunArtifactCustodyIdentity:
    turn_id: str
    job_id: str
    run_id: str
    worker_generation_id: str
    binding_digest: str
    model_scope_schema_id: str
    model_scope_digest: str
    actor_id: str

    def __post_init__(self) -> None:
        for value in (self.turn_id, self.job_id, self.run_id, self.worker_generation_id):
            require_correlation_id(value)
        require_digest(self.binding_digest)
        require_identifier(self.model_scope_schema_id)
        require_digest(self.model_scope_digest)
        require_identifier(self.actor_id)


@dataclass(frozen=True, slots=True)
class AcquiredRunArtifact:
    position: int
    artifact_id: str
    artifact_version_id: str
    content_object_id: str
    display_name: str
    media_type: str
    size_bytes: int
    acquisition_operation_id: str
    source_binding_digest: str
    acquisition_event_id: str
    relation_id: str

    def __post_init__(self) -> None:
        self.attachment()
        require_correlation_id(self.acquisition_operation_id)
        require_correlation_id(self.acquisition_event_id)
        require_correlation_id(self.relation_id)
        require_digest(self.source_binding_digest)

    def attachment(self) -> AgentSessionTurnAttachment:
        return AgentSessionTurnAttachment(
            **{key: getattr(self, key) for key in AgentSessionTurnAttachment.__dataclass_fields__}
        )

    def worker_metadata(self) -> Mapping[str, Any]:
        return freeze_json_like(
            {
                "artifact_id": self.artifact_id,
                "version_id": self.artifact_version_id,
                "display_name": self.display_name,
                "media_type": self.media_type,
                "content_size_bytes": self.size_bytes,
            }
        )


class RunArtifactCustody:
    """Host-only, thread-affine acquisition and disclosure custody for one Run.

    Verification closures are composed by the host, never contributed by a
    plugin. Currentness proves the canonical turn/Run association, worker,
    binding and live authority. Resource authority supplies the originating
    conversation's private owner in that same writer. Acquisition proves the
    settled source operation; disclosure proves the consumed exact approval and
    its continued authority. A committed owned graph
    is not itself disclosure consent, and closing custody never deletes it.
    """

    def __init__(
        self,
        *,
        home: Path,
        connection: Any = None,
        transactions: ScopedTransactionManager | None = None,
        storage,
        expected_history=None,
        identity: RunArtifactCustodyIdentity,
        initial_artifacts: tuple[Mapping[str, Any], ...],
        require_current: Callable[[TransactionScope], None],
        require_acquisition: Callable[[TransactionScope, str, str, str, int], None],
        require_disclosure: Callable[[TransactionScope, AcquiredRunArtifact, str], None],
        require_artifact_authority: Callable[[], tuple[ResourceOwnershipStore, PrincipalScope]],
    ) -> None:
        if (
            type(identity) is not RunArtifactCustodyIdentity
            or (transactions is not None or connection is not None or expected_history is None)
            or type(initial_artifacts) is not tuple
            or any(
                not callable(item)
                for item in (
                    require_current,
                    require_acquisition,
                    require_disclosure,
                    require_artifact_authority,
                )
            )
        ):
            raise RunArtifactCustodyUnavailable("artifact_custody_binding_invalid")
        self.identity = identity
        self._home, self._connection = Path(home), connection
        self._storage, self._expected_history = storage, expected_history
        self._transactions = storage.transactions
        storage.history.require_current(expected_history)
        self._initial = _validated_blocks(initial_artifacts)
        if len({item["artifact_version_id"] for item in self._initial}) != len(self._initial):
            raise RunArtifactCustodyUnavailable("artifact_custody_initial_duplicates")
        self._require_current = require_current
        self._require_acquisition = require_acquisition
        self._require_disclosure = require_disclosure
        self._require_artifact_authority = require_artifact_authority
        self._ownership = None
        self._principal_scope = None
        self._events = storage.events
        if any(
            event.event_type in {ARTIFACT_ACQUIRED_EVENT, ARTIFACT_DISCLOSURE_ADMITTED_EVENT}
            and event.payload.get("run_id") == identity.run_id
            for event in self._events.list_events_for_job_or_run(
                job_id=identity.job_id,
                run_id=identity.run_id,
            )
        ):
            # Durable provenance survives custody loss; it never recreates the
            # lost one-use approval, worker, or model-disclosure authority.
            raise RunArtifactCustodyUnavailable("artifact_custody_cannot_resume")
        self._relations = storage.relations
        self._branes = storage.branes
        self._registry = BraneRegistryService(
            branes=self._branes,
            relations=self._relations,
            events=self._events,
            transactions=self._transactions,
        )
        self._objects = LocalObjectStore(root=self._home / "objects")
        self._owner_thread = get_ident()
        self._closed = False
        self._operations: set[str] = set()
        self._acquired: dict[str, AcquiredRunArtifact] = {}
        self._disclosures: dict[str, tuple[str, str]] = {}

    @property
    def maximum_acquisition_bytes(self) -> int:
        """Bound the provider read before acquisition; this grants no authority."""
        self._check()
        self._require_budget(extra_count=1)
        remaining = MAX_CONTEXTUAL_ARTIFACT_AGGREGATE_BYTES - (
            sum(item["size_bytes"] for item in self._initial)
            + sum(item.size_bytes for item in self._acquired.values())
        )
        if remaining <= 0:
            raise RunArtifactCustodyUnavailable("artifact_custody_capacity_exceeded")
        return remaining

    def require_model_binding(
        self,
        *,
        connection,
        transactions,
        home,
        identity,
        model_scope,
        initial_artifacts,
        storage,
        expected_history=None,
    ) -> None:
        self._check()
        if (
            connection is not self._connection
            or transactions is not self._transactions
            or storage is not self._storage
            or expected_history != self._expected_history
            or Path(home) != self._home
            or (
                identity.job_id,
                identity.run_id,
                identity.worker_generation_id,
                identity.binding_digest,
                identity.agent_provider_plugin_id,
            )
            != (
                self.identity.job_id,
                self.identity.run_id,
                self.identity.worker_generation_id,
                self.identity.binding_digest,
                self.identity.actor_id,
            )
            or model_scope.schema_id != self.identity.model_scope_schema_id
            or model_scope.digest != self.identity.model_scope_digest
            or initial_artifacts != self._initial
        ):
            raise RunArtifactCustodyUnavailable("artifact_custody_model_substituted")
        storage.history.require_current(expected_history)

    def admit_acquired(
        self,
        *,
        content: bytes,
        display_name: str,
        media_type: str,
        acquisition_operation_id: str,
        source_binding_digest: str,
    ) -> AcquiredRunArtifact:
        from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
            runtime_currentness_transaction,
        )

        self._check()
        content = validate_artifact_content(content)
        # Empty files cannot satisfy the existing contextual model contract.
        if not content:
            raise RunArtifactCustodyUnavailable("artifact_custody_empty_content")
        display_name = validate_artifact_display_name(display_name)
        media_type = validate_artifact_media_type(media_type)
        require_correlation_id(acquisition_operation_id)
        require_digest(source_binding_digest)
        self._require_budget(extra_bytes=len(content), extra_count=1)
        if acquisition_operation_id in self._operations:
            raise RunArtifactCustodyUnavailable("artifact_acquisition_already_observed")
        self._operations.add(acquisition_operation_id)
        try:
            with runtime_currentness_transaction(self._transactions) as scope:
                self._current(scope)
                self._require_acquisition(
                    scope,
                    acquisition_operation_id,
                    source_binding_digest,
                    ObjectId.from_bytes(content).value,
                    len(content),
                )
                stored = self._objects.put(content)
                graph = record_artifact_graph_in_current_transaction(
                    registry=self._registry,
                    scope=scope,
                    stored_object=stored,
                    actor_id=self.identity.actor_id,
                )
                record_resource_ownership(
                    registry=self._registry,
                    ownership=self._ownership,
                    transaction_scope=scope,
                    principal_scope=self._principal_scope,
                    resource_id=graph.artifact.id,
                    actor_id=self.identity.actor_id,
                )
                relation = self._registry.create_relation_in_current_transaction(
                    scope=scope,
                    relation_type=ACQUIRED_ARTIFACT_RELATION,
                    participants=self._participants(
                        graph.artifact.id,
                        graph.version.id,
                        stored.object_id.value,
                    ),
                    actor_id=self.identity.actor_id,
                )
                metadata = {
                    "position": len(self._initial) + len(self._acquired) + 1,
                    "artifact_id": graph.artifact.id,
                    "artifact_version_id": graph.version.id,
                    "content_object_id": stored.object_id.value,
                    "display_name": display_name,
                    "media_type": media_type,
                    "size_bytes": stored.size_bytes,
                    "acquisition_operation_id": acquisition_operation_id,
                    "source_binding_digest": source_binding_digest,
                    "relation_id": relation.id,
                }
                event = self._events.append(
                    event_type=ARTIFACT_ACQUIRED_EVENT,
                    actor_id=self.identity.actor_id,
                    source=AGENT_SESSION_TURN_EVENT_SOURCE,
                    payload=self._event_payload(metadata),
                )
                acquired = AcquiredRunArtifact(**metadata, acquisition_event_id=event.id)
        except TransactionOutcomeUnknownError:
            self._closed = True
            raise
        self._acquired[acquired.artifact_version_id] = acquired
        return acquired

    def admit_disclosure(self, artifact_version_id: str, *, approval_id: str) -> None:
        from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
            runtime_currentness_transaction,
        )

        self._check()
        require_correlation_id(approval_id)
        acquired = self._acquired.get(artifact_version_id)
        if acquired is None or artifact_version_id in self._disclosures:
            raise RunArtifactCustodyUnavailable("artifact_disclosure_selection_invalid")
        try:
            with runtime_currentness_transaction(self._transactions) as scope:
                self._current(scope)
                self._materialize_acquired(acquired)
                self._require_disclosure(scope, acquired, approval_id)
                event = self._events.append(
                    event_type=ARTIFACT_DISCLOSURE_ADMITTED_EVENT,
                    actor_id=self.identity.actor_id,
                    source=AGENT_SESSION_TURN_EVENT_SOURCE,
                    payload=self._disclosure_payload(acquired, approval_id),
                )
        except TransactionOutcomeUnknownError:
            self._closed = True
            raise
        self._disclosures[artifact_version_id] = (approval_id, event.id)

    def materialize_for_model(self, *, scope: TransactionScope) -> tuple[Mapping[str, Any], ...]:
        self._current(scope)
        self._require_budget()
        blocks = list(self._initial)
        for version_id, (approval_id, event_id) in self._disclosures.items():
            acquired = self._acquired[version_id]
            event = self._events.get_event(event_id)
            self._require_event(
                event,
                ARTIFACT_DISCLOSURE_ADMITTED_EVENT,
                self._disclosure_payload(acquired, approval_id),
            )
            self._require_disclosure(scope, acquired, approval_id)
            blocks.append(self._materialize_acquired(acquired))
        return _validated_blocks(tuple(blocks))

    def require_model_inputs_current(
        self,
        *,
        scope: TransactionScope,
        artifacts: tuple[Mapping[str, Any], ...],
    ) -> None:
        if artifacts != self.materialize_for_model(scope=scope):
            raise RunArtifactCustodyUnavailable("artifact_model_input_changed")

    def close(self) -> None:
        if get_ident() != self._owner_thread:
            raise RunArtifactCustodyUnavailable("artifact_custody_wrong_thread")
        self._closed = True
        self._initial = ()
        self._acquired.clear()
        self._disclosures.clear()

    def _check(self) -> None:
        if self._closed or get_ident() != self._owner_thread:
            raise RunArtifactCustodyUnavailable("artifact_custody_unavailable")

    def _current(self, scope) -> None:
        self._check()
        self._storage.require_participants(scope)
        self._storage.history.require_current(self._expected_history, scope=scope)
        self._require_current(scope)
        try:
            ownership, principal = self._require_artifact_authority()
            if ownership is not self._storage.ownership:
                raise ValueError
            if type(principal) is not PrincipalScope or (
                self._principal_scope is not None and self._principal_scope != principal
            ):
                raise ValueError
            ownership.require_private_scope(principal)
        except TransactionOutcomeUnknownError:
            raise
        except Exception:
            raise RunArtifactCustodyUnavailable("artifact_custody_owner_unavailable") from None
        self._ownership, self._principal_scope = ownership, principal
        turn = self._branes.get_brane(self.identity.turn_id)
        if turn is None or turn.brane_type != CORE_CONVERSATION_TURN_BRANE_TYPE:
            raise RunArtifactCustodyUnavailable("artifact_custody_turn_unavailable")

    def _require_budget(self, *, extra_bytes=0, extra_count=0) -> None:
        count = len(self._initial) + len(self._acquired) + extra_count
        size = (
            sum(item["size_bytes"] for item in self._initial)
            + sum(item.size_bytes for item in self._acquired.values())
            + extra_bytes
        )
        if count > MAX_CONTEXTUAL_ARTIFACTS or size > MAX_CONTEXTUAL_ARTIFACT_AGGREGATE_BYTES:
            raise RunArtifactCustodyUnavailable("artifact_custody_capacity_exceeded")

    def _materialize_acquired(self, acquired) -> Mapping[str, Any]:
        from branespace.app.services.agents.sessions.contracts.errors import AgentSessionConflict

        metadata = asdict(acquired)
        del metadata["acquisition_event_id"]
        acquired_event = self._events.get_event(acquired.acquisition_event_id)
        self._require_event(
            acquired_event,
            ARTIFACT_ACQUIRED_EVENT,
            self._event_payload(metadata),
        )
        relation = self._relations.get_relation(acquired.relation_id)
        try:
            relation_event = (
                None if relation is None else self._events.get_event(relation.source_event_id)
            )
            require_relation_fact(
                relation,
                relation_event,
                relation_type=ACQUIRED_ARTIFACT_RELATION,
                participants=self._participants(
                    acquired.artifact_id,
                    acquired.artifact_version_id,
                    acquired.content_object_id,
                ),
            )
            if relation_event.sequence >= acquired_event.sequence:
                raise ResourceAuthorityError("Acquired artifact relation follows publication.")
        except ResourceAuthorityError:
            raise RunArtifactCustodyUnavailable("artifact_acquisition_graph_unavailable") from None
        try:
            if self._ownership.get_owned(acquired.artifact_id, self._principal_scope) is None:
                raise ResourceAuthorityError("Acquired artifact ownership is unavailable.")
            from branespace.app.services.artifacts.graph import require_owned_artifact_version

            graph_sequence = require_owned_artifact_version(
                self._storage,
                self._principal_scope,
                artifact_id=acquired.artifact_id,
                version_id=acquired.artifact_version_id,
                content_object_id=acquired.content_object_id,
            )
            if graph_sequence >= relation_event.sequence:
                raise ResourceAuthorityError("Acquired artifact relation precedes its graph.")
            content = self._objects.get_bounded(
                ObjectId(acquired.content_object_id),
                max_bytes=acquired.size_bytes,
            )
        except OSError, ObjectStoreIntegrityError, AgentSessionConflict, ResourceAuthorityError:
            raise RunArtifactCustodyUnavailable(
                "artifact_acquisition_content_unavailable"
            ) from None
        if content is None or len(content) != acquired.size_bytes:
            raise RunArtifactCustodyUnavailable("artifact_acquisition_content_unavailable")
        return _artifact_block(acquired, content)

    def _participants(self, artifact_id, version_id, object_id):
        return tuple(
            RelationParticipant(role=role, target_type=kind, target_id=value, position=index)
            for index, (role, kind, value) in enumerate(
                (
                    ("turn", RelationTargetType.BRANE, self.identity.turn_id),
                    ("artifact", RelationTargetType.BRANE, artifact_id),
                    ("version", RelationTargetType.BRANE, version_id),
                    ("content", RelationTargetType.OBJECT, object_id),
                ),
                1,
            )
        )

    def _event_payload(self, metadata):
        return {"schema_version": 1, **asdict(self.identity), "artifact": metadata}

    def _disclosure_payload(self, acquired, approval_id):
        return self._event_payload(
            {
                "artifact_id": acquired.artifact_id,
                "artifact_version_id": acquired.artifact_version_id,
                "content_object_id": acquired.content_object_id,
                "size_bytes": acquired.size_bytes,
                "acquisition_event_id": acquired.acquisition_event_id,
                "approval_id": approval_id,
            }
        )

    def _require_event(self, event, event_type, payload):
        if (
            event is None
            or event.event_type != event_type
            or event.source != AGENT_SESSION_TURN_EVENT_SOURCE
            or event.actor_id != self.identity.actor_id
            or event.payload != payload
        ):
            raise RunArtifactCustodyUnavailable("artifact_custody_evidence_unavailable")

    def __repr__(self) -> str:
        return "<RunArtifactCustody redacted>"

    def __reduce__(self) -> NoReturn:
        raise TypeError("Run artifact custody is nonserializable.")

    def __copy__(self) -> NoReturn:
        raise TypeError("Run artifact custody is noncopyable.")

    def __deepcopy__(self, _memo) -> NoReturn:
        raise TypeError("Run artifact custody is noncopyable.")


def _artifact_block(acquired: AcquiredRunArtifact, content: bytes) -> Mapping[str, Any]:
    metadata = asdict(acquired.attachment())
    del metadata["position"]
    return freeze_json_like(
        {
            "type": "artifact",
            **metadata,
            "encoding": "base64",
            "data": base64.b64encode(content).decode("ascii"),
        }
    )


def _validated_blocks(blocks):
    if not blocks:
        return ()
    return ContextualModelInferenceRequest(
        {
            "schema_version": 1,
            "input": [{"type": "text", "text": "artifact custody validation"}, *blocks],
        }
    ).artifact_inputs
