"""Canonical conversation custody for one independently admitted routing attempt."""

from dataclasses import dataclass

from branespace.app.services.agents.routing_profiles.authority import (
    compaction_grants,
    compaction_grants_for_selection,
    compaction_record,
    require_routing_profile_authority,
    routing_grant_states,
    routing_profile_grant_requests,
)
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
)
from branespace.app.services.models.context.journal import _require_owned
from branespace.app.services.models.context.sources import read_context_source
from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.compaction import CompactionCancelled


@dataclass(frozen=True, slots=True)
class RoutingContextOwner:
    storage_provider: object
    principal: object
    conversation_id: str
    attempt_id: str
    profile: object
    binding: object
    generation_id: str
    progress_sink: object = None

    @property
    def model_id(self):
        return self.binding.classifier.model_id

    @property
    def journal_parent(self):
        return {"routing_attempt_id": self.attempt_id}

    def require_current(self):
        self.binding.require_runtime_current(self.binding.home, self.binding.source_roots)
        with self.storage_provider.session(readonly=True) as session, session.read_snapshot():
            return self.require_in_session(session)

    def require_in_session(self, session, *, scope=None):
        session.require_coherent_read()
        if require_personal_scope(session) != self.principal:
            raise ContextBudgetError("routing context principal changed")
        _require_owned(session, self.conversation_id, self.principal, "core.conversation")
        attempt = session.routing_attempts.get(self.attempt_id)
        if attempt is None or attempt.cancellation_requested:
            raise CompactionCancelled("routing context cancelled")
        if (
            attempt.state not in {"reserved", "classifying"}
            or attempt.session_id != self.conversation_id
            or attempt.router_profile_id != self.profile.profile_id
            or attempt.router_profile_revision != self.profile.revision
            or session.routing_profiles.get(self.profile.profile_id) != self.profile
        ):
            raise ContextBudgetError("routing context binding changed")
        self.binding.require_session_current(session, scope=scope)
        require_routing_profile_authority(
            session.scoped_permissions, record=self.profile, binding=self.binding
        )
        record = compaction_record(self.profile, self.binding)
        if record is None:
            raise ContextBudgetError("deterministic routing has no model context")
        grants, _ = compaction_grants(record, self.binding.runtime, session)
        if any(
            grant is None or grant.status.value != "active"
            for grant, _ in routing_grant_states(session.scoped_permissions, grants)
        ):
            raise ContextBudgetError("routing context permission required")
        return record

    def read_source(self, session, source, *, scope=None):
        return read_context_source(self, session, source, scope=scope)

    def compaction_record(self):
        record = compaction_record(self.profile, self.binding)
        if record is None:
            raise ContextBudgetError("deterministic routing has no model context")
        return record

    def currentness_selector(self):
        from branespace.kernel.ports.models.currentness import RoutingContextSelector

        return RoutingContextSelector(self.attempt_id, self.profile, self.generation_id)

    def currentness_grants(self, selection):
        compact, _ = compaction_grants_for_selection(self.compaction_record(), selection)
        return (
            *routing_profile_grant_requests(record=self.profile, binding=self.binding),
            *compact,
        )

    def require_closed_facts(self, facts):
        from branespace.app.services.models.context.provider import _require_scoped_context_grant
        from branespace.app.services.models.context.sources import _require_context_owner_facts
        from branespace.kernel.ports.models.currentness import RoutingContextFacts

        _require_context_owner_facts(self, facts, self.currentness_selector())
        if type(facts.owner) is not RoutingContextFacts:
            raise ContextBudgetError("routing context owner facts changed")
        attempt = facts.owner.attempt
        if attempt is None or attempt.cancellation_requested:
            raise CompactionCancelled("routing context cancelled")
        if (
            attempt.attempt_id != self.attempt_id
            or attempt.state not in {"reserved", "classifying"}
            or attempt.session_id != self.conversation_id
            or attempt.router_profile_id != self.profile.profile_id
            or attempt.router_profile_revision != self.profile.revision
            or facts.owner.profile != self.profile
        ):
            raise ContextBudgetError("routing context binding changed")
        publication = self.binding.runtime._publication_metadata
        if (
            publication is None or publication.storage_provider is not self.storage_provider
            or publication.home != self.binding.home or publication.history != facts.history
            or publication.cursor not in facts.request.authority.runtime_cursors
        ):
            raise ContextBudgetError("routing context publication changed")
        settings = dict(facts.authority.settings)
        if self.binding.plugin_id not in settings:
            raise ContextBudgetError("routing context settings unavailable")
        snapshot = settings[self.binding.plugin_id]
        if (
            (None if snapshot is None else snapshot.revision) != self.binding.settings_revision
            or snapshot is not None and (
                snapshot.manifest_digest != self.binding.manifest_digest
                or snapshot.settings != self.binding.plugin_settings["settings"]
            )
        ):
            raise ContextBudgetError("routing context settings changed")
        for _, request, _, _ in routing_profile_grant_requests(record=self.profile, binding=self.binding):
            _require_scoped_context_grant(facts.authority, request.grant, request.authority_scope)
        return self.compaction_record()

    def require_compaction_grants(self, facts, selection):
        from branespace.app.services.models.context.provider import _require_scoped_context_grant

        requests, _ = compaction_grants_for_selection(self.compaction_record(), selection)
        for _, request, _, _ in requests:
            _require_scoped_context_grant(facts.authority, request.grant, request.authority_scope)

    def validate_source(self, session, scope, source):
        session.require_participants(scope)
        self.read_source(session, source, scope=scope)


_ROUTING_PROFILE_AUTHORITY = RoutingContextOwner.require_in_session
