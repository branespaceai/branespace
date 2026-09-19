from __future__ import annotations

from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.permissions.store import SQLitePermissionGrantStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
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
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.permissions.grants import PermissionGrantService

from .dtos import PermissionGrantCommandResult, PermissionRevokeCommandResult


class PermissionGrantCommandError(RuntimeError):
    """Raised when a permission grant command cannot be attempted."""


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
    )


def _grant_permission_through_lifecycle(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    risk_class: str,
    actor_id: str | None = None,
) -> PermissionGrantCommandResult:
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        raise PermissionGrantCommandError(
            "Branespace home is not initialized; run `branespace init` first."
        )

    try:
        normalized_risk_class = validate_risk_class(risk_class)
        with closing(connect_database(db_path)) as connection:
            grant_store = SQLitePermissionGrantStore(connection)
            existing = grant_store.get(
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
                risk_class=normalized_risk_class,
            )
            already_granted = (
                existing is not None and existing.status is PermissionGrantStatus.ACTIVE
            )
            reactivated = existing is not None and existing.status is PermissionGrantStatus.REVOKED
            record = PermissionGrantService(
                grants=grant_store,
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            ).grant(
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
                risk_class=normalized_risk_class,
                actor_id=actor_id,
            )
    except PermissionValidationError as exc:
        raise PermissionGrantCommandError(str(exc)) from exc
    except DATABASE_OPERATION_ERRORS as exc:
        raise PermissionGrantCommandError(f"Permission grant command failed: {exc}") from exc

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
) -> PermissionRevokeCommandResult:
    require_permission_grant_command_allowed(
        PERMISSION_GRANTS_REVOKE_COMMAND,
        command_origin,
        actor_id,
        PermissionGrantCommandError,
    )
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        raise PermissionGrantCommandError(
            "Branespace home is not initialized; run `branespace init` first."
        )

    try:
        normalized_risk_class = validate_risk_class(risk_class)
        with closing(connect_database(db_path)) as connection:
            result = PermissionGrantService(
                grants=SQLitePermissionGrantStore(connection),
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            ).revoke(
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
                risk_class=normalized_risk_class,
                actor_id=actor_id,
            )
    except PermissionValidationError as exc:
        raise PermissionGrantCommandError(str(exc)) from exc
    except DATABASE_OPERATION_ERRORS as exc:
        raise PermissionGrantCommandError(f"Permission revoke command failed: {exc}") from exc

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
