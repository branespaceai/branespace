"""Native-owner commands for the selected personal database and physical files."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path

from branespace.app.runtime.custody import personal_backup
from branespace.app.services.backups import personal_restore
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.storage import (
    MAX_BACKUP_TABLES,
    MAX_OBJECT_REFERENCES,
    BackupCapacityExceeded,
)

_POSTGRESQL_TOOLS = (
    "For PostgreSQL 17, use --native-tool-directory with pg_dump and pg_restore 17.11. "
    "Both version lines must be exact, without packaging suffixes."
)

_CAPACITY_MESSAGE = (
    "This workspace exceeds the backup capacity of this version. "
    f"It supports up to {MAX_OBJECT_REFERENCES:,} object links and {MAX_BACKUP_TABLES} tables "
    "within the backup index size limit. Keep the workspace and your last verified backup."
)

CommandHandler = Callable[[argparse.Namespace], int]
ParserArgumentAdder = Callable[[argparse.ArgumentParser], None]


def register_backup_parsers(
    subcommands: argparse._SubParsersAction[argparse.ArgumentParser],
    *,
    add_home_argument: ParserArgumentAdder,
    run_backup_create: CommandHandler,
    run_backup_verify: CommandHandler,
    run_backup_restore: CommandHandler,
) -> None:
    backup = subcommands.add_parser(
        "backup", help="Back up or recover this instance's selected database and physical files."
    )
    actions = backup.add_subparsers(dest="backup_command", required=True)
    create = actions.add_parser(
        "create", help="Back up a personal instance; pause and restart an idle installed service."
    )
    add_home_argument(create)
    create.add_argument("--destination", type=Path, required=True, help="New backup directory.")
    create.add_argument(
        "--admission-directory",
        type=Path,
        help=(
            "First backup without a registered service requires a private recovery directory "
            "outside the home and snapshot. Keep it for recovery."
        ),
    )
    _tools(create)
    create.set_defaults(func=run_backup_create)

    verify = actions.add_parser(
        "verify", help="Verify a retained backup against the same stopped instance."
    )
    add_home_argument(verify)
    verify.add_argument("--snapshot", type=Path, required=True, help="Retained backup directory.")
    _tools(verify)
    verify.set_defaults(func=run_backup_verify)

    restore = actions.add_parser("restore", help="Review and explicitly recover this instance.")
    restores = restore.add_subparsers(dest="restore_action", required=True)
    descriptions = {
        "prepare": "Preserve newer work and close startup admission for review; do not replace data.",
        "inspect": "Inspect saved recovery attempts or one attempt's paginated review.",
        "apply": "Acknowledge an exact review and replace data once.",
        "reconcile": "Observe an earlier replacement without repeating it.",
    }
    for action, description in descriptions.items():
        command = restores.add_parser(action, help=description, description=description)
        add_home_argument(command)
        if action in {"prepare", "apply", "reconcile"}:
            _tools(command)
        if action == "prepare":
            command.add_argument("--snapshot", type=Path, required=True)
            command.add_argument(
                "--safety-directory",
                type=Path,
                required=True,
                help="New backup for the current state.",
            )
        else:
            command.add_argument("--intent", required=action != "inspect")
        if action == "inspect":
            command.add_argument("--offset", type=int, default=0)
            command.add_argument("--limit", type=int, default=100)
        if action == "apply":
            command.add_argument("--review-digest", required=True)
        command.set_defaults(func=run_backup_restore)


def _tools(command):
    command.add_argument(
        "--native-tool-directory",
        type=Path,
        help="Directory containing the required native utilities. " + _POSTGRESQL_TOOLS,
    )


def _absolute(path):
    return None if path is None else path.absolute()


def _write(value):
    print(json.dumps(value, sort_keys=True))


def _backup_result(manifest, *, status):
    return {
        "backup_id": manifest.backup_id,
        "store_id": manifest.revision.identity.store_id,
        "history_id": manifest.fingerprint.history.history_id,
        "archive_digest": manifest.archive_digest,
        "manifest_digest": manifest.receipt().manifest_digest,
        "native_tool_version": manifest.tool_version,
        "object_count": manifest.objects.object_count,
        "object_bytes": manifest.objects.total_bytes,
        "status": status,
        "separate_custody": [
            "external plugin databases",
            "secrets",
            "recovery admission directory",
        ],
    }


def run_backup_create(args: argparse.Namespace) -> int:
    try:
        outcome = personal_backup.create_backup(
            home=resolve_home(args.home),
            directory=args.destination.absolute(),
            admission_directory=_absolute(args.admission_directory),
            native_tool_directory=_absolute(args.native_tool_directory),
        )
        result = _backup_result(outcome.manifest, status="retained")
        result["service_state"] = outcome.service_state
        _write(result)
        if outcome.service_state == "needs_attention":
            print(
                "Backup completed, but the service could not restart. Open Branespace to review it.",
                file=sys.stderr,
            )
            return 1
        return 0
    except personal_backup.BackupPostponed:
        print(
            "Backup postponed because the installed instance is busy or unavailable. "
            "No backup was created. Try again when its work has finished.",
            file=sys.stderr,
        )
        return 1
    except BackupCapacityExceeded:
        print(_CAPACITY_MESSAGE, file=sys.stderr)
        return 1
    except Exception:
        # Provider/native exception text may contain credentials or private data.
        print(
            "Backup was not confirmed. Check its storage maintenance credentials and native tools. "
            "Stop this instance if it is running outside the installed service. An unregistered "
            "instance's first backup needs --admission-directory outside the home and backup. "
            "An incomplete directory is not a recovery point. An installed service may need "
            "attention. " + _POSTGRESQL_TOOLS,
            file=sys.stderr,
        )
        return 1


def run_backup_verify(args: argparse.Namespace) -> int:
    try:
        manifest = personal_restore.verify_personal_backup(
            home=resolve_home(args.home),
            backup_directory=args.snapshot.absolute(),
            native_tool_directory=_absolute(args.native_tool_directory),
        )
        _write(_backup_result(manifest, status="verified"))
        return 0
    except Exception:
        print(
            "Backup verification failed. Use the same stopped instance, selected storage and "
            "retained recovery directory, with its maintenance credentials and native tools. "
            + _POSTGRESQL_TOOLS,
            file=sys.stderr,
        )
        return 1


def run_backup_restore(args: argparse.Namespace) -> int:
    try:
        common = {"home": resolve_home(args.home)}
        action = args.restore_action
        if action == "prepare":
            result = personal_restore.prepare_personal_restore(
                **common,
                backup_directory=args.snapshot.absolute(),
                safety_directory=args.safety_directory.absolute(),
                native_tool_directory=_absolute(args.native_tool_directory),
            )
        elif action == "inspect":
            _write(
                personal_restore.inspect_personal_restore(
                    **common, restore_id=args.intent, offset=args.offset, limit=args.limit
                )
            )
            return 0
        elif action == "apply":
            result = personal_restore.apply_personal_restore(
                **common,
                restore_id=args.intent,
                review_digest=args.review_digest,
                native_tool_directory=_absolute(args.native_tool_directory),
            )
        elif action == "reconcile":
            result = personal_restore.reconcile_personal_restore(
                **common,
                restore_id=args.intent,
                native_tool_directory=_absolute(args.native_tool_directory),
            )
        else:
            raise ValueError("Unknown restore action.")
        _write(
            {
                "restore_id": result.intent.restore_id,
                "phase": result.phase,
                "departed_history_id": result.intent.departed.history_id,
                "new_history_id": result.intent.history_id,
                "review_digest": result.intent.review_ack_digest,
                "review_meaning": "Acknowledges retained evidence; earlier effects are not undone or retried.",
            }
        )
        return 0
    except Exception as error:
        if isinstance(error, BackupCapacityExceeded):
            print(_CAPACITY_MESSAGE, file=sys.stderr)
            # Safety capture precedes creation of any restore attempt.
            if args.restore_action == "prepare":
                return 1
        print(
            "Recovery was not confirmed. Use backup restore inspect to find the saved attempt. "
            "Review a prepared attempt before apply; use reconcile for an entered replacement. "
            "An uncertain replacement is never repeated automatically. " + _POSTGRESQL_TOOLS,
            file=sys.stderr,
        )
        return 1


__all__ = [
    "register_backup_parsers",
    "run_backup_create",
    "run_backup_restore",
    "run_backup_verify",
]
