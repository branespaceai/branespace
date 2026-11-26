"""Borrow raw permission facts from one already admitted host storage phase."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from threading import get_ident

from branespace.app.services.extensions.runtime.mounted.publication_metadata import (
    RuntimePublicationMetadata,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangeCursor,
    ProfilePreparationChanges,
)
from branespace.kernel.domain.governance.permissions import (
    PermissionGrantRecord,
    PermissionGrantStatus,
)
from branespace.kernel.ports.external_authorizations.resources import OAuthPermissionObservation
from branespace.kernel.ports.governance.authority_storage import (
    RuntimeAuthorityFacts,
    RuntimeAuthorityRequest,
)
from branespace.kernel.ports.governance.permissions import PermissionGrantReadError

_FACTORY = object()
_UNAVAILABLE = "Current permission facts are unavailable."


@dataclass(slots=True)
class _BorrowLifetime:
    closed: bool = False


@dataclass(frozen=True, slots=True)
class _RuntimePermissionFacts:
    facts: RuntimeAuthorityFacts
    lifetime: _BorrowLifetime
    thread: int

    def require_issued(self):
        if self.lifetime.closed or self.thread != get_ident():
            raise PermissionGrantReadError(_UNAVAILABLE)

    @property
    def history(self):
        self.require_issued()
        return self.facts.request.history

    @property
    def permissions(self):
        self.require_issued()
        return self.facts.permissions

    def require_permissions_selector(self, caller, capability):
        self.require_issued()
        selected = self.facts.request.permission_request
        if selected is None or (selected.caller_plugin_id, selected.capability_name) != (
            caller,
            capability,
        ):
            raise PermissionGrantReadError(_UNAVAILABLE)

    def require_runtime_cursor(self, expected):
        self.require_issued()
        require_permission_runtime_cursor(self.facts, expected)


def require_permission_runtime_cursor(facts, expected):
    """Check the exact admitted runtime frontier returned by the closed grant owner."""
    if (
        facts.request.runtime_cursors != (expected,)
        or type(facts.runtime_changes) is not tuple
        or len(facts.runtime_changes) != 1
    ):
        raise PermissionGrantReadError(_UNAVAILABLE)
    (changes,) = facts.runtime_changes
    if (
        type(changes) is not ProfilePreparationChanges
        or changes.invalidate_all is not False
        or type(changes.changed_keys) is not frozenset
        or changes.changed_keys
        or changes.reason is not None
        or type(changes.cursor) is not ProfilePreparationChangeCursor
    ):
        raise PermissionGrantReadError(_UNAVAILABLE)
    cursor = changes.cursor
    if (
        (cursor.store_id, cursor.history_id) != (expected.store_id, expected.history_id)
        or type(cursor.sequence) is not int
        or not expected.sequence <= cursor.sequence < 2**63
        or cursor.sequence == expected.sequence
        and cursor != expected
        or cursor.sequence > 0
        and any(
            type(value) is not str or not value
            for value in (
                cursor.event_id,
                cursor.event_type,
                cursor.event_source,
            )
        )
    ):
        raise PermissionGrantReadError(_UNAVAILABLE)


@dataclass(frozen=True, slots=True, repr=False)
class PermissionAdmissionObservation:
    """A lifetime-bound input, never a stored permission or routing decision."""

    _facts: OAuthPermissionObservation
    _home: Path
    _provider: object
    _runtime: object
    _publication: RuntimePublicationMetadata
    _caller_plugin_id: str
    _capability_name: str
    _factory: object = field(repr=False)
    _borrow: _BorrowLifetime | None = field(default=None, repr=False)

    def __post_init__(self):
        if self._factory is not _FACTORY:
            raise PermissionGrantReadError(_UNAVAILABLE)

    @classmethod
    def from_current_facts(
        cls, *, facts, phase, home, provider, runtime, caller_plugin_id, capability_name
    ) -> PermissionAdmissionObservation:
        try:
            return cls.from_resource_observation(
                facts=facts.read_permissions(phase),
                home=home,
                provider=provider,
                runtime=runtime,
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
            )
        except Exception as exc:
            raise PermissionGrantReadError(_UNAVAILABLE) from exc

    @classmethod
    def from_resource_observation(
        cls, *, facts, home, provider, runtime, caller_plugin_id, capability_name, _borrow=None
    ) -> PermissionAdmissionObservation:
        try:
            publication, app_home = runtime._publication_metadata, resolve_home(home)
            _require_binding(
                facts, publication, app_home, provider, caller_plugin_id, capability_name
            )
            return cls(
                facts,
                app_home,
                provider,
                runtime,
                publication,
                caller_plugin_id,
                capability_name,
                _FACTORY,
                _borrow,
            )
        except Exception as exc:
            raise PermissionGrantReadError(_UNAVAILABLE) from exc

    @classmethod
    @contextmanager
    def for_resource_observation(cls, **values):
        """Use closed facts for this immediate host check, never a later boundary."""
        lifetime = _BorrowLifetime()
        try:
            yield cls.from_resource_observation(**values, _borrow=lifetime)
        finally:
            lifetime.closed = True

    @classmethod
    @contextmanager
    def for_runtime_authority(cls, *, facts, **values):
        """Consume one closed permission acquisition at this host boundary only."""
        lifetime = _BorrowLifetime()
        try:
            if (
                type(facts) is not RuntimeAuthorityFacts
                or type(facts.request) is not RuntimeAuthorityRequest
                or facts.request.settings_plugin_ids
                or facts.request.scoped_grants
                or facts.request.include_identity
                or facts.settings
                or facts.scoped_grants
                or facts.identity is not None
            ):
                raise PermissionGrantReadError(_UNAVAILABLE)
            facts.request.__post_init__()
            yield cls.from_resource_observation(
                facts=_RuntimePermissionFacts(facts, lifetime, get_ident()),
                **values,
                _borrow=lifetime,
            )
        finally:
            lifetime.closed = True

    @classmethod
    @contextmanager
    def for_writer_facts(
        cls,
        *,
        facts,
        session,
        scope,
        checkpoint,
        home,
        provider,
        runtime,
        caller_plugin_id,
        capability_name,
    ):
        """Lend raw grants only while the original writer acquisition is unchanged.

        The caller captures checkpoint before reading facts. Neither constructing
        this view nor consuming it can legitimize an intervening mutation. Exit
        revokes the view before the journal performs its own writes.
        """
        with facts.bind_writer_permissions(
            session=session, scope=scope, checkpoint=checkpoint
        ) as observation:
            yield cls.from_resource_observation(
                facts=observation,
                home=home,
                provider=provider,
                runtime=runtime,
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
            )

    def require_grants(
        self, *, home, provider, runtime, caller_plugin_id, capability_name
    ) -> tuple[PermissionGrantRecord, ...]:
        try:
            if (
                self._factory is not _FACTORY
                or self._borrow is not None
                and self._borrow.closed
                or resolve_home(home) != self._home
                or provider is not self._provider
                or runtime is not self._runtime
                or runtime._publication_metadata is not self._publication
                or caller_plugin_id != self._caller_plugin_id
                or capability_name != self._capability_name
            ):
                raise PermissionGrantReadError(_UNAVAILABLE)
            _require_binding(
                self._facts,
                self._publication,
                self._home,
                provider,
                caller_plugin_id,
                capability_name,
            )
            return self._facts.permissions
        except Exception as exc:
            raise PermissionGrantReadError(_UNAVAILABLE) from exc


def _require_binding(facts, publication, home, provider, caller, capability):
    facts.require_issued()
    facts.require_permissions_selector(caller, capability)
    if (
        type(publication) is not RuntimePublicationMetadata
        or publication.home != home
        or publication.storage_provider is not provider
        or publication.history is None
        or facts.history != publication.history
    ):
        raise PermissionGrantReadError(_UNAVAILABLE)
    facts.require_runtime_cursor(publication.cursor)
    records = facts.permissions
    if (
        type(records) is not tuple
        or len(records) > 100
        or any(
            type(record) is not PermissionGrantRecord
            or record.status is not PermissionGrantStatus.ACTIVE
            or record.caller_plugin_id != caller
            or record.capability_name != capability
            for record in records
        )
        or len({record.risk_class for record in records}) != len(records)
    ):
        raise PermissionGrantReadError(_UNAVAILABLE)
