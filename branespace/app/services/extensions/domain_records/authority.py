from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.app.runtime.storage.selection import (
    close_selected_storage,
    report_storage_cleanup_failure,
    select_core_storage,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.domain_records.storage import (
    RecordSchemaUnavailable,
    RecordVersion,
    RecordVersionKey,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityKind,
    DomainRecordAuthorityModeDeclaration,
    DomainRecordAuthorityValidationError,
    domain_record_declaration_set_digest,
    selected_domain_record_authority_mode_id,
)
from branespace.kernel.domain.governance.identity import (
    LocalIdentityUnavailable,
    PrincipalScope,
    ResourceAuthorityError,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

from .catalog import ActivatedDomainRecordType, list_activated_domain_record_types


class DomainRecordAuthorityUnavailable(RuntimeError):
    """Raised when the selected authority cannot be proven current."""


class DomainRecordAuthorityConflict(ValueError):
    """The caller's observed dataset no longer matches the host-selected authority."""


class CoreLocalRecordStorage:
    """Captured personal record authority; a caller cannot select a different owner."""

    def __init__(self, home, *, provider=None, expected_history=None, storage_session=None):
        self.home = resolve_home(home)
        self._owner = None
        self._closed = self._acknowledged = False
        try:
            if provider is None:
                self._owner = select_core_storage(self.home)
                provider = self._owner.conversation_storage()
            self.provider = provider
            with (
                (
                    self.provider.session(readonly=True)
                    if storage_session is None
                    else nullcontext(storage_session)
                ) as session,
                session.read_snapshot() if storage_session is None else nullcontext(),
            ):
                session.require_coherent_read()
                self.history = session.history.require_current(
                    session.admitted_history if expected_history is None else expected_history
                )
                self.principal = self._personal_scope(session)
        except BaseException as error:
            self.close(error=error)
            raise

    def close(self, *, error=None):
        self._closed = True
        if self._owner is not None:
            close_selected_storage(self._owner, error=error)

    def __enter__(self):
        if self._closed:
            raise DomainRecordAuthorityUnavailable("Private record storage is closed.")
        return self

    def __exit__(self, kind, error, traceback):
        try:
            self.close(error=error)
        except Exception:
            if error is not None or not self._acknowledged:
                raise
            report_storage_cleanup_failure()

    def _personal_scope(self, session):
        identity = session.local_identity.read()
        if identity is None:
            raise CoreStorageUnavailable("Personal record ownership is unavailable.")
        principal = PrincipalScope(identity.principal_id, identity.private_space_id)
        session.ownership.require_private_scope(principal)
        return principal

    def require_current(self, session, scope=None):
        if scope is not None:
            session.require_participants(scope)
        session.history.require_current(self.history, scope=scope)
        if self._personal_scope(session) != self.principal:
            raise CoreStorageUnavailable("Personal record ownership changed.")

    @contextmanager
    def open(self, *, readonly=False):
        try:
            if self._closed:
                raise CoreStorageUnavailable("Private record storage is closed.")
            with self.provider.session(readonly=readonly) as session:
                with session.read_snapshot():
                    self.require_current(session)
                    session.domain_records = session.domain_records.for_private_scope(
                        self.principal
                    )
                    fields = getattr(session, "record_fields", None)
                    if fields is not None:
                        session.record_fields = fields.for_private_scope(self.principal)
                yield session
        except (
            CoreStorageUnavailable,
            ConversationStorageError,
            ResourceAuthorityError,
            LocalIdentityUnavailable,
        ) as exc:
            raise DomainRecordAuthorityUnavailable(
                "Private record storage is unavailable."
            ) from exc

    @contextmanager
    def snapshot(self):
        try:
            if self._closed:
                raise CoreStorageUnavailable("Private record storage is closed.")
            with (
                self.provider.phase_session(readonly=True, expected_history=self.history) as owner,
                owner.admitted_read() as (session, history),
            ):
                if history != self.history:
                    raise CoreStorageUnavailable("Private record history changed.")
                self.require_current(session)
                session.domain_records = session.domain_records.for_private_scope(self.principal)
                fields = getattr(session, "record_fields", None)
                if fields is not None:
                    session.record_fields = fields.for_private_scope(self.principal)
                yield session
                self.require_current(session)
            cleanup = getattr(session, "_fact_cleanup_receipt", None)
            if cleanup is not None and cleanup.confirmed is not True:
                raise CoreStorageUnavailable("Private record read cleanup is unconfirmed.")
        except (
            CoreStorageUnavailable,
            ConversationStorageError,
            ResourceAuthorityError,
            LocalIdentityUnavailable,
        ) as exc:
            raise DomainRecordAuthorityUnavailable(
                "Private record storage is unavailable."
            ) from exc

    @contextmanager
    def transaction(self, session):
        self._acknowledged = False
        with session.transaction() as scope:
            self.require_current(session, scope)
            yield scope
            self.require_current(session, scope)
        self._acknowledged = True

    @contextmanager
    def command_writer(self):
        """Bind private stores after the command's original fresh writer check."""
        self._acknowledged = committed = False
        try:
            if self._closed:
                raise CoreStorageUnavailable("Private record storage is closed.")
            with self.provider.session() as session:
                with self.transaction(session) as scope:
                    session.domain_records = session.domain_records.for_private_scope(
                        self.principal
                    )
                    fields = getattr(session, "record_fields", None)
                    if fields is not None:
                        session.record_fields = fields.for_private_scope(self.principal)
                    yield session, scope
                committed = True
            cleanup = getattr(session, "_fact_cleanup_receipt", None)
            if cleanup is not None and cleanup.confirmed is not True:
                raise TransactionOutcomeUnknownError("Committed record cleanup is unconfirmed.")
            self._acknowledged = True
        except TransactionOutcomeUnknownError:
            raise
        except BaseException as error:
            if committed:
                raise TransactionOutcomeUnknownError(
                    "Committed record owner is uncertain."
                ) from error
            if isinstance(
                error,
                (
                    CoreStorageUnavailable,
                    ConversationStorageError,
                    ResourceAuthorityError,
                    LocalIdentityUnavailable,
                ),
            ):
                raise DomainRecordAuthorityUnavailable(
                    "Private record storage is unavailable."
                ) from error
            raise


def core_local_record_storage(
    home, storage=None, *, provider=None, mounted_runtime=None, source_roots=()
):
    if storage is None:
        try:
            history = None
            if mounted_runtime is not None:
                publication = mounted_runtime.loading_result_for_host(
                    app_home=resolve_home(home),
                    source_roots=source_roots,
                )._publication_metadata
                if publication is not None:
                    if (
                        publication.home != resolve_home(home)
                        or type(publication.history) is not CoreHistoryAdmission
                    ):
                        raise DomainRecordAuthorityUnavailable(
                            "Record runtime binding is unavailable."
                        )
                    if provider is None:
                        provider = publication.storage_provider
                    history = publication.history
            return CoreLocalRecordStorage(home, provider=provider, expected_history=history)
        except (
            CoreStorageUnavailable,
            ConversationStorageError,
            ResourceAuthorityError,
            LocalIdentityUnavailable,
        ) as exc:
            raise DomainRecordAuthorityUnavailable(
                "Private record storage is unavailable."
            ) from exc
    if type(storage) is not CoreLocalRecordStorage or storage.home != resolve_home(home):
        raise DomainRecordAuthorityUnavailable("Private record storage binding is unavailable.")
    return storage


@contextmanager
def core_local_record_storage_scope(home, storage=None, **options):
    """Own a standalone authority for the operation; injected authorities remain borrowed."""
    captured = core_local_record_storage(home, storage, **options)
    if storage is not None:
        yield captured
    else:
        with captured:
            yield captured


@dataclass(frozen=True, slots=True)
class ResolvedDomainRecordAuthority:
    mode: DomainRecordAuthorityModeDeclaration
    settings_revision: str | None

    @property
    def is_core_local(self) -> bool:
        return self.mode.kind is DomainRecordAuthorityKind.CORE_LOCAL

    @property
    def is_plugin_local(self) -> bool:
        return self.mode.kind is DomainRecordAuthorityKind.PLUGIN_LOCAL_PROVIDER

    @property
    def is_external(self) -> bool:
        return self.mode.kind is DomainRecordAuthorityKind.EXTERNAL_PROVIDER

    @property
    def is_local(self) -> bool:
        return self.is_core_local or self.is_plugin_local


def resolve_domain_record_authority(
    *,
    app_home: Path,
    activated: ActivatedDomainRecordType,
    storage_session,
) -> ResolvedDomainRecordAuthority:
    declaration = activated.authority
    if declaration is None:
        return ResolvedDomainRecordAuthority(
            mode=DomainRecordAuthorityModeDeclaration(
                id="local",
                kind=DomainRecordAuthorityKind.CORE_LOCAL,
            ),
            settings_revision=None,
        )

    default_mode = _mode(declaration.modes, declaration.default_mode)
    try:
        snapshot = storage_session.settings.get(plugin_id=activated.declaring_plugin_id)
    except Exception as exc:
        raise DomainRecordAuthorityUnavailable(
            "Domain-record authority settings are unavailable."
        ) from exc

    if snapshot is None:
        return ResolvedDomainRecordAuthority(mode=default_mode, settings_revision=None)

    if (
        activated.plugin_version is None
        or activated.manifest_digest is None
        or snapshot.plugin_version != activated.plugin_version
        or snapshot.manifest_digest != activated.manifest_digest
    ):
        raise DomainRecordAuthorityUnavailable(
            "Domain-record authority settings do not match the activated plugin release."
        )
    try:
        selected = selected_domain_record_authority_mode_id(
            declaration,
            snapshot.settings,
        )
    except DomainRecordAuthorityValidationError as exc:
        raise DomainRecordAuthorityUnavailable(
            "Domain-record authority selection is unavailable."
        ) from exc
    return ResolvedDomainRecordAuthority(
        mode=_mode(declaration.modes, selected),
        settings_revision=snapshot.revision,
    )


def local_domain_record_authority_coordinate_digest(
    records: tuple[ActivatedDomainRecordType, ...],
    *,
    selected: ResolvedDomainRecordAuthority,
) -> str:
    # Preserve the v1 shape (and pre-settings coordinates), but not a mutable
    # configuration revision in the identity of the canonical local dataset.
    return _local_coordinate_digest(records, selected=selected, settings_revision=None)


def _local_coordinate_digest(
    records: tuple[ActivatedDomainRecordType, ...],
    *,
    selected: ResolvedDomainRecordAuthority,
    settings_revision: str | None,
) -> str:
    anchor = records[0]
    payload = {
        "protocol": "branespace.domain_record_authority_coordinate.v1",
        "kind": "core_local",
        "declaring_plugin_id": anchor.declaring_plugin_id,
        "plugin_version": anchor.plugin_version,
        "manifest_digest": anchor.manifest_digest,
        "runtime_artifact_revision": anchor.runtime_artifact_revision,
        "mode_id": selected.mode.id,
        "settings_revision": settings_revision,
        "authority_declaration_digest": anchor.authority_digest,
        "record_declaration_set_digest": domain_record_declaration_set_digest(
            anchor.declaring_plugin_id,
            tuple(item.declaration for item in records),
        ),
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def require_expected_domain_record_authority(
    authority: ResolvedDomainRecordAuthority,
    expected: Mapping[str, Any] | None,
    *,
    scope_digest: str | None = None,
) -> None:
    """Compare host-owned coordinates; this never selects a dataset or grants access."""
    if expected is None:
        return
    if (
        set(expected) != {"mode_id", "settings_revision", "scope_digest"}
        or expected["mode_id"] != authority.mode.id
        or (
            not authority.is_core_local
            and expected["settings_revision"] != authority.settings_revision
        )
        or (scope_digest is not None and expected["scope_digest"] != scope_digest)
    ):
        raise DomainRecordAuthorityConflict("Domain-record authority changed. Reopen the record.")


def require_expected_local_domain_record_authority(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    declaring_plugin_id: str,
    expected_authority: Mapping[str, Any] | None,
    storage_session=None,
) -> None:
    records = tuple(
        item
        for item in list_activated_domain_record_types(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            storage_session=storage_session,
        )
        if item.declaring_plugin_id == declaring_plugin_id
    )
    if not records:
        raise DomainRecordAuthorityConflict("Domain-record authority is no longer current.")
    authority = resolve_domain_record_authority(
        app_home=app_home, activated=records[0], storage_session=storage_session
    )
    if not authority.is_core_local:
        raise DomainRecordAuthorityConflict("Domain-record authority changed. Reopen the record.")
    require_expected_domain_record_authority(
        authority,
        expected_authority,
        scope_digest=local_domain_record_authority_coordinate_digest(records, selected=authority),
    )


def _mode(
    modes: tuple[DomainRecordAuthorityModeDeclaration, ...],
    mode_id: str,
) -> DomainRecordAuthorityModeDeclaration:
    matches = tuple(mode for mode in modes if mode.id == mode_id)
    if len(matches) != 1:
        raise DomainRecordAuthorityUnavailable("Domain-record authority selection is unavailable.")
    return matches[0]


__all__ = (
    "DomainRecordAuthorityConflict",
    "local_domain_record_authority_coordinate_digest",
    "require_expected_domain_record_authority",
    "require_expected_local_domain_record_authority",
    "DomainRecordAuthorityUnavailable",
    "ResolvedDomainRecordAuthority",
    "resolve_domain_record_authority",
)


def _record_fields(session, activated):
    fields = getattr(session, "record_fields", None)
    if fields is None or activated.schema_request is None:
        raise RecordSchemaUnavailable("Selected native record fields are unavailable.")
    return fields


def publish_record_fields(session, *, activated, row, document, scope):
    _record_fields(session, activated).publish(
        request=activated.schema_request,
        record_type_id=activated.declaration.record_type_id,
        version=RecordVersion(
            row.record_id,
            row.revision,
            row.current_version_brane_id,
            row.content_object_id,
            row.changed_event_id,
        ),
        document=document,
        scope=scope,
    )


def read_record_fields(session, *, activated, row):
    # A tombstone changes the current lifecycle event, not the retained version.
    return _record_fields(session, activated).read(
        request=activated.schema_request,
        record_type_id=activated.declaration.record_type_id,
        version=RecordVersionKey(
            row.record_id,
            row.revision,
            row.current_version_brane_id,
            row.content_object_id,
        ),
    )
