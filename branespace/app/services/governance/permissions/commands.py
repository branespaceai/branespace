from __future__ import annotations

from pathlib import Path

from branespace.app.runtime.storage.selection import report_storage_cleanup_failure
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.governance.permissions import (
    PermissionGrantStatus,
    PermissionValidationError,
    validate_risk_class,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.governance.permissions import PermissionGrantReadError
from branespace.kernel.ports.substrate.transactions import (
    TransactionError,
    TransactionOutcomeUnknownError,
)
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.permissions.grants import PermissionGrantService

from .dtos import PermissionGrantCommandResult, PermissionRevokeCommandResult
from .storage import permission_storage_scope


class PermissionGrantCommandError(RuntimeError):
    """Raised when a permission grant command cannot be attempted."""


class PermissionGrantCommandOutcomeUnknown(PermissionGrantCommandError):
    """The durable grant transition is unconfirmed; do not retry automatically."""


_PERMISSION_STORAGE_ERRORS = (
    PermissionGrantReadError,
    CoreStorageUnavailable,
    ConversationStorageError,
    TransactionError,
)


PERMISSION_GRANTS_GRANT_COMMAND = "kernel.permission_grants.grant"
PERMISSION_GRANTS_REVOKE_COMMAND = "kernel.permission_grants.revoke"

PERMISSION_GRANT_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=PERMISSION_GRANTS_GRANT_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
        CommandDescriptor(
            name=PERMISSION_GRANTS_REVOKE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
    )
)


def require_permission_grant_command_allowed(
    command_name: str,
    command_origin: str | None,
    actor_id: str | None,
    error_type: type[RuntimeError],
) -> None:
    try:
        PERMISSION_GRANT_COMMAND_POLICY.require_allowed(
            CommandRequest(
                command_name=command_name,
                origin=command_origin,
                actor_id=actor_id,
            )
        )
    except (CommandValidationError, CommandPolicyDenied) as exc:
        raise error_type(str(exc)) from exc


def grant_permission(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    risk_class: str,
    command_origin: str | None,
    actor_id: str | None = None,
    storage_provider=None,
) -> PermissionGrantCommandResult:
    require_permission_grant_command_allowed(
        PERMISSION_GRANTS_GRANT_COMMAND,
        command_origin,
        actor_id,
        PermissionGrantCommandError,
    )
    return _grant_permission_through_lifecycle(
        home=home,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        risk_class=risk_class,
        actor_id=actor_id,
        storage_provider=storage_provider,
    )


def _grant_permission_through_lifecycle(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    risk_class: str,
    actor_id: str | None = None,
    storage_provider=None,
) -> PermissionGrantCommandResult:
    acknowledged = False
    try:
        normalized_risk_class = validate_risk_class(risk_class)
        with permission_storage_scope(home, storage_provider) as provider:
            with provider.session() as session, session.transaction() as scope:
                existing = session.permissions.get(
                    caller_plugin_id=caller_plugin_id,
                    capability_name=capability_name,
                    risk_class=normalized_risk_class,
                )
                already_granted = (
                    existing is not None and existing.status is PermissionGrantStatus.ACTIVE
                )
                reactivated = (
                    existing is not None and existing.status is PermissionGrantStatus.REVOKED
                )
                record = PermissionGrantService(
                    grants=session.permissions,
                    events=session.events,
                    transactions=session,
                ).grant_in_current_transaction(
                    scope=scope,
                    caller_plugin_id=caller_plugin_id,
                    capability_name=capability_name,
                    risk_class=normalized_risk_class,
                    actor_id=actor_id,
                )
            acknowledged = True
    except Exception as error:
        if acknowledged:
            report_storage_cleanup_failure()
        elif isinstance(error, TransactionOutcomeUnknownError):
            raise PermissionGrantCommandOutcomeUnknown(
                "Permission grant outcome is unconfirmed; inspect before retrying."
            ) from None
        elif isinstance(error, PermissionValidationError):
            raise PermissionGrantCommandError(str(error)) from None
        elif isinstance(error, _PERMISSION_STORAGE_ERRORS):
            raise PermissionGrantCommandError("Permission persistence is unavailable.") from None
        else:
            raise

    return PermissionGrantCommandResult(
        caller_plugin_id=record.caller_plugin_id,
        capability_name=record.capability_name,
        risk_class=record.risk_class.value,
        granted_by=record.granted_by,
        granted_at=record.granted_at,
        status=record.status.value,
        revoked_by=record.revoked_by,
        revoked_at=record.revoked_at,
        already_granted=already_granted,
        reactivated=reactivated,
    )


def revoke_permission(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    risk_class: str,
    command_origin: str | None,
    actor_id: str | None = None,
    storage_provider=None,
) -> PermissionRevokeCommandResult:
    require_permission_grant_command_allowed(
        PERMISSION_GRANTS_REVOKE_COMMAND,
        command_origin,
        actor_id,
        PermissionGrantCommandError,
    )
    acknowledged = False
    try:
        normalized_risk_class = validate_risk_class(risk_class)
        with permission_storage_scope(home, storage_provider) as provider:
            with provider.session() as session, session.transaction() as scope:
                result = PermissionGrantService(
                    grants=session.permissions,
                    events=session.events,
                    transactions=session,
                ).revoke_in_current_transaction(
                    scope=scope,
                    caller_plugin_id=caller_plugin_id,
                    capability_name=capability_name,
                    risk_class=normalized_risk_class,
                    actor_id=actor_id,
                )
            acknowledged = True
    except Exception as error:
        if acknowledged:
            report_storage_cleanup_failure()
        elif isinstance(error, TransactionOutcomeUnknownError):
            raise PermissionGrantCommandOutcomeUnknown(
                "Permission revoke outcome is unconfirmed; inspect before retrying."
            ) from None
        elif isinstance(error, PermissionValidationError):
            raise PermissionGrantCommandError(str(error)) from None
        elif isinstance(error, _PERMISSION_STORAGE_ERRORS):
            raise PermissionGrantCommandError("Permission persistence is unavailable.") from None
        else:
            raise

    record = result.record
    return PermissionRevokeCommandResult(
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        risk_class=normalized_risk_class.value,
        status=(record.status.value if record is not None else PermissionGrantStatus.REVOKED.value),
        revoked_by=(record.revoked_by if record is not None else None),
        revoked_at=(record.revoked_at if record is not None else None),
        grant_found=result.grant_found,
        already_revoked=result.already_revoked,
    )
