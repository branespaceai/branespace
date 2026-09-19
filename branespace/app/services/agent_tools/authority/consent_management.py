"""Inspect and withdraw remembered MCP consent without needing a live tool binding."""

from contextlib import closing
from datetime import UTC, datetime

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.agent_run_delegations.remembered_approvals import (
    SQLiteRememberedToolApprovalStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.presets.composition_presets import validate_preset_id
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.services.commands import CommandPolicy

_REVOKE = "kernel.agent_tools.remembered_approval.revoke"
_POLICY = CommandPolicy(descriptors=(CommandDescriptor(_REVOKE, ("local.cli", "local.http")),))


class RememberedConsentManagementUnavailable(RuntimeError):
    """A fixed inspection/validation failure without any effect claim."""


class RememberedConsentManagementOutcomeUnknown(RuntimeError):
    """Revocation could not be acknowledged; inspect the same consent identity."""


def list_remembered_tool_consents(*, home, profile_id, after_id=None):
    validate_preset_id(profile_id)
    if after_id is not None:
        require_correlation_id(after_id)
    try:
        with (
            closing(connect_readonly_database(database_path(resolve_home(home)))) as connection,
            sqlite_read_snapshot(connection),
        ):
            store = SQLiteRememberedToolApprovalStore(
                connection, transactions=SQLiteUnitOfWork(connection)
            )
            records = store.list_for_profile(profile_id, limit=51, after_id=after_id or "")
            return {
                "profile_id": profile_id,
                "approvals": [_projection(record) for record in records[:50]],
                "next_cursor": records[49].payload["consent_id"] if len(records) > 50 else None,
            }
    except Exception:
        raise RememberedConsentManagementUnavailable(
            "remembered_consent_inspection_unavailable"
        ) from None


def revoke_remembered_tool_consent(
    *, home, profile_id, consent_id, expected_revision, command_origin
):
    validate_preset_id(profile_id)
    require_correlation_id(consent_id)
    if type(expected_revision) is not int or expected_revision not in (1, 2):
        raise RememberedConsentManagementUnavailable("remembered_consent_revision_invalid")
    _POLICY.require_allowed(CommandRequest(command_name=_REVOKE, origin=command_origin))
    attempted = False
    try:
        with closing(connect_existing_database(database_path(resolve_home(home)))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteRememberedToolApprovalStore(connection, transactions=transactions)
            with transactions.transaction() as scope:
                expected = store.get(consent_id)
                if expected is None or expected.payload["profile_id"] != profile_id:
                    raise RememberedConsentManagementUnavailable("remembered_consent_not_found")
                if expected.payload["state"] == "revoked":
                    return _projection(expected)
                if expected.payload["revision"] != expected_revision:
                    raise RememberedConsentManagementUnavailable(
                        "remembered_consent_revision_changed"
                    )
                attempted = True
                result = store.revoke(
                    scope=scope,
                    expected=expected,
                    now=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                )
            if store.get(consent_id) != result:
                raise ValueError
            return _projection(result)
    except Exception:
        if attempted:
            raise RememberedConsentManagementOutcomeUnknown(
                "remembered_consent_revocation_unconfirmed"
            ) from None
        raise RememberedConsentManagementUnavailable(
            "remembered_consent_revocation_unavailable"
        ) from None


def _projection(record):
    value = record.payload
    return {
        key: value[key]
        for key in (
            "consent_id",
            "revision",
            "state",
            "scope",
            "profile_id",
            "conversation_id",
            "tool_name",
            "source_id",
            "issued_at",
        )
    } | {
        "connection_binding_digest": value["source_approval"]["connection_binding_digest"],
        "provider_plugin_id": value["source_approval"]["provider"]["provider_plugin_id"],
    }
