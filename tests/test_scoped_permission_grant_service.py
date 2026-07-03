from __future__ import annotations

import unittest

from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.domain.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
    ScopedPermissionValidationError,
    scoped_authority_scope_digest,
)

SCOPE = {"schema_version": 1}


class ScopedPermissionGrantRecordDomainTests(unittest.TestCase):
    def test_scoped_grant_rejects_invalid_digest(self) -> None:
        with self.assertRaises(ScopedPermissionValidationError):
            ScopedPermissionGrant(
                caller_plugin_id="core.chat",
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id="model.infer.authority_scope.v1",
                authority_scope_digest="sha256:" + "g" * 64,
            )

    def test_active_scoped_record_rejects_revoke_metadata(self) -> None:
        with self.assertRaises(ScopedPermissionValidationError):
            ScopedPermissionGrantRecord(
                caller_plugin_id="core.chat",
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id="model.infer.authority_scope.v1",
                authority_scope=SCOPE,
                authority_scope_digest=scoped_authority_scope_digest(SCOPE),
                granted_by="grant-user",
                granted_at="2026-07-03T00:00:00.000Z",
                status=ScopedPermissionGrantStatus.ACTIVE,
                revoked_by="revoke-user",
                revoked_at=None,
            )

    def test_scoped_record_rejects_digest_that_does_not_match_scope(self) -> None:
        with self.assertRaises(ScopedPermissionValidationError):
            ScopedPermissionGrantRecord(
                caller_plugin_id="core.chat",
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id="model.infer.authority_scope.v1",
                authority_scope=SCOPE,
                authority_scope_digest="sha256:" + "a" * 64,
                granted_by="grant-user",
                granted_at="2026-07-03T00:00:00.000Z",
            )

    def test_revoked_scoped_record_to_grant_fails(self) -> None:
        record = ScopedPermissionGrantRecord(
            caller_plugin_id="core.chat",
            capability_name="model.infer",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id="model.infer.authority_scope.v1",
            authority_scope=SCOPE,
            authority_scope_digest=scoped_authority_scope_digest(SCOPE),
            granted_by="grant-user",
            granted_at="2026-07-03T00:00:00.000Z",
            status=ScopedPermissionGrantStatus.REVOKED,
            revoked_by="revoke-user",
            revoked_at="2026-07-03T00:00:01.000Z",
        )

        with self.assertRaises(ScopedPermissionValidationError):
            record.to_grant()
