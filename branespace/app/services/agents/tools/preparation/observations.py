"""Preparation-owned host observations; never effect or disclosure authority.

A stage owns one fresh admitted read, including its stored cancellation check.
Only explicitly handed observations may skip repeated host-only questions. No
shared currentness helper stores a positive answer. Writers, provider callbacks,
user waits and model claims never receive this object as boundary authority.
"""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import get_ident
from time import monotonic


@dataclass(frozen=True, slots=True)
class _Answer:
    value: object
    version: object
    deadline: float


class PreparationObservations:
    """One thread's bounded preparation, closed at user wait or model claim."""

    def __init__(self, *, provider, history, require_local, read_cancellation=None):
        self.provider, self.history = provider, history
        self._local = require_local
        self._changes = provider.local_changes if hasattr(type(provider), "local_changes") else None
        self._thread, self._closed, self._stage = get_ident(), False, None
        self._answers = {}
        self._runtime_depth = 0
        self._runtime_observation = None
        self._read_cancellation = read_cancellation

    def require_open(self):
        if self._closed or self._thread != get_ident():
            raise ValueError("host_preparation_observation_unavailable")
        try:
            self._local()
        except BaseException:
            self.close()
            raise

    @classmethod
    def for_profile(cls, profile, *, read_cancellation=None):
        publication = profile.agent.generation._publication_metadata
        return cls(provider=publication.storage_provider, history=publication.history,
                   require_local=profile._require_configuration_identity,
                   read_cancellation=read_cancellation)

    def close(self):
        self._closed = True
        self._answers.clear()

    def __enter__(self):
        self.require_open()
        return self

    def __exit__(self, *_):
        self.close()

    @contextmanager
    def host_runtime(self, publications):
        """Hand bounded raw runtime facts to an explicitly host-only caller.

        Native custody ends before the caller runs. Callback and effect owners
        use their fresh reader, never this preparation-owned entry point.
        """
        from branespace.app.services.extensions.runtime.mounted.observations import (
            RuntimePublicationObservation,
            observe_runtime_publications,
        )

        self.require_open()
        existing = self._runtime_observation
        if existing is not None and all(
            any(value is entry[0] for entry in existing._entries) for value in publications
        ):
            existing._require_open()
            yield existing
            existing._require_open()
            return
        read_cancellation = self._read_cancellation is not None and self._runtime_depth == 0
        if not publications or any(value is None for value in publications):
            if read_cancellation:
                with self.stage():
                    pass
            with observe_runtime_publications(publications) as observed:
                yield observed
            return
        publications = tuple(dict.fromkeys(publications))
        with ExitStack() as locks:
            states = {value._state for value in publications}
            for state in sorted(states, key=id):
                locks.enter_context(state.lock)
                if state.publication.storage_provider is not self.provider or state.publication.history != self.history:
                    raise ValueError("host_preparation_runtime_owner_changed")
            cursors = tuple(value._state.cursor for value in publications)
            publication = publications[0]._state.publication
            if any(state.publication is not publication for state in states):
                raise ValueError("host_preparation_runtime_owner_changed")
            # Every participant uses the same immutable publication anchor.
            # Its complete suffix also covers a later-added participant; per-
            # participant cache keys repeat the same namespace query each time.
            before = publication.cursor
            dependencies = frozenset(("plugin_runtime", item[0])
                                     for item in publication.activation_namespace)
            key = ("runtime_namespace", id(publication), before), dependencies
            answer = self._answers.get(key)
            if (answer is None or monotonic() >= answer.deadline or self._changes is None
                    or not self._changes.current(answer.version, publishing=True)
                    or any(cursor.sequence > answer.value.cursor.sequence for cursor in cursors)):
                self._answers.pop(key, None)
                with self.stage() as stage:
                    stage.runtime_namespace(publication)
                # Without complete local change coverage the answer stays local
                # to this immediate scope and is not reused by the next caller.
                answer = self._answers.get(key)
                if answer is None:
                    # A concurrent writer or unavailable mutation coverage
                    # forbids reuse, but the ordinary fresh reader still works.
                    with observe_runtime_publications(publications) as observed:
                        yield observed
                    return
            elif read_cancellation:
                # Nested pure handoffs belong to the enclosing preparation
                # stage. Its first read checks stored cancellation; any mutation
                # retires reuse and takes the fresh stage path above again.
                with self.stage():
                    pass

            def refresh():
                nonlocal answer
                self.require_open()
                if (monotonic() >= answer.deadline or self._changes is not None
                        and not self._changes.current(answer.version, publishing=True)):
                    # Invalidation ends reuse, not this callback-free preparation.
                    # Read again before the next pure validator. An overlapping
                    # writer prevents retention, so another use reads again.
                    self._answers.pop(key, None)
                    with self.stage() as stage:
                        value = stage.runtime_namespace(publication)
                    answer = self._answers.get(key, _Answer(value, None, 0.0))
                    return (value,) * len(publications)
                return None

            observed = RuntimePublicationObservation(publications, cursors,
                (answer.value,) * len(publications), refresh_host_changes=refresh)
            self._runtime_depth += 1
            previous, self._runtime_observation = self._runtime_observation, observed
            try:
                yield observed
                observed.finish(publish=False)
            except BaseException:
                self.close()
                raise
            finally:
                self._runtime_depth -= 1
                self._runtime_observation = previous
                observed.close()

    @contextmanager
    def stage(self, *, read_cancellation=None):
        self.require_open()
        if self._stage is not None:
            raise ValueError("host_preparation_stage_already_open")
        started = monotonic()
        versions = None if self._changes is None else self._changes.capture(None)
        stage = _PreparationStage(self, started, versions)
        self._stage = stage
        try:
            with (
                self.provider.phase_session(readonly=True, expected_history=self.history) as owner,
                owner.admitted_read() as (session, history),
            ):
                if history != self.history:
                    raise ValueError("host_preparation_history_changed")
                stage.session = session
                # Cancellation is a stored fact: never answer it from reuse.
                if self._read_cancellation is not None:
                    self._read_cancellation(session)
                if read_cancellation is not None and read_cancellation is not self._read_cancellation:
                    read_cancellation(session)
                yield stage
                self.require_open()
                session.require_coherent_read()
            cleanup = getattr(session, "_fact_cleanup_receipt", None)
            if cleanup is not None and cleanup.confirmed is not True:
                raise ValueError("host_preparation_cleanup_unconfirmed")
            self.require_open()
            stage.publish()
        except BaseException:
            self.close()
            raise
        finally:
            stage.session = None
            self._stage = None


class _PreparationStage:
    def __init__(self, owner, started, versions):
        self.owner, self.started, self.versions = owner, started, versions
        self.session = None
        self._pending = {}

    def _require(self):
        self.owner.require_open()
        if self.owner._stage is not self or self.session is None:
            raise ValueError("host_preparation_stage_unavailable")
        self.session.require_coherent_read()

    def answer(self, key, *, dependencies, read, require_local, deadline=None):
        """Re-evaluate only on expiry/invalidation; local identity always runs.

        ``deadline(value)`` returns an existing monotonic deadline, never a new
        lifetime. A missing version source disables cross-stage reuse. Callers
        must supply every dependency; an undeclared writer invalidates all.
        """
        self._require()
        key = key, frozenset(dependencies)
        owner, changes = self.owner, self.owner._changes
        previous = self._pending.get(key, owner._answers.get(key))
        if previous is not None and (monotonic() >= previous.deadline or changes is None
                or not changes.current(previous.version)):
            owner._answers.pop(key, None)
            previous = None
        if previous is not None:
            self._require_value(previous.value, require_local)
            self._require()
            return previous.value
        value = read(self.session)
        self._require_value(value, require_local)
        self._require()
        limit = self.started + 10.0
        if deadline is not None:
            limit = min(limit, deadline(value))
        version = None if changes is None else changes.narrow(self.versions, dependencies)
        self._pending[key] = _Answer(value, version, limit)
        return value

    def _require_value(self, value, require_local):
        try:
            require_local(value)
        except BaseException:
            # Catching the refusal inside a stage cannot revive its owner.
            self.owner.close()
            raise

    def runtime_namespace(self, publication):
        """Observe raw publication changes alongside the stage's other facts.

        Subsequent pure host validators may reuse this bounded observation;
        plugin callbacks and effects still acquire their own current authority.
        """
        self._require()
        if (publication.storage_provider is not self.owner.provider
                or publication.history != self.owner.history):
            raise ValueError("host_preparation_runtime_owner_changed")
        before = publication.cursor
        return self.answer(("runtime_namespace", id(publication), before),
            dependencies=frozenset(("plugin_runtime", item[0])
                                   for item in publication.activation_namespace),
            read=lambda session: session.preparation_changes.read(cursor=before, runtime_only=True),
            require_local=lambda _value: self.owner.require_open())

    def profile(self, profile):
        from .storage import require_profile_readiness_after_read

        def read(session):
            observations = []
            with profile._current_in_storage(session, readiness=observations):
                pass
            return tuple(observations)

        def local(observations):
            profile._require_configuration_identity()
            configuration = profile._configuration
            configuration.lease.require_local_configuration(configuration)
            configuration._require_profile_matches(profile)
            require_profile_readiness_after_read(profile, observations)

        return self.answer(("profile", id(profile)),
            dependencies=profile._configuration.dependency_keys | {
                ("permissions", "*"), ("catalog", "*"), ("oauth", "*")},
            read=read, require_local=local,
            deadline=lambda values: min((v.cutoff_ns / 1e9 for v in values), default=float("inf")))

    def runtime(self, *, home, roots, mounted, generation, plugins):
        from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
            _require_mounted_runtime_current,
        )

        publication = generation._publication_metadata
        def local(value):
            if (value is not generation or generation._publication_metadata is not publication
                    or mounted.loading_result_for_host(app_home=home, source_roots=roots) is not generation
                    or not generation.active_capabilities.sealed):
                raise ValueError("host_preparation_runtime_changed")
        return self.answer(("runtime", id(generation), tuple(plugins)),
            dependencies={("plugin", key) for key in plugins}, require_local=local,
            read=lambda session: _require_mounted_runtime_current(
                home=home, plugin_source_roots=roots, mounted_runtime=mounted,
                selected_plugin_ids=tuple(plugins), storage_session=session,
            ))

    def roles(self, roles):
        from branespace.app.services.agents.runs.sequential.preparation.initial.surface import (
            _resolve_presenter_session,
        )

        from .storage import require_profile_readiness_after_read

        def read(session):
            observations = []
            roles._scope._run_while_active(lambda: roles._require_current(
                storage_session=session, readiness=observations, preliminary=True))
            return tuple(observations)

        def local(observations):
            if roles._owner_thread != get_ident() or datetime.now(UTC) >= roles._challenge_expires:
                raise ValueError("host_preparation_roles_expired")
            roles._scope._run_while_active(lambda: roles.profile._require_captured_binding(
                roles.binding, computer=roles.computer, memory=roles.memory,
                _preliminary=True, storage_session=self.session))
            configuration = roles.profile._configuration
            configuration.lease.require_local_configuration(configuration)
            configuration._require_profile_matches(roles.profile)
            require_profile_readiness_after_read(roles.profile, observations)
            _resolve_presenter_session(roles._surface, mounted_runtime=roles.profile.mounted_runtime,
                challenge_expires=roles._challenge_expires,
                delegation_lifetime_seconds=roles.computer.policy.payload["delegation_lifetime_seconds"],
                preliminary=True, storage_session=self.session)

        expires = monotonic() + (roles._challenge_expires - datetime.now(UTC)).total_seconds()
        if roles._surface.remote is not None:
            # Remote-channel currentness is an external managed authority
            # boundary. It remains fresh even when this is a host-only caller.
            value = read(self.session)
            local(value)
            return value
        return self.answer(("roles", id(roles)),
            dependencies=roles.profile._configuration.dependency_keys | {
                ("permissions", "*"), ("catalog", "*"), ("oauth", "*"), ("delegation_policy", "*")},
            read=read, require_local=local,
            deadline=lambda values: min((expires, *(v.cutoff_ns / 1e9 for v in values))))

    def publish(self):
        changes = self.owner._changes
        if changes is None:
            return
        for key, answer in self._pending.items():
            if monotonic() < answer.deadline and changes.current(answer.version, publishing=True):
                self.owner._answers[key] = answer
        if len(self.owner._answers) > 128:
            # A pathological preparation loses reuse, never admission behavior.
            self.owner._answers.clear()
