"""Small closed interface used by installed personal desktop applications."""

from __future__ import annotations

import argparse
import json
import signal
from collections.abc import Sequence
from dataclasses import replace
from functools import partial
from pathlib import Path

from branespace.app.cli import add_home_argument
from branespace.app.runtime.custody import direct_repair, direct_update, personal_backup
from branespace.app.runtime.custody.registration_update import require_no_registration_update
from branespace.app.runtime.desktop import application, management, replacement, runner
from branespace.app.runtime.desktop.files import DesktopServiceError
from branespace.app.runtime.desktop.selection import paths_for
from branespace.app.runtime.web_shell.release_custody import verify_web_shell_release
from branespace.app.runtime.web_shell.supervisor import WebShellOriginInUseError, launch_web_shell
from branespace.bootstrap.home.installed_runtime import load_installed_runtime_metadata
from branespace.bootstrap.home.paths import resolve_home

_REASONS = frozenset(
    {
        "invalid_app_bundle",
        "app_runtime_unavailable",
        "app_plugin_catalog_unavailable",
        "instance_path_too_long",
        "registration_changed",
        "installation_changed",
        "browser_pairing_required",
        "pairing_unavailable",
        "startup_failed",
        "shell_origin_in_use",
        "origin_rebind_incomplete",
        "plugin_preparation_failed",
        "homebrew_repair_required",
        "service_needs_attention",
        "service_busy",
        "service_start_unverified",
        "service_stop_unverified",
        "service_operation_unverified",
        "package_registration_unavailable",
        "package_registration_incomplete",
        "package_registration_retiring",
        "foreground_runtime_active",
        "service_registration_required",
        "legacy_workspace_unavailable",
        "update_selection_changed",
        "update_registration_changed",
        "update_review_required",
        "update_incomplete",
        "invalid_update_registration",
        "update_postponed",
        "update_storage_recovery_required",
        "update_running_repair_required",
        "invalid_application_update",
        "application_guard_unconfirmed",
        "application_guard_unavailable",
        "application_candidate_unverified",
        "storage_selection_changed",
        "storage_review_required",
        "package_owner_repair_required",
        "replacement_changed",
        "replacement_shared_app",
        "replacement_unverified",
        "app_in_use",
        "macos_user_required",
        "desktop_user_required",
        "service_config_home_unsupported",
        "service_manager_unavailable",
        "service_lingering_unsupported",
        "backup_failed",
        "backup_postponed",
    }
)


def register_app_parser(commands, *, add_home_argument) -> None:
    parser = commands.add_parser("desktop", help="Private interface for the desktop application.")
    parser.add_argument(
        "action",
        choices=(
            "verify",
            "check-updates",
            "select-update",
            "status",
            "open",
            "enable",
            "disable",
            "stop",
            "pair",
            "pairing-status",
            "storage-review",
            "update-review",
            "origin-rebind",
            "resume",
            "replacement-plan",
            "replace-app",
            "normal-update-plan",
            "normal-update",
            "remember-update-workspace",
            "package-repair-plan",
            "package-repair",
            "backup",
        ),
    )
    parser.add_argument("--resources", type=Path, required=True)
    parser.add_argument("--expected-update", help="Exact inspected app-update selection digest.")
    parser.add_argument(
        "--confirm-origin-rebind",
        action="store_true",
        help="Confirm revoking old-origin browser bindings and pairing a new local port.",
    )
    parser.add_argument("--destination", type=Path, help="New backup directory.")
    parser.add_argument("--native-tool-directory", type=Path)
    add_home_argument(parser)
    parser.set_defaults(func=run_app_command)


def run_desktop_cli(argv: Sequence[str]) -> int:
    """Run the native-owned desktop command with its usual registered arguments."""
    parser = argparse.ArgumentParser(prog="branespace shell")
    register_app_parser(
        parser.add_subparsers(dest="shell_command", required=True),
        add_home_argument=add_home_argument,
    )
    args, unrecognized = parser.parse_known_args(argv)
    if unrecognized:
        from branespace.app.cli.main import main

        return main(("shell", *argv))
    return args.func(args)


def run_app_command(args) -> int:
    if args.action in {"check-updates", "select-update"}:
        from branespace.app.runtime.inspection import application_updates

        result = (
            application_updates.check(args.resources)
            if args.action == "check-updates"
            else application_updates.select_update(
                args.resources, expected_proposal=args.expected_update
            )
        )
        print(json.dumps(result, separators=(",", ":")))
        return 1 if result["status"] == "failed" else 0

    previous = signal.signal(signal.SIGTERM, runner._terminate)
    try:
        if args.confirm_origin_rebind and args.action != "origin-rebind":
            raise DesktopServiceError("operation_failed")
        paths = paths_for(
            resolve_home(args.home),
            macos_only=args.action in {"replacement-plan", "replace-app"},
        )
        spec = application.app_spec(args.resources, paths.home)
        if args.action == "verify":
            verify_web_shell_release(
                **{key: getattr(spec, key) for key in application.RELEASE_FILES},
                expected_compatibility_record_sha256=spec.expected_compatibility_record_sha256,
            )
            result = {"state": "verified"}
        elif args.action == "replacement-plan":
            result = replacement.inspect(paths, spec)
        elif args.action == "replace-app":
            result = replacement.apply(paths, spec, expected_update=args.expected_update)
        elif args.action == "normal-update-plan":
            result = direct_update.inspect_update(paths, spec)
        elif args.action == "remember-update-workspace":
            result = replacement.remember_update_workspace(
                paths, spec, expected=args.expected_update
            )
        elif args.action == "normal-update":
            result = direct_update.apply_update(paths, spec, expected_update=args.expected_update)
        elif args.action in {"package-repair-plan", "package-repair"}:
            result = direct_repair.repair_completed_package_update(
                paths,
                spec,
                expected_update=args.expected_update,
                apply=args.action == "package-repair",
            )
        elif args.action == "status":
            result = application.observation(paths, spec)
        elif args.action in {"open", "storage-review", "update-review", "origin-rebind"}:
            from branespace.app.cli.commands.common.web_shell import (
                _open_browser_url,
                _open_trusted_launch,
            )

            rebind = args.action == "origin-rebind"
            review = args.action in {"storage-review", "update-review"}
            before_origin_rebind = None
            if args.action == "update-review":
                spec = application.app_update_review_spec(
                    paths, spec, expected_update=args.expected_update
                )
            elif review:
                spec = application.storage_review_spec(paths, spec)
            elif rebind:
                spec, before_origin_rebind = application.origin_rebind_spec(
                    paths, spec, confirmed=args.confirm_origin_rebind
                )
            open_browser = partial(_open_browser_url, browser="default")
            try:
                if (
                    review
                    or rebind
                    or not application.open_running(paths, spec, open_url=open_browser)
                ):
                    code = launch_web_shell(
                        spec,
                        trusted_launch_sink=lambda launch: _open_trusted_launch(
                            launch, browser="default"
                        ),
                        setup_launch_sink=None if rebind else open_browser,
                        recovery_launch_sink=None if (review or rebind) else open_browser,
                        paired_origin_sink=None if (review or rebind) else open_browser,
                        before_origin_rebind=before_origin_rebind,
                        on_ready=partial(
                            management.remember,
                            paths,
                            replace(spec, storage_setup=False, rebind_origin=False),
                            reviewed=review,
                        ),
                    )
                    if code:
                        raise DesktopServiceError("startup_failed")
            except WebShellOriginInUseError as exc:
                application.record_origin_in_use(paths)
                raise DesktopServiceError("shell_origin_in_use") from exc
            result = {"state": "opened"}
        elif args.action == "enable":
            application.enable_background(paths, spec)
            result = application.observation(paths, spec)
        elif args.action == "disable":
            application.disable_background(paths, spec)
            result = application.observation(paths, spec)
        elif args.action == "resume":
            application.resume_background(paths, spec)
            result = application.observation(paths, spec)
        elif args.action == "pairing-status":
            result = {
                "state": "paired"
                if application.has_active_browser_binding(paths, spec)
                else "pairing_pending"
            }
        elif args.action == "pair":
            from branespace.app.cli.commands.common.web_shell import (
                _open_browser_url,
                _open_trusted_launch,
                run_web_shell_pair,
            )

            args.browser = "default"
            if application.running_origin(paths) is not None:
                if run_web_shell_pair(args):
                    raise DesktopServiceError("pairing_unavailable")
            else:
                require_no_registration_update(paths)
                if runner.read_state(paths)["reason"] == runner.REBIND_INCOMPLETE:
                    raise DesktopServiceError(runner.REBIND_INCOMPLETE)
                registered = application.require_same_selection(paths, spec)
                if (
                    not registered
                    and runner.read_state(paths)["reason"] == runner.UPDATE_REVIEW_PENDING
                ):
                    raise DesktopServiceError("storage_review_required")
                if registered:
                    management.start(paths)
                    if run_web_shell_pair(args):
                        raise DesktopServiceError("pairing_unavailable")
                else:
                    open_browser = partial(_open_browser_url, browser="default")
                    config = paths.home / "config"
                    metadata = (
                        load_installed_runtime_metadata(paths.home)
                        if config.exists() or config.is_symlink()
                        else None
                    )
                    needs_pair_request = metadata is not None and metadata.initial_pairing_issued

                    def _pair_on_ready() -> None:
                        management.remember(paths, replace(spec, storage_setup=False))
                        if needs_pair_request and run_web_shell_pair(args):
                            raise DesktopServiceError("pairing_unavailable")

                    try:
                        code = launch_web_shell(
                            spec,
                            trusted_launch_sink=lambda launch: _open_trusted_launch(
                                launch, browser="default"
                            ),
                            setup_launch_sink=open_browser,
                            recovery_launch_sink=open_browser,
                            paired_origin_sink=None,
                            on_ready=_pair_on_ready,
                        )
                    except WebShellOriginInUseError as exc:
                        application.record_origin_in_use(paths)
                        raise DesktopServiceError("shell_origin_in_use") from exc
                    if code:
                        raise DesktopServiceError("startup_failed")
            result = {"state": "pairing_opened"}
        elif args.action == "backup":
            if args.destination is None:
                raise DesktopServiceError("backup_failed")
            try:
                outcome = personal_backup.create_backup(
                    home=paths.home,
                    directory=args.destination.absolute(),
                    native_tool_directory=(
                        None
                        if args.native_tool_directory is None
                        else args.native_tool_directory.absolute()
                    ),
                    expected_spec=spec,
                )
            except personal_backup.BackupPostponed:
                raise DesktopServiceError("backup_postponed") from None
            except DesktopServiceError:
                raise
            except Exception:
                raise DesktopServiceError("backup_failed") from None
            result = {"state": "backup_retained", "service_state": outcome.service_state}
        else:
            if runner.read_state(paths)["reason"] == runner.REBIND_INCOMPLETE:
                application._require_origin_rebind_state(paths, spec)
            elif application.require_same_selection(paths, spec):
                management.stop(paths)
            application.stop_foreground(paths)
            result = {"state": "stopped"}
        print(json.dumps(result, separators=(",", ":")))
        return 0
    except KeyboardInterrupt:
        if args.action in {"normal-update", "package-repair", "remember-update-workspace"}:
            print('{"state":"needs_attention","reason":"update_incomplete"}')
            return 1
        if args.action == "backup":
            print('{"state":"needs_attention","reason":"backup_failed"}')
            return 1
        print('{"state":"stopped"}')
        return 0
    except Exception as error:
        # No exception payloads, URLs, database details or credentials cross the
        # native UI protocol. Logs from child processes are not a UI contract.
        reason = str(error) if isinstance(error, DesktopServiceError) else "operation_failed"
        if reason not in _REASONS:
            reason = "operation_failed"
        result = {"state": "needs_attention", "reason": reason}
        if isinstance(error, direct_update.DirectUpdateIncomplete):
            result.update(update_id=error.update_id, phase=error.phase)
        print(json.dumps(result))
        return 1
    finally:
        signal.signal(signal.SIGTERM, previous)
