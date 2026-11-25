"""Inspect and withdraw remembered tool consent without needing a live tool binding."""

from datetime import UTC, datetime

from branespace.app.services.agents.runs.function_tools.inspection.turn_facts import (
    require_function_tool_turn,
)
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
)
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


class RememberedToolConsentService:
    def __init__(self, *, storage_provider, expected_history=None):
        if storage_provider is None:
            raise TypeError("Remembered consent requires a storage provider.")
        self.provider = storage_provider
        self._history, self._principal = expected_history, None

    def _require_current(self, session, scope=None):
        if scope is not None:
            session.require_participants(scope)
        history = session.history.require_current(self._history, scope=scope)
        principal = require_personal_scope(session)
        session.ownership.require_private_scope(principal)
        if self._principal is not None and principal != self._principal:
            raise RememberedConsentManagementUnavailable("remembered_consent_owner_changed")
        self._history, self._principal = history, principal
        return principal

    def list(self, *, profile_id, after_id=None):
        validate_preset_id(profile_id)
        if after_id is not None:
            require_correlation_id(after_id)
        try:
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                principal = self._require_current(session)
                records = session.tool_approvals.remembered.list_for_profile(
                    profile_id, limit=51, after_id=after_id or "", principal_scope=principal
                )
                for record in records:
                    require_private_consent(session, record, principal)
                self._require_current(session)
                return {
                    "profile_id": profile_id,
                    "approvals": [_projection(record) for record in records[:50]],
                    "next_cursor": records[49].payload["consent_id"] if len(records) > 50 else None,
                }
        except Exception:
            raise RememberedConsentManagementUnavailable(
                "remembered_consent_inspection_unavailable"
            ) from None

    def revoke(self, *, profile_id, consent_id, expected_revision, command_origin):
        validate_preset_id(profile_id)
        require_correlation_id(consent_id)
        if type(expected_revision) is not int or expected_revision not in (1, 2):
            raise RememberedConsentManagementUnavailable("remembered_consent_revision_invalid")
        _POLICY.require_allowed(CommandRequest(command_name=_REVOKE, origin=command_origin))
        attempted = False
        try:
            with self.provider.session() as session:
                store = session.tool_approvals.remembered
                with session.transaction() as scope:
                    principal = self._require_current(session, scope)
                    expected = store.get(consent_id, principal_scope=principal)
                    if (
                        expected is None
                        or expected.payload["scope"] == "request"
                        or expected.source_profile_id != profile_id
                    ):
                        raise RememberedConsentManagementUnavailable("remembered_consent_not_found")
                    require_private_consent(session, expected, principal)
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
                    self._require_current(session, scope)
                with session.read_snapshot():
                    principal = self._require_current(session)
                    if store.get(consent_id, principal_scope=principal) != result:
                        raise ValueError
                    require_private_consent(session, result, principal)
                return _projection(result)
        except Exception:
            if attempted:
                raise RememberedConsentManagementOutcomeUnknown(
                    "remembered_consent_revocation_unconfirmed"
                ) from None
            raise RememberedConsentManagementUnavailable(
                "remembered_consent_revocation_unavailable"
            ) from None


def require_private_consent(session, record, principal):
    """The source operation inherits its exact, canonically checked private turn."""
    value = record.payload
    source = value["source_approval"]
    rows = session.function_tool_turns.for_run(job_id=source["job_id"], run_id=source["run_id"])
    if rows is None:
        raise RememberedConsentManagementUnavailable("remembered_consent_parent_unavailable")
    turn = require_function_tool_turn(rows)
    if (
        turn.selection.preset_id != record.source_profile_id
        or value["scope"] != "profile"
        and turn.conversation_id != value["conversation_id"]
        or session.conversations.get_private_session(turn.conversation_id, principal) is None
    ):
        raise RememberedConsentManagementUnavailable("remembered_consent_parent_unavailable")


def list_remembered_tool_consents(
    *, storage_provider, profile_id, after_id=None, expected_history=None
):
    return RememberedToolConsentService(
        storage_provider=storage_provider, expected_history=expected_history
    ).list(profile_id=profile_id, after_id=after_id)


def revoke_remembered_tool_consent(
    *,
    storage_provider,
    profile_id,
    consent_id,
    expected_revision,
    command_origin,
    expected_history=None,
):
    return RememberedToolConsentService(
        storage_provider=storage_provider, expected_history=expected_history
    ).revoke(
        profile_id=profile_id,
        consent_id=consent_id,
        expected_revision=expected_revision,
        command_origin=command_origin,
    )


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
