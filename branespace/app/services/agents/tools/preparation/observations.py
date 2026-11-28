"""Preparation-owned host observations; never effect or disclosure authority.

A stage owns one fresh admitted read, including its stored cancellation check.
Private derivations may survive stages only under fresh complete change proof.
Every exit separately reads its direct authorization. Nothing crosses a human
wait, rollback or prompt end, and no observation is itself boundary authority.
"""

from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import get_ident
from time import monotonic

from branespace.app.runtime.storage.selection import confirm_prompt_read_cut, prompt_read_cut
from branespace.data_layer.common.transactions.canonical_commands.event_commands import (
    StoredEventDecodeMemo,
    bind_stored_event_decoding,
)
from branespace.data_layer.common.transactions.connections import PROMPT_DEPENDENCIES
from branespace.kernel.ports.substrate.transactions import (
    CorePromptReadObservation,
    TransactionAdmissionBusy,
    TransactionScopeError,
)

_KEEP_ALL_RESULTS = object()
_LOOKUP_ONLY = object()


@dataclass(frozen=True, slots=True)
class _Answer:
    value: object
    version: object
    deadline: float


@dataclass(frozen=True, slots=True, eq=False)
class PendingInputCancellation:
    session_id: str
    routing_attempt_id: str | None
    idempotency_key: str
    stop: object

    def require_running(self, _value=None):
        if self.stop.is_set():
            raise ValueError("preparation_cancelled")

    def __call__(self, session):
        from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
            require_personal_scope,
        )

        self.require_running()
        session.require_coherent_read()
        principal = require_personal_scope(session)
        input_id = self.idempotency_key.removeprefix("pending-input-")
        pending_command = input_id != self.idempotency_key
        read = (
            getattr(type(session.personal_inputs), "preparation_input", None)
            if pending_command
            else None
        )
        if self.routing_attempt_id is None and read is not None:
            result = read(session.personal_inputs, principal, self.session_id, input_id)
            if result is not NotImplemented:
                owner, pending = result
                if owner is None:
                    raise ValueError("preparation_conversation_unavailable")
                if (
                    pending is None
                    or pending.session_id != self.session_id
                    or pending.state in {"held", "removed"}
                ):
                    raise ValueError("preparation_input_unavailable")
                return
        if session.ownership.get_owned(self.session_id, principal) is None:
            raise ValueError("preparation_conversation_unavailable")
        if self.routing_attempt_id is not None:
            route = session.routing_attempts.get(self.routing_attempt_id)
            if (
                route is None
                or route.session_id != self.session_id
                or route.cancellation_requested
                or route.state == "cancelled"
            ):
                raise ValueError("preparation_route_unavailable")
        if pending_command:
            with session.personal_inputs.reader(principal) as inputs:
                pending = inputs.get(input_id)
                if (
                    pending is None
                    or pending.session_id != self.session_id
                    or pending.state in {"held", "removed"}
                ):
                    raise ValueError("preparation_input_unavailable")


_PENDING_CHECK = PendingInputCancellation.__call__
_PENDING_RUNNING = PendingInputCancellation.require_running


def select_pending_input(owner, check):
    """Include the exact pending input in this admission; its caller checks the result."""
    selector = getattr(type(owner), "select_preparation_conversation", None)
    if (
        selector is not None
        and type(check) is PendingInputCancellation
        and type(check).__call__ is _PENDING_CHECK
        and type(check).require_running is _PENDING_RUNNING
    ):
        from branespace.kernel.ports.agents.personal_turns import PersonalConversationRead

        identity = check.idempotency_key.removeprefix("pending-input-")
        try:
            request = PersonalConversationRead(
                check.session_id,
                queue="preparation",
                routing_attempt_id=check.routing_attempt_id,
                input_id=identity if identity != check.idempotency_key else None,
            )
        except ValueError:
            # The live cancellation reader retains its own malformed-selector error.
            pass
        else:
            selector(owner, request)


class PreparationObservations:
    """One thread's prompt owner; human waits discard facts and completion closes it."""

    def __init__(
        self, *, provider, history, require_local, read_cancellation=None, runtime_cursor=None
    ):
        self.provider, self.history = provider, history
        self._runtime_cursor = runtime_cursor
        self._profile_cursor = None
        self._catalog_resource_keys = None
        self._local = require_local
        self._changes = provider.local_changes if hasattr(type(provider), "local_changes") else None
        self._thread, self._closed, self._stage = get_ident(), False, None
        self._answers = {}
        self._event_decoding = StoredEventDecodeMemo()
        self._prompt_answers = {}
        self._discard_revision = 0
        self._last_explicit_discard = 0
        self._untrack_prompt = None
        self._unsubscribe_prompt = (
            None
            if self._changes is None
            else self._changes.subscribe_prompt_invalidation(self.discard_prompt_facts)
        )
        self._runtime_depth = 0
        self._runtime_observation = None
        self._runtime_enroll = None
        self._read_cancellation = read_cancellation
        self._retried_host_read = False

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
        owner = cls(
            provider=publication.storage_provider,
            history=publication.history,
            require_local=profile._require_configuration_identity,
            read_cancellation=read_cancellation,
            runtime_cursor=publication.cursor,
        )
        owner.select_profile(profile)
        return owner

    @property
    def preparation_cursors(self):
        return self._runtime_cursor, self._profile_cursor

    def select_profile(self, profile):
        """Supply query coordinates to the next storage visit. It acquires both proofs afresh."""
        from branespace.app.services.agents.tools.authority.binding_observation import (
            original_profile_configuration,
        )
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangeCursor,
        )

        publication = profile.agent.generation._publication_metadata
        if (
            publication is not None
            and publication.history == self.history
            and publication.storage_provider is self.provider
        ):
            self._runtime_cursor = publication.cursor
            if original_profile_configuration(profile, consumer_local=True):
                # The consumer checks this lease's publication inside storage.
                # The index may already have observed a later, unrelated prompt.
                cursor = profile._configuration.lease._publication_cursor
                if type(cursor) is ProfilePreparationChangeCursor:
                    self._profile_cursor = cursor

    def require_input_current(self, session):
        self.require_open()
        if self._read_cancellation is not None:
            self._read_cancellation(session)

    def admission(self, owner, *, writer=False, runtime_cursor=None, reservation_time=None):
        from branespace.app.runtime.storage.selection import preparation_admission

        select_pending_input(owner, self._read_cancellation)
        cursor = self._runtime_cursor if runtime_cursor is None else runtime_cursor
        return preparation_admission(
            self.provider,
            owner,
            writer=writer,
            runtime_hint=cursor,
            profile_hint=self._profile_cursor,
            reservation_time=reservation_time,
        )

    def close(self):
        self._closed = True
        self.discard_prompt_facts()
        self._event_decoding.close()
        if self._unsubscribe_prompt is not None:
            self._unsubscribe_prompt()
            self._unsubscribe_prompt = None

    def discard_prompt_facts(self, changed_domains=None):
        """A human wait retires observations without retiring the prepared owner."""
        self._discard_revision += 1
        if changed_domains is None:
            self._last_explicit_discard = self._discard_revision
        if changed_domains is None or changed_domains >= PROMPT_DEPENDENCIES:
            # Wait/rollback/unknown discards everything. An accounted narrow
            # commit can keep pure decodes keyed by all freshly fetched bytes.
            self._event_decoding.clear()
            self._catalog_resource_keys = None
        # Detach both generations. An in-flight publisher must not write back
        # into the new cache after this notification, or iterate a cleared dict.
        self._answers = {}
        stage = self._stage
        if stage is not None:
            stage._pending = {}
        self._prompt_answers = (
            {}
            if changed_domains is None
            else {
                key: value
                for key, value in self._prompt_answers.copy().items()
                if value[2] is not None and value[2] not in changed_domains
            }
        )
        if not self._prompt_answers and self._untrack_prompt is not None:
            self._untrack_prompt()
            self._untrack_prompt = None

    @contextmanager
    def decode_events(self):
        """Lend pure exact-row decoding before acquisition, never admission facts.

        Native admission still fetches and validates every current row. A
        provider without independent rollback notification keeps its decoder
        local to each native phase instead of borrowing this prompt's values.
        """
        self.require_open()
        with bind_stored_event_decoding(
            None if self._changes is None else self._event_decoding, changes=self._changes
        ):
            yield
            self.require_open()

    @contextmanager
    def bind_session(self, session):
        """Explicitly lend this owner to nested host readers in the same session."""
        self.require_open()
        session.require_coherent_read()
        history = session.admitted_history
        if history is None:
            history = session.require_observed_history(self.history)
        if history != self.history:
            raise ValueError("host_preparation_history_changed")
        previous = getattr(session, "_prompt_observations", None)
        if previous is not None and previous is not self:
            raise ValueError("host_preparation_owner_changed")
        session._prompt_observations = self
        try:
            # An unsupported owner cannot report an independent rollback.
            # Keep its existing phase-local decoder instead of retaining rows.
            with (
                nullcontext()
                if self._changes is None
                else bind_stored_event_decoding(
                    self._event_decoding, changes=self._changes, session=session
                )
            ):
                yield
                self.require_open()
        finally:
            session._prompt_observations = previous

    def read_in_session(
        self,
        session,
        key,
        read,
        *,
        dependency=None,
        retain=None,
        skip_result=_KEEP_ALL_RESULTS,
        allow_snapshot_result=False,
    ):
        with self.bind_session(session):
            return self._read_in_session(
                session,
                key,
                read,
                dependency=dependency,
                retain=retain,
                skip_result=skip_result,
                allow_snapshot_result=allow_snapshot_result,
            )

    def retained_in_session(self, session, key, *, dependency):
        """Look up a proven answer without opening a callback on a cache miss."""
        with self.bind_session(session):
            if key not in self._prompt_answers:
                return NotImplemented
            return self._read_in_session(session, key, _LOOKUP_ONLY, dependency=dependency)

    def history_bodies(self, session, conversation_id, selectors, read, *, refresh=False):
        selected = frozenset(selectors)
        key = ("message_bodies", conversation_id, type(session.structured_content), selected)
        with self.bind_session(session):
            return self._read_in_session(
                session,
                key,
                read,
                dependency="history",
                history_selection=selected,
                refresh=refresh,
                skip_result=None,
                allow_snapshot_result=True,
            )

    def _read_in_session(
        self,
        session,
        key,
        read,
        *,
        dependency=None,
        retain=None,
        skip_result=_KEEP_ALL_RESULTS,
        history_selection=None,
        refresh=False,
        allow_snapshot_result=False,
    ):
        """Borrow a private derivation only under freshly acquired change proof.

        The calling exit separately reads its direct authorization and checks
        filesystem/public custody. Values never enter a cross-prompt cache.
        Missing adapter proof takes the same ordinary reader, without a TTL.
        """
        self.require_open()
        if (
            skip_result is not _KEEP_ALL_RESULTS
            and skip_result is not None
            and skip_result is not NotImplemented
        ):
            raise ValueError("prompt_observation_invalid_skip_result")
        discard_revision = self._discard_revision
        # A storage notification swaps this dictionary. A reader finishing
        # across that boundary cannot publish into the new set of answers.
        answers = self._prompt_answers
        observe = getattr(session, "observe_prompt_reads", None)
        cut = prompt_read_cut(session, observe, self._changes)
        before = None if observe is None else observe(dependency=dependency)
        if before is not None and (
            type(before) is not CorePromptReadObservation or before.history != self.history
        ):
            self.close()
            raise ValueError("prompt_observation_invalid")
        retained_key = key
        previous = answers.get(key)
        if (
            history_selection is not None
            and before is not None
            and not refresh
            and previous is None
        ):
            # A later measurement often asks for a suffix of the verified transcript.
            # Both the exact brane/object coordinates and the current history proof must match.
            retained_key, previous = next(
                (
                    (coordinate, answer)
                    for coordinate, answer in answers.items()
                    if type(coordinate) is tuple
                    and len(coordinate) == 4
                    and coordinate[:3] == key[:3]
                    and history_selection <= coordinate[3]
                    and answer[0] == before
                ),
                (key, None),
            )
        if (
            not refresh
            and before is not None
            and previous is not None
            and before == previous[0]
            and discard_revision == self._discard_revision
        ):
            # Keep the bounded set of actually used derivations. Eviction has
            # no effect on other entries' independent mutation proofs.
            answers[retained_key] = answers.pop(retained_key)
            return previous[1]
        answers.pop(key, None)
        if read is _LOOKUP_ONLY:
            return NotImplemented
        transactions = getattr(session, "transactions", None)
        checkpoint_reader = getattr(transactions, "phase_checkpoint", None)
        require_unchanged = getattr(transactions, "require_phase_unchanged", None)
        guarded = callable(checkpoint_reader) and callable(require_unchanged)
        scope = getattr(transactions, "_scope", None)
        try:
            # Caller-supplied acquisition and retention callbacks are not a
            # fixed adapter program, even when their named proof is retained.
            checkpoint = checkpoint_reader(scope) if guarded else None
            result = read()
            if guarded:
                if session.transactions is not transactions:
                    raise TransactionScopeError("Prompt acquisition changed its transaction owner.")
                require_unchanged(scope, checkpoint)
            retained = True
            if retain is not None:
                # The just-checked unchanged checkpoint also opens this adjacent
                # callback; acquisition must be accepted before it sees a value.
                retained = bool(retain(result))
                if guarded:
                    if session.transactions is not transactions:
                        raise TransactionScopeError(
                            "Prompt retention changed its transaction owner."
                        )
                    require_unchanged(scope, checkpoint)
            self.require_open()
            eligible = retained and (skip_result is _KEEP_ALL_RESULTS or result is not skip_result)
            after = None
            if eligible and before is not None:
                if confirm_prompt_read_cut(
                    session, observe, self._changes, before, cut, checkpoint
                ):
                    after = before
                else:
                    after = observe(dependency=dependency)
            if discard_revision != self._discard_revision:
                # A storage notification retires reuse across reads. A fixed reader
                # can still finish its immutable snapshot unless the prompt itself
                # was discarded. Return its fresh result only to the current caller.
                if (
                    allow_snapshot_result
                    and cut is not None
                    and cut[0].scope is None
                    and guarded
                    and self._last_explicit_discard <= discard_revision
                ):
                    cut[0].require_read_unchanged(None, checkpoint)
                    return result
                raise ValueError("host_preparation_observation_discarded")
        except BaseException:
            self.discard_prompt_facts()
            raise
        # Known unavailable sentinels need no callback or native recheck.
        # Identity comparison cannot execute a result object's equality.
        if (
            before is not None
            and before == after
            and (skip_result is _KEEP_ALL_RESULTS or result is not skip_result)
            and retained
            and discard_revision == self._discard_revision
        ):
            if key not in answers and len(answers) >= 32:
                del answers[next(iter(answers))]
            answers[key] = after, result, dependency
            if (
                dependency is not None
                and self._untrack_prompt is None
                and self._changes is not None
            ):
                self._untrack_prompt = self._changes.track_prompt_dependency(dependency)
        return result

    def __enter__(self):
        self.require_open()
        return self

    def __exit__(self, *_):
        self.close()

    def _checked_host_frontier(self, cursor):
        from branespace.app.runtime.storage.managed_history import has_native_phase_reader

        revision = self._discard_revision
        check = self._read_cancellation
        cached = (
            self._answers.get((("pending_input", check), PROMPT_DEPENDENCIES))
            if type(check) is PendingInputCancellation
            else None
        )
        can_check = (
            check is None
            or cached is not None
            and cached.version is not None
            and type(check).__call__ is _PENDING_CHECK
            and type(check).require_running is _PENDING_RUNNING
        )
        reader = getattr(type(self.provider), "host_runtime_changes", None)
        if (
            cursor is not None
            and can_check
            and self._stage is None
            and reader is not None
            and has_native_phase_reader(self.provider)
        ):
            if check is not None:
                check.require_running()
            with self.decode_events():
                result = reader(self.provider, self.history, cursor)
            if self._last_explicit_discard > revision:
                raise ValueError("host_preparation_observation_discarded")
            if result is not NotImplemented and revision == self._discard_revision:
                value, proof = result
                if check is None or (
                    type(proof) is CorePromptReadObservation
                    and proof == cached.version
                    and monotonic() < cached.deadline
                ):
                    self.require_open()
                    if check is not None:
                        check.require_running()
                    return value
        return NotImplemented

    def _host_runtime_changes(self, publication, cursor):
        value = self._checked_host_frontier(publication.cursor)
        if value is not NotImplemented:
            return value
        with self.stage(runtime_cursor=cursor, host_only=True) as stage:
            return stage.runtime_namespace(publication)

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
        if (
            existing is not None
            and publications
            and all(value is not None for value in publications)
            and self._runtime_enroll(publications)
        ):
            existing._require_open()
            yield existing
            existing._require_open()
            return
        read_cancellation = self._read_cancellation is not None and self._runtime_depth == 0
        if not publications or any(value is None for value in publications):
            if (
                read_cancellation
                and self._checked_host_frontier(self._runtime_cursor) is NotImplemented
            ):
                with self.stage(host_only=True):
                    pass
            with observe_runtime_publications(publications) as observed:
                yield observed
            return
        publications = tuple(dict.fromkeys(publications))
        publication = publications[0]._state.publication
        if publication.storage_provider is not self.provider or publication.history != self.history:
            raise ValueError("host_preparation_runtime_owner_changed")

        def participant_cursor(item):
            # A validator holding a storage root may need this lock to finish.
            # Capture each cursor separately before waiting for storage.
            with item._state.lock:
                if item._state.publication is not publication:
                    raise ValueError("host_preparation_runtime_owner_changed")
                return item._state.cursor

        cursors = tuple(participant_cursor(item) for item in publications)
        # One current database proof per host stage. Nested pure validators
        # share this cut; the next callback/effect owner opens its own cut.
        # A change while reading must also invalidate the next use of this value.
        prompt_lifetime = self._last_explicit_discard
        version = None if self._changes is None else self._changes.capture(None)
        value = self._host_runtime_changes(publication, cursors[0])

        def refresh():
            nonlocal value, version
            self.require_open()
            if self._last_explicit_discard != prompt_lifetime:
                raise ValueError("host_preparation_observation_discarded")
            if self._changes is None or not self._changes.current(version, publishing=True):
                version = None if self._changes is None else self._changes.capture(None)
                value = self._host_runtime_changes(publication, publication.cursor)
                return (value,) * len(observed._entries)
            return None

        observed = RuntimePublicationObservation(
            publications, cursors, (value,) * len(publications), refresh_host_changes=refresh
        )

        def enroll(participants):
            # A Memory lane discovers its exact provider participant after
            # the outer owner acquired this whole-publication namespace.
            # Join that participant to the same cut, not another DB visit.
            from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
                _PublishedRuntimeParticipant,
            )
            from branespace.app.services.extensions.runtime.mounted.observations import (
                _require_publication_changes,
            )

            observed._require_open()
            if (
                publication.storage_provider is not self.provider
                or publication.history != self.history
            ):
                raise ValueError("host_preparation_runtime_owner_changed")
            additions = tuple(
                item
                for item in dict.fromkeys(participants)
                if not any(item is entry[0] for entry in observed._entries)
            )
            if any(
                type(item) is not _PublishedRuntimeParticipant
                or item._state.publication is not publication
                for item in additions
            ):
                raise ValueError("host_preparation_runtime_owner_changed")
            entries = []
            for item in additions:
                item._require_local_identity(
                    runtime_snapshot=publications[0]._state.runtime,
                    home=publications[0]._home,
                    plugin_source_roots=publications[0]._roots,
                )
                before = participant_cursor(item)
                if (before.store_id, before.history_id) == (
                    value.cursor.store_id,
                    value.cursor.history_id,
                ) and before.sequence > value.cursor.sequence:
                    # An independently advanced participant needs a new cut.
                    return False
                _require_publication_changes(before, value)
                entries.append((item, before, value))
            observed._entries += tuple(entries)
            for item in additions:
                observed.require_current(
                    item,
                    runtime_snapshot=item._state.runtime,
                    home=item._home,
                    plugin_source_roots=item._roots,
                )
            return True

        self._runtime_depth += 1
        previous, self._runtime_observation = self._runtime_observation, observed
        previous_enroll, self._runtime_enroll = self._runtime_enroll, enroll
        try:
            yield observed
            observed.finish(publish=False)
        except BaseException:
            self.close()
            raise
        finally:
            self._runtime_depth -= 1
            self._runtime_observation = previous
            self._runtime_enroll = previous_enroll
            observed.close()

    @contextmanager
    def _stage_read(self, *, pending_input=None):
        lifetime = self._last_explicit_discard
        with ExitStack() as stack:
            while True:
                try:
                    owner = stack.enter_context(
                        self.provider.phase_session(readonly=True, expected_history=self.history)
                    )
                except TransactionAdmissionBusy as error:
                    # Only a refused entry has proven that no read body ran.
                    # A hosted prompt may rejoin the admission queue once.
                    if (
                        type(error) is not TransactionAdmissionBusy
                        or pending_input is None
                        or self._retried_host_read
                    ):
                        raise
                else:
                    break
                self._retried_host_read = True
                self.require_open()
                pending_input.require_running()
                if self._last_explicit_discard != lifetime:
                    raise ValueError("host_preparation_observation_discarded")
            yield owner

    @contextmanager
    def stage(self, *, read_cancellation=None, runtime_cursor=None, host_only=False):
        self.require_open()
        if self._stage is not None:
            raise ValueError("host_preparation_stage_already_open")
        versions = None if self._changes is None else self._changes.capture(None)
        check = self._read_cancellation
        fixed_input = (
            type(check) is PendingInputCancellation
            and type(check).__call__ is _PENDING_CHECK
            and type(check).require_running is _PENDING_RUNNING
        )
        stage = _PreparationStage(self, versions, host_only and (check is None or fixed_input))
        self._stage = stage
        try:
            with (
                self.decode_events(),
                self._stage_read(
                    pending_input=check if host_only and fixed_input else None
                ) as owner,
                self.admission(owner, runtime_cursor=runtime_cursor) as (session, history),
                self.bind_session(session),
            ):
                if history != self.history:
                    raise ValueError("host_preparation_history_changed")
                stage.session = session
                observe = getattr(session, "observe_prompt_reads", None)
                stage.proof = None if observe is None else observe()
                if stage.proof is not None and (
                    type(stage.proof) is not CorePromptReadObservation
                    or stage.proof.history != self.history
                ):
                    raise ValueError("prompt_observation_invalid")
                if host_only and fixed_input:
                    # This cut only constructs host metadata. The checked private
                    # input is valid for the exact database proof; local stop and
                    # all subsequent release owners still run their own checks.
                    stage.answer(
                        ("pending_input", check),
                        dependencies=PROMPT_DEPENDENCIES,
                        read=check,
                        require_local=check.require_running,
                        snapshot_read=True,
                    )
                else:
                    self.require_input_current(session)
                if (
                    read_cancellation is not None
                    and read_cancellation is not self._read_cancellation
                ):
                    read_cancellation(session)
                yield stage
                self.require_open()
                session.require_coherent_read()
            cleanup = getattr(session, "_fact_cleanup_receipt", None)
            if cleanup is not None and cleanup.confirmed is not True:
                raise ValueError("host_preparation_cleanup_unconfirmed")
            self.require_open()
            if host_only:
                stage.check_lifetime(snapshot_read=True)
                if fixed_input:
                    check.require_running()
            stage.publish()
        except BaseException:
            self.close()
            raise
        finally:
            stage.session = None
            self._stage = None


class _PreparationStage:
    def __init__(self, owner, versions, host_snapshot):
        self.owner, self.versions = owner, versions
        self._host_snapshot = host_snapshot
        self.discard_revision = owner._discard_revision
        self.session = self.proof = None
        self._pending = {}

    def check_lifetime(self, *, snapshot_read):
        """Return whether this read can still borrow or publish prompt facts."""
        if self.discard_revision == self.owner._discard_revision:
            return True
        if (
            snapshot_read
            and self._host_snapshot
            and self.owner._last_explicit_discard <= self.discard_revision
        ):
            # This host reader owns a coherent readonly snapshot. A peer write
            # retires reuse across reads, while the freshly read value can
            # still serve this preliminary check. Explicit discards end the loan.
            return False
        raise ValueError("host_preparation_observation_discarded")

    def _require(self, *, snapshot_read):
        self.owner.require_open()
        if self.owner._stage is not self or self.session is None:
            raise ValueError("host_preparation_stage_unavailable")
        self.session.require_coherent_read()
        return self.check_lifetime(snapshot_read=snapshot_read)

    def answer(self, key, *, dependencies, read, require_local, deadline=None, snapshot_read=False):
        """Reuse only under current database/local change proof, never a TTL.

        Semantic credential/catalog deadlines and local custody still apply.
        Missing proof takes the ordinary reader. This is not exit authority.
        """
        reuse = self._require(snapshot_read=snapshot_read)
        key = key, frozenset(dependencies)
        owner = self.owner
        previous = self._pending.get(key, owner._answers.get(key)) if reuse else None
        if previous is not None and (
            monotonic() >= previous.deadline or self.proof is None or previous.version != self.proof
        ):
            owner._answers.pop(key, None)
            previous = None
        if previous is not None:
            self._require_value(previous.value, require_local)
            if self._require(snapshot_read=snapshot_read):
                return previous.value
        value = read(self.session)
        self._require_value(value, require_local)
        if not self._require(snapshot_read=snapshot_read):
            return value
        limit = float("inf") if deadline is None else deadline(value)
        if self._require(snapshot_read=snapshot_read):
            self._pending[key] = _Answer(value, self.proof, limit)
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
        self._require(snapshot_read=True)
        if (
            publication.storage_provider is not self.owner.provider
            or publication.history != self.owner.history
        ):
            raise ValueError("host_preparation_runtime_owner_changed")
        before = publication.cursor
        return self.answer(
            ("runtime_namespace", id(publication), before),
            dependencies=frozenset(
                ("plugin_runtime", item[0]) for item in publication.activation_namespace
            ),
            read=lambda session: session.preparation_changes.read(cursor=before, runtime_only=True),
            require_local=lambda _value: self.owner.require_open(),
            snapshot_read=True,
        )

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

        return self.answer(
            ("profile", id(profile)),
            dependencies=profile._configuration.dependency_keys
            | {("permissions", "*"), ("catalog", "*"), ("oauth", "*")},
            read=read,
            require_local=local,
            snapshot_read=True,
            deadline=lambda values: min((v.cutoff_ns / 1e9 for v in values), default=float("inf")),
        )

    def roles(self, roles):
        from branespace.app.services.agents.runs.sequential.preparation.initial.surface import (
            _resolve_presenter_session,
        )

        from .storage import require_profile_readiness_after_read

        def read(session):
            observations = []
            roles._scope._run_while_active(
                lambda: roles._require_current(
                    storage_session=session, readiness=observations, preliminary=True
                )
            )
            return tuple(observations)

        def local(observations):
            if roles._owner_thread != get_ident() or datetime.now(UTC) >= roles._challenge_expires:
                raise ValueError("host_preparation_roles_expired")
            roles._scope._run_while_active(
                lambda: roles.profile._require_captured_binding(
                    roles.binding,
                    computer=roles.computer,
                    memory=roles.memory,
                    _preliminary=True,
                    storage_session=self.session,
                )
            )
            configuration = roles.profile._configuration
            configuration.lease.require_local_configuration(configuration)
            configuration._require_profile_matches(roles.profile)
            require_profile_readiness_after_read(roles.profile, observations)
            _resolve_presenter_session(
                roles._surface,
                mounted_runtime=roles.profile.mounted_runtime,
                challenge_expires=roles._challenge_expires,
                delegation_lifetime_seconds=roles.computer.policy.payload[
                    "delegation_lifetime_seconds"
                ],
                preliminary=True,
                storage_session=self.session,
            )

        expires = monotonic() + (roles._challenge_expires - datetime.now(UTC)).total_seconds()
        if roles._surface.remote is not None:
            # Remote-channel currentness is an external managed authority
            # boundary. It remains fresh even when this is a host-only caller.
            value = read(self.session)
            local(value)
            return value
        return self.answer(
            ("roles", id(roles)),
            dependencies=roles.profile._configuration.dependency_keys
            | {("permissions", "*"), ("catalog", "*"), ("oauth", "*"), ("delegation_policy", "*")},
            read=read,
            require_local=local,
            snapshot_read=True,
            deadline=lambda values: min((expires, *(v.cutoff_ns / 1e9 for v in values))),
        )

    def publish(self):
        changes = self.owner._changes
        answers = self.owner._answers
        if (
            changes is None
            or self.proof is None
            or self.discard_revision != self.owner._discard_revision
            or not changes.current(self.versions, publishing=True)
        ):
            return
        for key, answer in self._pending.items():
            if monotonic() < answer.deadline:
                answers[key] = answer
        if len(answers) > 128:
            # A pathological preparation loses reuse, never admission behavior.
            answers.clear()
