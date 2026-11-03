"""Focused authority bypass for legacy maintenance state-machine fixtures."""

from functools import cached_property
from types import SimpleNamespace

from branespace.app.services.relevance.persistence.projections import RelevanceProjectionStorage
from tests.integration.relevance.maintenance._fixtures import (
    acquire_without_maintenance_grant_for_test,
)
from tests.support.substrate.home import sqlite_storage_provider


class LegacyAuthorizedMaintenanceHarness:
    _native_vector_layouts = None

    @cached_property
    def _storage(self):
        """Manual state-machine owners still use the real local persistence boundary."""
        return RelevanceProjectionStorage(
            self._app_home,
            storage_provider=sqlite_storage_provider(self._app_home),
        )

    def source_is_fully_promoted(self, **_values):
        # Synthetic state-machine fixtures always exercise full planning.
        return False

    def _authority_scope_for_record(self, record, *, storage=None):
        return SimpleNamespace(record=record)

    def _active_authority_scopes(self, *, storage=None):
        return (SimpleNamespace(),)

    def _require_authorization(self, authority_scope, *, storage=None) -> None:
        del authority_scope, storage

    def _acquire_job(self, *, record, authority_scope, now):
        del authority_scope
        return acquire_without_maintenance_grant_for_test(
            home=self._app_home,
            custody=self._job_custody,
            record=record,
            now=now,
        )


__all__ = ("LegacyAuthorizedMaintenanceHarness",)
