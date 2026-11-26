"""Detached host planning inputs with fresh, separately owned source facts.

The fixed subset is raw Core data. Source counts are ephemeral observations,
never covered by a claim that the Core clock tracks arbitrary native payloads.
No runtime/provider object, session, callback or authorization verdict crosses
this boundary.
"""

from dataclasses import dataclass

from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionRecord
from branespace.kernel.domain.extensions.relevance_declarations import (
    MAX_ACTIVATED_RELEVANCE_SOURCES,
    MAX_SEMANTIC_FACETS,
)
from branespace.kernel.domain.extensions.runtime import Job
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.relevance.message_source import (
    MAX_MESSAGE_SOURCE_PAGE,
    MESSAGE_SOURCE_AUTHORITY_ID,
    MESSAGE_SOURCE_CORPUS_ID,
    MESSAGE_SOURCE_PLUGIN_ID,
    MessageRelevanceChange,
    MessageRelevanceSource,
)
from branespace.kernel.domain.substrate.connections import (
    ConnectionDefaultRecord,
    ConnectionRecord,
    validate_connection_type_id,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.extensions.plugins import PluginActivationCurrentFacts
from branespace.kernel.ports.governance.authority_storage import (
    RuntimeAuthorityFacts,
    RuntimeAuthorityRequest,
)
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorIndexCapability
from branespace.kernel.ports.relevance.projection_current import ProjectionOperationCurrentRequest
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)


@dataclass(frozen=True, slots=True, repr=False)
class ProjectionPlanningMessageRequest:
    """Exact bounded live text dependencies; no provider callback or material body."""

    message_ids: tuple[str, ...]
    growth_after_revision: int | None = None

    def __post_init__(self):
        if (
            type(self.message_ids) is not tuple
            or len(self.message_ids) > MAX_MESSAGE_SOURCE_PAGE
            or any(type(value) is not str or not value for value in self.message_ids)
            or tuple(sorted(set(self.message_ids))) != self.message_ids
            or self.growth_after_revision is not None
            and (
                type(self.growth_after_revision) is not int
                or not 0 <= self.growth_after_revision <= 2**63 - 1
            )
        ):
            raise ValueError("Projection text selectors are invalid.")


@dataclass(frozen=True, slots=True, repr=False)
class ProjectionPlanningCurrentRequest:
    """Complete selectors for revalidating one captured maintenance Job.

    Activation IDs include every source-catalog declaration that participates in
    global catalog validation, plus the exact planner, model and connection
    contract owners. Declaration identities select counts, not native tables.
    Source facet multiplication and all route policy stay with the host planner.
    """

    history: CoreHistoryAdmission
    principal: PrincipalScope
    record: RelevanceHostProjectionCoordinationRecord
    authority: RuntimeAuthorityRequest
    activation_plugin_ids: tuple[str, ...]
    declaration_identities: tuple[tuple[str, str], ...] = ()
    operation: ProjectionOperationCurrentRequest | None = None
    connection_type_id: str | None = None
    messages: ProjectionPlanningMessageRequest | None = None

    def __post_init__(self):
        if (
            type(self.history) is not CoreHistoryAdmission
            or type(self.principal) is not PrincipalScope
            or type(self.record) is not RelevanceHostProjectionCoordinationRecord
            or type(self.authority) is not RuntimeAuthorityRequest
            or self.authority.history != self.history
            or self.authority.include_identity is not True
            or self.authority.permission_request is not None
            or type(self.activation_plugin_ids) is not tuple
            or not 1 <= len(self.activation_plugin_ids) <= MAX_ACTIVATED_RELEVANCE_SOURCES + 3
            or any(type(value) is not str or not value for value in self.activation_plugin_ids)
            or tuple(sorted(set(self.activation_plugin_ids))) != self.activation_plugin_ids
            or not set(self.authority.settings_plugin_ids) <= set(self.activation_plugin_ids)
            or type(self.declaration_identities) is not tuple
            or len(self.declaration_identities) > MAX_SEMANTIC_FACETS
            or any(
                type(pair) is not tuple
                or len(pair) != 2
                or any(type(value) is not str or not value for value in pair)
                for pair in self.declaration_identities
            )
            or tuple(sorted(set(self.declaration_identities))) != self.declaration_identities
        ):
            raise ValueError("Projection planning selectors are unavailable.")
        self.authority.__post_init__()
        self.principal.__post_init__()
        self.record.__post_init__()
        if self.operation is not None:
            if (
                type(self.operation) is not ProjectionOperationCurrentRequest
                or self.operation.record != self.record
                or self.operation.grant is not None
                and self.operation.grant not in self.authority.scoped_grants
            ):
                raise ValueError("Projection planning operation belongs to another Job.")
            self.operation.__post_init__()
        if self.connection_type_id is not None:
            validate_connection_type_id(self.connection_type_id)
        source = self.record.authorization.payload
        if source["source_plugin_id"] not in self.activation_plugin_ids:
            raise ValueError("Projection planning omits its source activation.")
        coordinate = source["source_authority_id"], source["source_corpus_id"]
        if coordinate == (MESSAGE_SOURCE_AUTHORITY_ID, MESSAGE_SOURCE_CORPUS_ID):
            if (
                source["source_plugin_id"] != MESSAGE_SOURCE_PLUGIN_ID
                or self.declaration_identities
            ):
                raise ValueError("Message planning has foreign declaration selectors.")
        elif coordinate == ("kernel.domain_records/core_local", "kernel.domain_records"):
            if not self.declaration_identities:
                raise ValueError("Record planning requires exact declaration selectors.")
        else:
            raise ValueError("Projection planning source is not Core-owned.")
        if self.messages is not None:
            if (
                type(self.messages) is not ProjectionPlanningMessageRequest
                or not self.message_source
            ):
                raise ValueError("Projection text selectors require the canonical message source.")
            self.messages.__post_init__()

    @property
    def message_source(self):
        source = self.record.authorization.payload
        return (source["source_authority_id"], source["source_corpus_id"]) == (
            MESSAGE_SOURCE_AUTHORITY_ID,
            MESSAGE_SOURCE_CORPUS_ID,
        )


@dataclass(frozen=True, slots=True, repr=False)
class ProjectionPlanningFixedFacts:
    """Only fixed Core tables; suitable for bounded selected-owner retention."""

    request: ProjectionPlanningCurrentRequest
    authority: RuntimeAuthorityFacts
    activations: tuple[PluginActivationCurrentFacts, ...]
    durable: RelevanceHostProjectionCoordinationRecord | None
    frozen: RelevanceHostProjectionCoordinationRecord | None
    job: Job | None
    promoted: RelevanceHostProjectionCoordinationRecord | None
    abandoned: Event | None
    connection_default: ConnectionDefaultRecord | None
    connection: ConnectionRecord | None

    def __post_init__(self):
        if (
            type(self.request) is not ProjectionPlanningCurrentRequest
            or type(self.authority) is not RuntimeAuthorityFacts
            or self.authority.request != self.request.authority
            or type(self.activations) is not tuple
            or any(type(value) is not PluginActivationCurrentFacts for value in self.activations)
        ):
            raise ValueError("Projection planning fixed evidence is invalid.")
        ids = tuple(value.lifecycle.plugin_id for value in self.activations)
        if len(set(ids)) != len(ids) or not set(ids) <= set(self.request.activation_plugin_ids):
            raise ValueError("Projection planning activation evidence changed selectors.")
        for value, expected in (
            (self.durable, RelevanceHostProjectionCoordinationRecord),
            (self.frozen, RelevanceHostProjectionCoordinationRecord),
            (self.job, Job),
            (self.promoted, RelevanceHostProjectionCoordinationRecord),
            (self.abandoned, Event),
            (self.connection_default, ConnectionDefaultRecord),
            (self.connection, ConnectionRecord),
        ):
            if value is not None and type(value) is not expected:
                raise ValueError("Projection planning fixed record has an invalid type.")
        if (
            self.durable is not None
            and self.durable.job_id != self.request.record.job_id
            or self.job is not None
            and self.job.id != self.request.record.job_id
            or self.connection_default is not None
            and self.connection_default.connection_type_id != self.request.connection_type_id
            or self.connection is not None
            and (
                self.connection_default is None
                or self.connection.connection_id != self.connection_default.connection_id
            )
            or self.abandoned is not None
            and (
                self.request.operation is None
                or self.request.operation.mode != "abandon_generation"
            )
        ):
            raise ValueError("Projection planning fixed evidence belongs to another selector.")
        wanted = self.request.record.authorization.payload
        for value in (self.frozen, self.promoted):
            if value is not None and any(
                value.authorization.payload[name] != wanted[name]
                for name in ("source_authority_id", "source_corpus_id", "source_plugin_id")
            ):
                raise ValueError("Projection planning source coordination changed selectors.")
        if self.promoted is not None and any(
            self.promoted.authorization.payload[name] != wanted[name]
            for name in ("provider_id", "provider_plugin_id")
        ):
            raise ValueError("Projection planning promoted provider changed selectors.")


@dataclass(frozen=True, slots=True, repr=False)
class ProjectionPlanningSourceFacts:
    """Fresh source watermark/counts from the fixed facts' exact native snapshot."""

    corpus_revision: int
    source_event_sequence: int
    counts: tuple[int, ...]
    messages: tuple[tuple[str, MessageRelevanceSource | None], ...] = ()
    conversations: tuple[tuple[str, AgentSessionRecord | None], ...] = ()
    growth: tuple[MessageRelevanceChange, ...] = ()
    index_capabilities: tuple[NativeVectorIndexCapability, ...] = ()

    def __post_init__(self):
        if (
            type(self.counts) is not tuple
            or not 1 <= len(self.counts) <= MAX_SEMANTIC_FACETS
            or any(
                type(value) is not int or not 0 <= value <= 2**63 - 1
                for value in (self.corpus_revision, self.source_event_sequence, *self.counts)
            )
        ):
            raise ValueError("Projection planning source evidence is invalid.")
        for pairs, expected, identity in (
            (self.messages, MessageRelevanceSource, "message_id"),
            (self.conversations, AgentSessionRecord, "conversation_id"),
        ):
            if (
                type(pairs) is not tuple
                or len(pairs) > MAX_MESSAGE_SOURCE_PAGE
                or any(type(pair) is not tuple or len(pair) != 2 for pair in pairs)
                or any(
                    type(key) is not str
                    or not key
                    or value is not None
                    and (type(value) is not expected or getattr(value, identity) != key)
                    for key, value in pairs
                )
                or tuple(key for key, _ in pairs) != tuple(sorted({key for key, _ in pairs}))
            ):
                raise ValueError("Projection text evidence changed selectors.")
        if (
            type(self.growth) is not tuple
            or len(self.growth) > MAX_MESSAGE_SOURCE_PAGE
            or any(type(value) is not MessageRelevanceChange for value in self.growth)
            or type(self.index_capabilities) is not tuple
            or len(self.index_capabilities) > 8
            or any(
                type(value) is not NativeVectorIndexCapability for value in self.index_capabilities
            )
        ):
            raise ValueError("Projection source growth or index evidence is invalid.")


@dataclass(frozen=True, slots=True, repr=False)
class ProjectionPlanningCurrentFacts:
    fixed: ProjectionPlanningFixedFacts
    source: ProjectionPlanningSourceFacts | None

    def __post_init__(self):
        if (
            type(self.fixed) is not ProjectionPlanningFixedFacts
            or self.source is not None
            and (
                type(self.source) is not ProjectionPlanningSourceFacts
                or len(self.source.counts)
                != (
                    1
                    if self.fixed.request.message_source
                    else len(self.fixed.request.declaration_identities)
                )
            )
        ):
            raise ValueError("Projection planning observation is incomplete.")
        if self.source is not None:
            selectors = self.fixed.request.messages
            if tuple(key for key, _ in self.source.messages) != (
                () if selectors is None else selectors.message_ids
            ):
                raise ValueError("Projection message evidence is incomplete.")
            if tuple(key for key, _ in self.source.conversations) != tuple(
                sorted(
                    {
                        value.conversation_id
                        for _, value in self.source.messages
                        if value is not None
                    }
                )
            ):
                raise ValueError("Projection private ownership evidence changed selectors.")
