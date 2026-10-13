from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path

from branespace.app.services.backups.commands import (
    create_node_snapshot,
    restore_node_snapshot,
)
from branespace.app.services.backups.dtos import NodeSnapshotError
from branespace.app.services.backups.queries import verify_node_snapshot
from branespace.bootstrap.home.paths import resolve_home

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
    backup_parser = subcommands.add_parser(
        "backup",
        help="Create, verify, or restore a stopped personal SQLite home.",
    )
    backup_subcommands = backup_parser.add_subparsers(dest="backup_command", required=True)

    create_parser = backup_subcommands.add_parser(
        "create",
        help="Create a private snapshot after every node process is stopped.",
    )
    add_home_argument(create_parser)
    create_parser.add_argument(
        "--destination",
        type=Path,
        required=True,
        help="Absent output directory to publish atomically.",
    )
    create_parser.add_argument(
        "--confirm-stopped",
        action="store_true",
        required=True,
        help=(
            "Confirm that every Branespace node process using this home is stopped. "
            "Unsupported external database clients cannot always be detected mechanically."
        ),
    )
    create_parser.add_argument(
        "--compatibility-lock",
        type=Path,
        default=None,
        help="Optional exact release compatibility lock to bind by SHA-256.",
    )
    create_parser.set_defaults(func=run_backup_create)

    verify_parser = backup_subcommands.add_parser(
        "verify",
        help="Verify a snapshot manifest, inventory, databases, and objects.",
    )
    verify_parser.add_argument(
        "--snapshot",
        type=Path,
        required=True,
        help="Snapshot directory to verify without modifying it.",
    )
    verify_parser.set_defaults(func=run_backup_verify)

    restore_parser = backup_subcommands.add_parser(
        "restore",
        help="Restore a verified snapshot into an absent home.",
    )
    restore_parser.add_argument(
        "--snapshot",
        type=Path,
        required=True,
        help="Snapshot directory to verify and restore.",
    )
    add_home_argument(restore_parser)
    restore_parser.set_defaults(func=run_backup_restore)


def run_backup_create(args: argparse.Namespace) -> int:
    try:
        result = create_node_snapshot(
            app_home=resolve_home(args.home),
            destination=args.destination,
            node_is_stopped=args.confirm_stopped,
            compatibility_lock_path=args.compatibility_lock,
        )
    except NodeSnapshotError as exc:
        print(f"Stopped-node snapshot creation failed: {exc}", file=sys.stderr)
        return 1
    print(f"Stopped-node snapshot created at {result.snapshot_path}")
    print(f"Files: {result.file_count}")
    print(f"SQLite databases: {result.database_count}")
    print(f"Payload bytes: {result.total_bytes}")
    print("Excluded content: logs, runs, secrets")
    print("Reprovision separately: plugin sources and Keychain/environment secret values")
    return 0


def run_backup_verify(args: argparse.Namespace) -> int:
    try:
        inspection = verify_node_snapshot(args.snapshot)
    except NodeSnapshotError as exc:
        print(f"Stopped-node snapshot verification failed: {exc}", file=sys.stderr)
        return 1
    print(f"Stopped-node snapshot verified at {inspection.snapshot_path}")
    print("Format: branespace.offline_node_snapshot.v1")
    print(f"Core version: {inspection.core_version}")
    print(f"Files: {len(inspection.files)}")
    print(f"SQLite databases: {len(inspection.databases)}")
    print(f"Payload bytes: {inspection.total_bytes}")
    return 0


def run_backup_restore(args: argparse.Namespace) -> int:
    try:
        result = restore_node_snapshot(
            snapshot_path=args.snapshot,
            app_home=resolve_home(args.home),
        )
    except NodeSnapshotError as exc:
        print(f"Stopped-node snapshot restore failed: {exc}", file=sys.stderr)
        return 1
    print(f"Stopped-node snapshot restored at {result.home_path}")
    print(f"Files: {result.file_count}")
    print(f"SQLite databases: {result.database_count}")
    print(f"Payload bytes: {result.total_bytes}")
    print("Reprovision plugin sources and Keychain/environment secret values before startup")
    return 0


__all__ = [
    "register_backup_parsers",
    "run_backup_create",
    "run_backup_restore",
    "run_backup_verify",
]
