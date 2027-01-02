"""Logical worker custody; each observation owns a short selected snapshot."""

from contextlib import contextmanager
from threading import get_ident

from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrantStatus
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.relevance.relevance_queries import (
    RelevanceQueryAuthorityFacts,
    RelevanceQueryAuthorityRequest,
    RelevanceQueryMessageFacts,
    RelevanceQueryMessageRequest,
)
from branespace.kernel.services.permissions.scoped_grants import effective_scoped_grant

from .operations import query_storage


class RelevanceQueryStorageReads:
    """Retain no authorization result or open transaction between checks.

    The invocation worker owns logical custody, independently of its caller's wait.
    Native transport reuse belongs to the selected provider's resource owner.
    Preparation and later recovery observations still use independent sessions.
    A failed observation poisons this scope instead of reopening or retrying it.
    """

    def __init__(self, open_storage, *, open_projection=None, open_read=None):
        self._open_storage = open_storage
        self._open_projection = open_projection
        self._open_read = open_read
        self._thread = None
        self._used = False
        self._failed = False
        self._observing = False

    @contextmanager
    def scope(self):
        if self._used:
            raise CoreStorageUnavailable("Query read scope was already used.")
        self._used = True
        self._thread = get_ident()
        try:
            yield
        finally:
            self._thread = None

    def snapshot(self):
        return self._observe(
            self._ordinary_snapshot if self._open_read is None else self._open_read
        )

    def projection_snapshot(self, *, generation, authorization_digest, vector_space):
        if self._open_projection is None:
            raise CoreStorageUnavailable("Projection query read scope is unavailable.")
        return self._observe(
            lambda: self._open_projection(
                generation=generation,
                authorization_digest=authorization_digest,
                vector_space=vector_space,
            )
        )

    def grant_record(self, storage, grant):
        """Read exact effective authority with closed native custody, inside this worker."""
        provider, history, principal = storage.provider, storage.history, storage.principal

        @contextmanager
        def acquire():
            facts = query_authority_facts(provider, history, principal, grant)
            if (
                storage.provider is not provider
                or storage.history != history
                or storage.principal != principal
            ):
                raise CoreStorageUnavailable("Query authority changed its selected owner.")
            yield facts

        with self._observe(acquire) as facts:
            return effective_scoped_grant(history, facts.grant_record, facts.grant_revision)

    @contextmanager
    def _ordinary_snapshot(self):
        with self._open_storage() as storage, storage.snapshot():
            yield storage

    @contextmanager
    def _observe(self, open_snapshot):
        active = self._thread is not None
        if active and (self._thread != get_ident() or self._failed or self._observing):
            raise CoreStorageUnavailable("Query read scope is unavailable.")
        if active:
            self._observing = True
        try:
            with open_snapshot() as storage:
                yield storage
        except BaseException:
            if active:
                self._failed = True
            raise
        finally:
            if active:
                self._observing = False


class RelevanceQueryGrantReads(RelevanceQueryStorageReads):
    def __init__(self, owner):
        super().__init__(lambda: query_storage(owner, readonly=True))
        self._owner = owner
        self._provider = owner._storage_provider
        self._history = owner._storage_history
        self._principal = owner._storage_principal

    def revision(self, grant):
        return self.closed_revision(grant)

    def closed_revision(self, grant):
        """Candidate closed acquisition; the original worker scope still fences it."""
        with self._observe(lambda: self._authority_facts(grant)) as facts:
            record = effective_scoped_grant(self._history, facts.grant_record, facts.grant_revision)
            return (
                facts.grant_revision
                if record is not None
                and record.status is ScopedPermissionGrantStatus.ACTIVE
                and record.to_grant() == grant
                else None
            )

    @contextmanager
    def _authority_facts(self, grant):
        if (
            self._owner._storage_provider is not self._provider
            or self._owner._storage_history != self._history
            or self._owner._storage_principal != self._principal
        ):
            raise CoreStorageUnavailable("Query authority changed its selected owner.")
        facts = query_authority_facts(self._provider, self._history, self._principal, grant)
        if (
            self._owner._storage_provider is not self._provider
            or self._owner._storage_history != self._history
            or self._owner._storage_principal != self._principal
        ):
            raise CoreStorageUnavailable("Query authority changed its selected owner.")
        yield facts


def query_authority_facts(provider, history, principal, grant):
    request = RelevanceQueryAuthorityRequest(history, principal, grant)
    facts = provider.relevance_query_authority_facts(request)
    if type(facts) is not RelevanceQueryAuthorityFacts or facts.request != request:
        raise CoreStorageUnavailable("Query authority returned foreign facts.")
    facts.__post_init__()
    if (
        facts.identity is None
        or PrincipalScope(facts.identity.principal_id, facts.identity.private_space_id) != principal
    ):
        raise CoreStorageUnavailable("Query private authority changed.")
    return facts


def query_message_facts(source, *, focus_conversation_id, message_ids):
    """Borrow only the caller's existing snapshot; restored histories stay generic."""
    if source.history.history_id != source.history.identity.history_id:
        return None
    request = RelevanceQueryMessageRequest(
        source.history, source.principal, focus_conversation_id, tuple(sorted(set(message_ids)))
    )
    facts = source.session.relevance_query_message_facts(request)
    if type(facts) is not RelevanceQueryMessageFacts or facts.request != request:
        raise CoreStorageUnavailable("Query message facts belong to another disclosure.")
    facts.__post_init__()
    return facts
