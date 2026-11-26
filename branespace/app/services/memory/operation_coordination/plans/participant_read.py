"""Invocation-owned Memory inputs with fresh authority at each read boundary."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
from threading import get_ident

from branespace.app.services.extensions.runtime import ActivatedPluginManifestDigest
from branespace.app.services.governance.permissions.storage import permission_read_session
from branespace.app.services.memory.operation_authority.authority_checks import (
    _MemoryAuthorityRead,
    _MemoryOperationAuthorityInspectionState,
)
from branespace.app.services.models.embedding.bindings import (
    _resolve_compatible_profile_scoped_model_embedding_operation_binding,
    _resolve_profile_scoped_model_embedding_operation_binding,
    _revalidate_profile_scoped_model_embedding_operation_binding,
)
from branespace.app.services.models.embedding.bound_storage import _EmbeddingParentRead
from branespace.app.services.models.provider_options.storage import _PublishedModelCurrentness
from branespace.bootstrap.home.paths import resolve_home

from .currentness import (
    _capture_memory_provider_runtime_currentness,
    _capture_memory_retention_inference_currentness,
)
from .models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryRecallParticipant,
    _observe_contract_identity,
    _plan_unavailable,
    _recall_contract_identity,
)
from .preparation import _require_prepared_memory_profile_participant_current
from .runtime_evidence import (
    _MemoryProviderRuntimeEvidence,
    _profile_memory_route_source_evidence,
    _source_evidence,
    _source_roots,
    _validate_caller,
)


class _MemoryParticipantRead:
    """Reuse inert inputs, while acquiring fresh authority at every boundary.

    Only application-owned checks run inside ``acquire``. The session is never
    retained, and a model child can borrow it through the existing typed parent
    read. Provider callbacks, metadata resolution and external preparation run
    before or after this scope. The object itself conveys no authorization.
    """

    def __init__(
        self, *, home, roots, runtime, original, participant, provider, retention, publication
    ):
        self.home, self.roots, self.runtime = home, roots, runtime
        self.participant, self.provider, self.retention = participant, provider, retention
        self.original = original
        self.publication, self.embedding = publication, None
        self._thread, self._active = get_ident(), False
        self._storage = runtime._publication_metadata

    def _require_participant(
        self, session=None, *, runtime_observation=None, settings_observation=None
    ):
        if get_ident() != self._thread or self.runtime._publication_metadata is not self._storage:
            raise _plan_unavailable()
        self.publication._require_current(
            runtime_snapshot=self.runtime,
            home=self.home,
            plugin_source_roots=self.roots,
            storage_session=session,
            runtime_observation=runtime_observation,
        )
        child = _embedding_dependency(self.participant)
        if child is not None:
            if self.embedding is None or self.embedding.binding != child.binding:
                raise _plan_unavailable()
            _revalidate_profile_scoped_model_embedding_operation_binding(
                plugin_source_roots=self.roots,
                runtime_snapshot=self.runtime,
                seal=self.embedding,
                storage_session=session,
                runtime_observation=runtime_observation,
            )
            if session is not None:
                self.embedding._route._metadata_observation.require_current(
                    session, self.embedding._route
                )
            elif settings_observation is not None:
                settings_observation.require_embedding_current(self.embedding._route)
        _require_prepared_memory_profile_participant_current(
            home=self.home,
            plugin_source_roots=self.roots,
            runtime_snapshot=self.runtime,
            caller_activation=self.participant.caller_activation,
            provider_currentness=self.provider,
            retention_currentness=self.retention,
            participant=self.participant,
            sealed_embedding_binding=None if child is None else child.binding,
            storage_session=session,
            runtime_observation=runtime_observation,
            settings_observation=settings_observation,
        )

    @contextmanager
    def acquire(self, *, validate=None):
        from .participant_facts import (
            FULL_READ_REQUIRED,
            inspect_session_participant_facts,
            participant_settings_discovery,
            publish_completed_participant_read,
        )

        if self._active or get_ident() != self._thread:
            raise _plan_unavailable()
        self._active = True
        try:
            discovery = participant_settings_discovery(self)
            with ExitStack() as stack:
                publications = [self.publication]
                if self.embedding is not None:
                    publications.append(self.embedding._route._publication)
                # A frontier must be locked before opening the SQL snapshot.
                for publication in publications:
                    if publication is not None:
                        stack.enter_context(publication._currentness_read_scope())
                completed = stack.enter_context(publish_completed_participant_read())
                session = stack.enter_context(
                    permission_read_session(
                        self.home,
                        self._storage.storage_provider,
                        expected_history=self._storage.history,
                    )
                )
                state = inspect_session_participant_facts(
                    self,
                    session,
                    tuple(publications),
                    discovery,
                    validate=validate,
                    after_cleanup=completed,
                )
                if state is FULL_READ_REQUIRED:
                    (self._require_participant if validate is None else validate)(session)
                    authority = _MemoryAuthorityRead(
                        app_home=self.home,
                        runtime_snapshot=self.runtime,
                        participant=self.participant,
                    )
                    authority.acquire(session)
                    result = authority.inspect(self.participant)
                    state = (
                        None
                        if result is _MemoryOperationAuthorityInspectionState.READY
                        else "authority_denied"
                        if result is _MemoryOperationAuthorityInspectionState.DENIED
                        else "unavailable"
                    )
                yield session, state
        finally:
            self._active = False

    def embedding_parent(self):
        return _EmbeddingParentRead(self.acquire)

    def require_match(self, participant, *, home, roots, runtime):
        if (
            self.home != resolve_home(home)
            or self.roots != _source_roots(roots)
            or self.runtime is not runtime
            or type(participant) is not type(self.original)
            or participant != self.original
            or object.__getattribute__(participant.handler, "handler")
            is not self.provider._handler_callable
        ):
            raise _plan_unavailable()

    def inspect(self, participant, *, home, roots, runtime, validate=None):
        from .participant_facts import FULL_READ_REQUIRED, inspect_participant_facts

        self.require_match(participant, home=home, roots=roots, runtime=runtime)
        result = inspect_participant_facts(self, validate=validate)
        if result is FULL_READ_REQUIRED:
            with self.acquire(validate=validate) as (_, result):
                pass
        return result

    def inspect_in_session(self, session, *, scope=None, validate=None):
        """Validate in the callback owner's snapshot; never acquire another one."""
        from .participant_facts import (
            FULL_READ_REQUIRED,
            inspect_session_participant_facts,
            participant_settings_discovery,
        )

        if self._active or get_ident() != self._thread:
            raise _plan_unavailable()
        self._active = True
        try:
            discovery = participant_settings_discovery(self)
            with ExitStack() as locks:
                publications = (self.publication,)
                if self.embedding is not None:
                    publications += (self.embedding._route._publication,)
                if any(value is None for value in publications):
                    raise _plan_unavailable()
                for publication in publications:
                    locks.enter_context(publication._currentness_read_scope())
                result = inspect_session_participant_facts(
                    self,
                    session,
                    publications,
                    discovery,
                    validate=validate,
                    scope=scope,
                )
                if result is FULL_READ_REQUIRED:
                    raise _plan_unavailable()
                return result
        finally:
            self._active = False


def _prepare_memory_participant_read(
    *, home, plugin_source_roots, runtime_snapshot, participant, mounted_runtime=None
):
    """Capture one operation's existing input seals outside an effect/read lease."""
    if type(participant) not in (PreparedMemoryObserveParticipant, PreparedMemoryRecallParticipant):
        raise _plan_unavailable()
    original = replace(participant)
    home, roots = resolve_home(home), _source_roots(plugin_source_roots)
    source = _source_evidence(home=home, source_roots=roots)
    contract = (
        _observe_contract_identity()
        if type(participant) is PreparedMemoryObserveParticipant
        else _recall_contract_identity()
    )
    caller = _validate_caller(
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=participant.caller_activation.plugin_id,
        capability_name=participant.provider.capability_name,
        contract_identity=contract,
        source=source,
    )
    candidates = tuple(
        activation
        for activation in runtime_snapshot.activated_manifest_digests
        if type(activation) is ActivatedPluginManifestDigest
        and activation.plugin_id == caller.plugin_id
    )
    if len(candidates) != 1 or candidates[0] != caller or caller != participant.caller_activation:
        raise _plan_unavailable()
    # Ordinary plans hold an equal detached activation. The existing profile
    # validator additionally binds its private copy to this exact runtime object.
    participant = replace(participant, caller_activation=candidates[0])
    source = _profile_memory_route_source_evidence(
        home=home,
        source_roots=roots,
        runtime_snapshot=runtime_snapshot,
        capability_name=participant.provider.capability_name,
        contract_identity=contract,
        provider_id=participant.provider.provider_id,
        retention_inference=participant.selection.dependency.retention_inference,
    )
    evidence = _MemoryProviderRuntimeEvidence(
        provider=participant.provider,
        provider_activation=participant.provider_activation,
        provider_contract=participant.provider_contract,
        provider_load_result=participant.provider_load_result,
        handler=participant.handler,
    )
    provider = _capture_memory_provider_runtime_currentness(
        home=home,
        plugin_source_roots=roots,
        runtime_snapshot=runtime_snapshot,
        source=source,
        evidence=evidence,
        mounted_runtime=mounted_runtime,
    )
    if provider._published is None:
        raise _plan_unavailable()
    # The existing profile proof covers the executable provider dependencies.
    # The caller may be inert; its activation identity is checked by the shared
    # participant validator, and the enclosing flow retains its own admission.
    publication = provider._published[0]
    participant = replace(
        participant,
        provider_load_result=provider._evidence.provider_load_result,
        handler=provider._evidence.handler,
    )
    dependency = participant.selection.dependency
    retention = (
        None
        if dependency.retention_inference is None
        else (
            _capture_memory_retention_inference_currentness(
                runtime_snapshot=runtime_snapshot,
                provider_currentness=provider,
                owner_activation=participant.provider_activation,
                dependency=dependency.retention_inference,
            )
        )
    )
    owner = _MemoryParticipantRead(
        original=original,
        home=home,
        roots=roots,
        runtime=runtime_snapshot,
        participant=participant,
        provider=provider,
        retention=retention,
        publication=publication,
    )
    child = _embedding_dependency(participant)
    if child is not None:
        binding, seal = _resolve_profile_scoped_model_embedding_operation_binding(
            home=home,
            plugin_source_roots=roots,
            runtime_snapshot=runtime_snapshot,
            caller_plugin_id=participant.provider_activation.plugin_id,
            provider_id=child.binding.provider_id,
            model_id=child.binding.model_id,
            host_revalidate=_PublishedModelCurrentness(publication, runtime_snapshot, home, roots),
            mounted_runtime=mounted_runtime,
        )
        if binding.vector_space_digest != child.binding.vector_space_digest:
            binding, seal = _resolve_compatible_profile_scoped_model_embedding_operation_binding(
                plugin_source_roots=roots,
                runtime_snapshot=runtime_snapshot,
                binding=binding,
                seal=seal,
                expected_vector_space_digest=child.binding.vector_space_digest,
            )
        if binding != child.binding or seal._route._publication is None:
            raise _plan_unavailable()
        owner.embedding = seal
    return owner


def _embedding_dependency(participant):
    dependency = participant.selection.dependency
    children = tuple(
        child
        for child in (dependency.query_embedding, dependency.document_embedding)
        if child is not None
    )
    if len(children) > 1:
        raise _plan_unavailable()
    return children[0] if children else None
