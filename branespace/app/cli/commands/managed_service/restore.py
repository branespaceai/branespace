"""Explicit captain backup and same-deployment history transition commands."""

import json
import sys
from pathlib import Path


def register_restore_parsers(actions, *, add_home_argument):
    backup = actions.add_parser("backup", help="Capture a qualified private Core backup.")
    backups = backup.add_subparsers(dest="managed_backup_action", required=True)
    create = backups.add_parser("create")
    _common(create, add_home_argument)
    _tools(create)
    create.add_argument("--directory", required=True, type=Path)
    create.add_argument("--admission-directory", type=Path)
    create.set_defaults(func=run_backup)

    restore = actions.add_parser(
        "restore", help="Review and explicitly replace Core with a retained backup and new history."
    )
    restores = restore.add_subparsers(dest="managed_restore_action", required=True)
    for action in ("prepare", "inspect", "apply", "reconcile"):
        command = restores.add_parser(action)
        _common(command, add_home_argument)
        if action in {"prepare", "apply"}:
            _tools(command)
        if action == "prepare":
            command.add_argument("--backup-directory", required=True, type=Path)
            command.add_argument("--safety-directory", required=True, type=Path)
        else:
            command.add_argument("--intent", required=action != "inspect")
        if action == "inspect":
            command.add_argument("--offset", type=int, default=0)
            command.add_argument("--limit", type=int, default=100)
        if action == "apply":
            command.add_argument("--review-digest", required=True)
        command.set_defaults(func=run_restore)


def _common(command, add_home_argument):
    add_home_argument(command)
    command.add_argument("--configuration", required=True, type=Path)


def _tools(command):
    command.add_argument(
        "--native-tool-directory",
        type=Path,
        help="Native utility directory, when required by the selected storage adapter.",
    )


def _native_tool_directory(args):
    directory = args.native_tool_directory
    return None if directory is None else directory.absolute()


def _write(value):
    print(json.dumps(value, sort_keys=True))


def _failure():
    # This covers failures before and after an irreversible replacement entry.
    # The durable intent, never exception text, decides whether readback can settle it.
    print(
        "Backup/restore was not confirmed. Use managed-service restore inspect to discover "
        "saved intents. An unadmitted preparation requires a fresh explicit prepare; "
        "an entered replacement must be reconciled without replay.",
        file=sys.stderr,
    )
    return 1


def run_backup(args):
    from branespace.app.runtime.storage.managed_restore import create_managed_backup

    try:
        manifest = create_managed_backup(
            home=args.home,
            configuration_file=args.configuration.absolute(),
            directory=args.directory.absolute(),
            admission_directory=(
                None if args.admission_directory is None else args.admission_directory.absolute()
            ),
            native_tool_directory=_native_tool_directory(args),
        )
        _write(
            {
                "backup_id": manifest.backup_id,
                "history_id": manifest.fingerprint.history.history_id,
                "archive_digest": manifest.archive_digest,
                "manifest_digest": manifest.receipt().manifest_digest,
                "native_tool_version": manifest.tool_version,
                "object_count": manifest.objects.object_count,
                "object_bytes": manifest.objects.total_bytes,
                "status": "retained",
            }
        )
        return 0
    except Exception:
        return _failure()


def run_restore(args):
    from branespace.app.runtime.storage import managed_restore as owner

    try:
        common = {"home": args.home, "configuration_file": args.configuration.absolute()}
        action = args.managed_restore_action
        if action == "prepare":
            result = owner.prepare_managed_restore(
                **common,
                backup_directory=args.backup_directory.absolute(),
                safety_directory=args.safety_directory.absolute(),
                native_tool_directory=_native_tool_directory(args),
            )
        elif action == "inspect":
            _write(
                owner.inspect_managed_restore(
                    **common, restore_id=args.intent, offset=args.offset, limit=args.limit
                )
            )
            return 0
        elif action == "apply":
            result = owner.apply_managed_restore(
                **common,
                restore_id=args.intent,
                review_digest=args.review_digest,
                native_tool_directory=_native_tool_directory(args),
            )
        elif action == "reconcile":
            result = owner.reconcile_managed_restore(**common, restore_id=args.intent)
        else:
            raise ValueError("Unknown restore action.")
        _write(
            {
                "restore_id": result.intent.restore_id,
                "phase": result.phase,
                "departed_history_id": result.intent.departed.history_id,
                "new_history_id": result.intent.history_id,
                "cutover_iat": result.intent.cutover_iat,
                "review_digest": result.intent.review_ack_digest,
                "review_meaning": "Acknowledges retained evidence only; no effects are resolved or retried.",
            }
        )
        return 0
    except Exception:
        return _failure()
