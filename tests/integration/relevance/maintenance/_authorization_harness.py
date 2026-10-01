"""Focused authority bypass for legacy maintenance state-machine fixtures."""

from types import SimpleNamespace

from tests.integration.relevance.maintenance._fixtures import (
    acquire_without_maintenance_grant_for_test,
)


class LegacyAuthorizedMaintenanceHarness:
    def source_is_fully_promoted(self, **_values):
        # Synthetic state-machine fixtures always exercise full planning.
        return False

    def _authority_scope_for_record(self, record):
        return SimpleNamespace(record=record)

    def _active_authority_scopes(self):
        return (SimpleNamespace(),)

    def _require_authorization(self, authority_scope) -> None:
        del authority_scope

    def _acquire_job(self, *, record, authority_scope, now):
        del authority_scope
        return acquire_without_maintenance_grant_for_test(
            home=self._app_home,
            custody=self._job_custody,
            record=record,
            now=now,
        )


__all__ = ("LegacyAuthorizedMaintenanceHarness",)
