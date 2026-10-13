"""Compose external history exclusion with selected native storage admission."""

from contextlib import contextmanager
from dataclasses import dataclass

from branespace.bootstrap.storage.history import CoreHistoryBinding, admitted_history
from branespace.kernel.domain.substrate.storage import CoreStorageRevision
from branespace.kernel.ports.substrate.namespace import ManagedStorageMaintenance


@dataclass(frozen=True, slots=True)
class HistoryBoundMaintenance:
    binding: CoreHistoryBinding
    native: ManagedStorageMaintenance

    def require_recorded_revision(self) -> None:
        with admitted_history(self.binding):
            self.native.require_recorded_revision()

    def migration_digest(self) -> str:
        return self.native.migration_digest()

    def maintain(
        self, before: CoreStorageRevision, migration_digest: str, *, repair: bool = False
    ) -> int:
        with admitted_history(self.binding):
            return self.native.maintain(before, migration_digest, repair=repair)


@dataclass(frozen=True, slots=True)
class HistoryBoundStorage:
    binding: CoreHistoryBinding
    native: object

    @contextmanager
    def session(self, *, readonly=False, wait_for_locks=True):
        options = {} if wait_for_locks else {"wait_for_locks": False}
        with (
            admitted_history(self.binding),
            self.native.session(readonly=readonly, **options) as session,
        ):
            yield session

    def runtime_session(self, *, readonly=False):
        return self.session(readonly=readonly)

    def preparation_reader(self):
        with admitted_history(self.binding):
            return HistoryBoundPreparationReader(self.binding, self.native.preparation_reader())


@dataclass(frozen=True, slots=True)
class HistoryBoundPreparationReader:
    binding: CoreHistoryBinding
    native: object

    def read(self, *, cursor=None, max_events=512, runtime_only=False):
        with admitted_history(self.binding):
            return self.native.read(cursor=cursor, max_events=max_events, runtime_only=runtime_only)

    def read_runtime_history(
        self,
        *,
        cursor,
        event_types,
        event_source,
        plugin_id,
        current_manifest_digest,
        limit,
        include_scoped=False,
        current_fallback_runtime_artifact_revision=None,
    ):
        with admitted_history(self.binding):
            return self.native.read_runtime_history(
                cursor=cursor,
                event_types=event_types,
                event_source=event_source,
                plugin_id=plugin_id,
                current_manifest_digest=current_manifest_digest,
                limit=limit,
                include_scoped=include_scoped,
                current_fallback_runtime_artifact_revision=current_fallback_runtime_artifact_revision,
            )

    def close(self):
        self.native.close()


@dataclass(frozen=True, slots=True)
class HistoryBoundNamespace:
    binding: CoreHistoryBinding
    native: object

    def provision(self):
        with admitted_history(self.binding):
            return self.native.provision()

    def provision_runtime_access(self):
        with admitted_history(self.binding):
            return self.native.provision_runtime_access()

    def start_service(self):
        with admitted_history(self.binding):
            return HistoryBoundHandle(self.binding, self.native.start_service())

    def operator_admission(self):
        with admitted_history(self.binding):
            return HistoryBoundHandle(self.binding, self.native.operator_admission())

    def drain(self):
        with admitted_history(self.binding):
            return self.native.drain()

    def resume_after_drain(self):
        with admitted_history(self.binding):
            return self.native.resume_after_drain()

    def inspect(self):
        with admitted_history(self.binding):
            return self.native.inspect()

    @contextmanager
    def maintenance(self, *, repair=False):
        with admitted_history(self.binding), self.native.maintenance(repair=repair) as session:
            yield session


@dataclass(frozen=True, slots=True)
class HistoryBoundHandle:
    binding: CoreHistoryBinding
    native: object

    @property
    def stamp(self):
        return self.native.stamp

    @contextmanager
    def admission(self, session):
        with admitted_history(self.binding), self.native.admission(session):
            yield

    def validate_transaction(self, session, scope):
        with admitted_history(self.binding):
            return self.native.validate_transaction(session, scope)

    def close(self):
        # Closing custody is permitted even after its authority has been withdrawn.
        self.native.close()
