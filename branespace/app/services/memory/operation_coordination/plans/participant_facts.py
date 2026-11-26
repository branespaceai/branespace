"""Closed participant inspection; callback-bearing reads keep their original owner."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
from threading import get_ident
from uuid import uuid4

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.management.settings.commands import (
    _resolve_activated_plugin_settings_schema_from_facts,
)
from branespace.app.services.extensions.runtime.mounted.observations import (
    RuntimePublicationObservation,
)
from branespace.app.services.memory.operation_authority.authority_checks import (
    _MemoryAuthorityRead,
    _MemoryOperationAuthorityInspectionState,
)
from branespace.app.services.models.embedding.currentness import _EmbeddingDefinitionObservation
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest
from branespace.kernel.ports.memory.currentness import (
    MemoryParticipantFacts,
    MemoryParticipantFactsRequest,
)

from .models import _plan_unavailable

FULL_READ_REQUIRED = object()


class _MemoryParticipantObservation:
    """Exact raw inputs consumed only by this immediate, synchronous host check."""

    def __init__(self, owner, request, facts, publications, discovery):
        if type(facts) is not MemoryParticipantFacts or facts.request != request:
            raise _plan_unavailable()
        facts.__post_init__()
        if facts.needs_full_read:
            raise _plan_unavailable()
        heads = tuple(item.cursor for item in facts.authority.runtime_changes)
        if facts.metadata_changes is not None:
            heads += (facts.metadata_changes.cursor,)
        if not heads or any(head != heads[0] for head in heads):
            raise _plan_unavailable()
        self._owner, self._request, self._facts = owner, request, facts
        self._thread, self._closed = get_ident(), False
        self.runtime = RuntimePublicationObservation(
            publications,
            request.authority.runtime_cursors,
            facts.authority.runtime_changes,
        )
        self._artifact = self._settings = None
        self._discovery = discovery
        if request.authority.settings_plugin_ids:
            (plugin_id,) = request.authority.settings_plugin_ids
            if (
                tuple(item.lifecycle.plugin_id for item in facts.activation_facts) != (plugin_id,)
                or len(facts.authority.settings) != 1
                or facts.authority.settings[0][0] != plugin_id
            ):
                raise _plan_unavailable()
            if (
                owner.participant.selection.dependency.desired_embedding_settings_revision
                is not None
            ):
                self._artifact = _resolve_activated_plugin_settings_schema_from_facts(
                    plugin_source_roots=owner.roots,
                    plugin_id=plugin_id,
                    lifecycle_records=tuple(item.lifecycle for item in facts.activation_facts),
                    activation_events=tuple(
                        item.activation_event
                        for item in facts.activation_facts
                        if item.activation_event is not None
                    ),
                    _source_discovery=discovery,
                )
            self._settings = facts.authority.settings[0][1]
        elif facts.activation_facts or facts.authority.settings:
            raise _plan_unavailable()

    def _require_open(self):
        owner = self._owner
        if (
            self._closed
            or get_ident() != self._thread
            or not owner._active
            or owner.runtime._publication_metadata is not owner._storage
            or owner._storage.history != self._request.history
        ):
            raise _plan_unavailable()

    def settings(self, *, home, roots, runtime, activation, dependency):
        self._require_open()
        owner = self._owner
        if (
            resolve_home(home) != owner.home
            or tuple(roots) != owner.roots
            or runtime is not owner.runtime
            or activation != owner.participant.provider_activation
            or dependency != owner.participant.selection.dependency
            or self._request.authority.settings_plugin_ids != (activation.plugin_id,)
        ):
            raise _plan_unavailable()
        return self._artifact, self._settings

    def require_embedding_current(self, route):
        self._require_open()
        owner = self._owner
        if owner.embedding is None or route is not owner.embedding._route:
            raise _plan_unavailable()
        metadata = route._metadata_observation
        if (
            type(metadata) is not _EmbeddingDefinitionObservation
            or metadata.invalid
            or metadata.cursor != self._request.embedding_metadata_cursor
        ):
            raise _plan_unavailable()
        metadata.require_observed_current(self._facts.metadata_changes, route)

    def database_configuration(self, *, home, roots, mounted_runtime, runtime, provider):
        from branespace.kernel.services.extensions.plugins.activation import (
            activation_statuses_from_events,
        )

        self._require_open()
        owner, facts = self._owner, self._facts
        binding = owner.original.binding
        if (
            resolve_home(home) != owner.home
            or tuple(roots) != owner.roots
            or runtime is not owner.runtime
            or mounted_runtime.loading_result is not runtime
            or (provider.provider_id, provider.provider_plugin_id, provider.capability_name)
            != (binding.provider_id, binding.provider_plugin_id, binding.capability_name)
            or self._request.authority.settings_plugin_ids != (provider.provider_plugin_id,)
            or tuple(item.lifecycle.plugin_id for item in facts.activation_facts)
            != (provider.provider_plugin_id,)
            or self._discovery is None
        ):
            raise _plan_unavailable()
        return (
            tuple(item.lifecycle for item in facts.activation_facts),
            activation_statuses_from_events(
                item.activation_event
                for item in facts.activation_facts
                if item.activation_event is not None
            ),
            self._discovery,
        )

    def finish(self, *, publish=True):
        self._require_open()
        owner = self._owner
        if owner.embedding is not None:
            self.require_embedding_current(owner.embedding._route)
        self.runtime.finish(publish=publish)
        if publish and owner.embedding is not None:
            owner.embedding._route._metadata_observation.cursor = (
                self._facts.metadata_changes.cursor
            )

    def close(self):
        self._closed = True
        self.runtime.close()
        self._facts = self._artifact = self._settings = self._discovery = None


def participant_settings_discovery(owner):
    """Read inert source files before acquiring any participant database lease."""
    return (
        None
        if owner.participant.selection.dependency.desired_embedding_settings_revision is None
        else discover_source_plugins(owner.roots)
    )


def _participant_request(owner, publications):
    if not publications or any(value is None for value in publications):
        return None
    metadata = None
    if owner.embedding is not None:
        metadata = owner.embedding._route._metadata_observation.cursor
        if metadata is None:
            return None
    for publication in publications:
        publication._require_local_identity(
            runtime_snapshot=owner.runtime,
            home=owner.home,
            plugin_source_roots=owner.roots,
        )
    authority = _MemoryAuthorityRead(
        app_home=owner.home,
        runtime_snapshot=owner.runtime,
        participant=owner.participant,
    )
    settings_ids = (
        ()
        if owner.participant.selection.dependency.desired_embedding_settings_revision is None
        else (owner.participant.provider_activation.plugin_id,)
    )
    return MemoryParticipantFactsRequest(
        str(uuid4()),
        RuntimeAuthorityRequest(
            owner._storage.history,
            tuple(item._state.cursor for item in publications),
            settings_ids,
            (authority._expected,),
        ),
        metadata,
    ), authority


@contextmanager
def publish_completed_participant_read():
    """Publish only after the enclosing read confirms and closes cleanly."""
    observations = []
    try:
        yield observations
        for observation in observations:
            observation.finish()
    finally:
        for observation in observations:
            observation.close()


def _inspect_facts(
    owner,
    request,
    authority,
    facts,
    publications,
    discovery,
    *,
    validate=None,
    publish=True,
    after_cleanup=None,
):
    if type(facts) is not MemoryParticipantFacts or facts.request != request:
        raise _plan_unavailable()
    facts.__post_init__()
    if facts.needs_full_read:
        return FULL_READ_REQUIRED
    observation = _MemoryParticipantObservation(owner, request, facts, publications, discovery)
    try:
        result = _consume_participant(owner, authority, facts, observation, validate=validate)
        if after_cleanup is None:
            observation.finish(publish=publish)
        else:
            after_cleanup.append(observation)
            observation = None
        return (
            None
            if result is _MemoryOperationAuthorityInspectionState.READY
            else "authority_denied"
            if result is _MemoryOperationAuthorityInspectionState.DENIED
            else "unavailable"
        )
    finally:
        if observation is not None:
            observation.close()


def inspect_session_participant_facts(
    owner, session, publications, discovery, *, validate=None, scope=None, after_cleanup=None
):
    """Consume fixed raw inputs inside the existing guarded callback read.

    The caller owns the original publication locks and admitted lease. A read
    may publish its frontier after successful cleanup; a writer never publishes
    provisional state. Neither the facts nor the observation reach plugin code.
    """
    if scope is not None and after_cleanup is not None:
        raise _plan_unavailable()
    selected = _participant_request(owner, publications)
    if selected is None:
        return FULL_READ_REQUIRED
    request, authority = selected
    facts = session.memory_participant_facts(request, scope=scope)
    return _inspect_facts(
        owner,
        request,
        authority,
        facts,
        publications,
        discovery,
        validate=validate,
        publish=False,
        after_cleanup=after_cleanup,
    )


def inspect_participant_facts(owner, *, validate=None):
    """Return a state or a miss; never lend the closed read to a callback."""
    if owner._active or get_ident() != owner._thread:
        raise _plan_unavailable()
    owner._active = True
    try:
        discovery = participant_settings_discovery(owner)
        with ExitStack() as stack:
            publications = (owner.publication,)
            if owner.embedding is not None:
                publications += (owner.embedding._route._publication,)
            if any(value is None for value in publications):
                return FULL_READ_REQUIRED
            for publication in publications:
                stack.enter_context(publication._currentness_read_scope())
            selected = _participant_request(owner, publications)
            if selected is None:
                return FULL_READ_REQUIRED
            request, authority = selected
            facts = owner._storage.storage_provider.memory_participant_facts(request)
            return _inspect_facts(
                owner, request, authority, facts, publications, discovery, validate=validate
            )
    finally:
        owner._active = False


def _consume_participant(owner, authority, facts, observation, *, validate=None):
    # Prepared plans and admitted profile lanes own different identity seals.
    # Their pure validators consume the same facts without preparing a new plan.
    (owner._require_participant if validate is None else validate)(
        runtime_observation=observation.runtime,
        settings_observation=observation,
    )
    if len(facts.authority.scoped_grants) != 1:
        raise _plan_unavailable()
    authority.acquire_facts(facts.authority.scoped_grants[0])
    result = authority.inspect(owner.participant)
    return result


def inspect_database_facet(owner, *, mounted_runtime, prepared=None):
    """Validate one facet using this acquisition's raw activation and authority."""
    from branespace.app.services.memory.provider_databases.queries import (
        _prepare_memory_provider_database,
        _revalidate_prepared_memory_provider_database,
    )

    from .participant_read import _MemoryParticipantRead

    if (
        type(owner) is not _MemoryParticipantRead
        or owner._active
        or get_ident() != owner._thread
        or mounted_runtime.loading_result is not owner.runtime
    ):
        raise _plan_unavailable()
    owner._active = True
    try:
        discovery = discover_source_plugins(owner.roots)
        with ExitStack() as stack:
            publications = (owner.publication,)
            if owner.embedding is not None:
                publications += (owner.embedding._route._publication,)
            for publication in publications:
                stack.enter_context(publication._currentness_read_scope())
            selected = _participant_request(owner, publications)
            if selected is None:
                return FULL_READ_REQUIRED
            request, authority = selected
            # Facet validation consumes this plugin's activation even when the
            # participant has no settings dependency. The existing selector
            # supplies that raw activation; it creates no settings requirement.
            request = replace(
                request,
                authority=replace(
                    request.authority,
                    settings_plugin_ids=(owner.original.binding.provider_plugin_id,),
                ),
            )
            facts = owner._storage.storage_provider.memory_participant_facts(request)
            if type(facts) is not MemoryParticipantFacts or facts.request != request:
                raise _plan_unavailable()
            facts.__post_init__()
            if facts.needs_full_read:
                return FULL_READ_REQUIRED
            observation = _MemoryParticipantObservation(
                owner, request, facts, publications, discovery
            )
            try:
                if (
                    _consume_participant(owner, authority, facts, observation)
                    is not _MemoryOperationAuthorityInspectionState.READY
                ):
                    raise _plan_unavailable()
                if prepared is None:
                    binding = owner.original.binding
                    prepared = _prepare_memory_provider_database(
                        home=owner.home,
                        plugin_source_roots=owner.roots,
                        mounted_runtime=mounted_runtime,
                        provider_id=binding.provider_id,
                        capability_name=binding.capability_name,
                        operation_binding_digest=binding.digest,
                        _activation_observation=observation,
                    )
                else:
                    _revalidate_prepared_memory_provider_database(
                        prepared,
                        _activation_observation=observation,
                    )
                if mounted_runtime.loading_result is not owner.runtime:
                    raise _plan_unavailable()
                observation.finish()
                return prepared
            finally:
                observation.close()
    finally:
        owner._active = False
