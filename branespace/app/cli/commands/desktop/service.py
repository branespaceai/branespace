"""Current-user desktop startup and recovery entrypoints."""

from __future__ import annotations

import argparse
import json
import sys

from branespace.app.runtime.desktop import management, runner
from branespace.app.runtime.desktop.files import DesktopServiceError
from branespace.app.runtime.desktop.selection import paths_for
from branespace.app.runtime.web_shell.processes import WebShellLaunchError
from branespace.app.runtime.web_shell.release_custody import WebShellReleaseError
from branespace.bootstrap.home.installed_runtime import InstalledRuntimeMetadataError
from branespace.bootstrap.home.paths import resolve_home

_MESSAGES = {
    "macos_user_required": "This service requires a signed-in macOS user. Do not use sudo.",
    "desktop_user_required": (
        "This service requires an unelevated macOS, Linux or Windows user. "
        "Do not use sudo or Run as administrator."
    ),
    "service_config_home_unsupported": "This Linux service currently requires the default ~/.config location.",
    "interactive_setup_required": "Complete the installed application's database setup and browser pairing first.",
    "installation_changed": "The instance identity changed. Remove and explicitly register its service again.",
    "interpreter_changed": "Use the Python environment that owns this installed release.",
    "foreground_runtime_active": (
        "This instance is running outside its service. "
        "Stop that launcher before registering or starting the service."
    ),
    "registration_changed": (
        "The saved service differs from this release. Inspect it before removing and registering again."
    ),
    "service_busy": "Another service operation is in progress. Check status before trying again.",
    "service_manager_unavailable": (
        "The login service manager is unavailable. Sign in first; Linux requires systemd user services."
    ),
    "service_lingering_unsupported": (
        "This personal service requires Linux user lingering to be disabled. "
        "Boot-before-login operation uses the managed service profile."
    ),
    "service_needs_attention": "Branespace could not start. Check shell service status before retrying.",
    "shell_origin_in_use": (
        "This instance's saved Web Shell port on 127.0.0.1 is in use or unavailable. "
        "Free that port and retry, or confirm an origin rebind and pair your browser again."
    ),
    "origin_rebind_incomplete": (
        "The previous port change did not finish. "
        "Confirm an origin rebind and pair your browser again."
    ),
    "service_start_unverified": (
        "Startup is not confirmed. Check shell service status; the request may still be in progress."
    ),
    "service_stop_unverified": "Shutdown is not confirmed. The registration and instance data have been retained.",
    "update_review_required": (
        "App-update review is unfinished. Open the installed app, review storage, "
        "then explicitly resume background startup."
    ),
    "update_incomplete": "Complete or repair the interrupted application update before starting Branespace.",
    "invalid_update_registration": (
        "The saved application-update record could not be verified. Repair the update before starting Branespace."
    ),
    "service_operation_unverified": (
        "The OS did not confirm the operation. Check shell service status before retrying."
    ),
    "package_registration_unavailable": (
        "The package's startup registration store is unavailable. Repair the package installation."
    ),
    "package_registration_incomplete": (
        "Background startup registration is unfinished. Complete its installation or removal "
        "before updating the application. Instance data has been retained."
    ),
    "package_registration_retiring": (
        "Background startup removal was interrupted. Repeat service removal to finish. "
        "Instance data has been retained."
    ),
}


def register_service_parsers(
    commands, *, add_home_argument, add_plugin_source_roots_argument
) -> None:
    from branespace.app.cli.commands.common.web_shell import add_release_arguments

    parser = commands.add_parser(
        "service",
        help="Manage personal desktop background startup for an installed personal instance.",
    )
    actions = parser.add_subparsers(dest="service_action", required=True)
    install = actions.add_parser(
        "install", help="Register a prepared, stopped instance to start at login."
    )
    add_release_arguments(
        install,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
    )
    install.set_defaults(func=run_service_command)
    for name, help_text in {
        "start": "Start or explicitly retry the registered instance.",
        "open": "Start if needed and open the stable browser address without pairing.",
        "status": "Inspect the service and current runtime readiness.",
        "stop": "Stop this session's service; startup at next login remains enabled.",
        "remove": "Remove startup registration while retaining instance data.",
        "run": "Private quiet entrypoint used by the registered OS service.",
    }.items():
        action = actions.add_parser(name, help=help_text)
        add_home_argument(action)
        if name == "open":
            action.add_argument(
                "--browser",
                choices=("default", "safari", "chrome", "firefox", "edge"),
                default="default",
            )
        action.set_defaults(func=run_service_command)


def run_service_command(args: argparse.Namespace) -> int:
    from branespace.app.cli.commands.common.web_shell import (
        _open_browser_url,
        launch_spec_from_args,
    )

    try:
        paths = paths_for(resolve_home(args.home))
        if args.service_action == "run":
            return runner.run(paths)
        if args.service_action == "install":
            result = management.install(paths, launch_spec_from_args(args))
        elif args.service_action in {"start", "open"}:
            result = management.start(paths)
            if args.service_action == "open":
                _open_browser_url(result["origin"], browser=args.browser)
        elif args.service_action == "status":
            result = management.status(paths)
        elif args.service_action == "stop":
            management.stop(paths)
            result = {"state": "stopped", "start_at_login": management.manager(paths).enabled()}
        else:
            management.remove(paths)
            result = {"state": "removed", "data_retained": True}
        print(json.dumps(result, sort_keys=True))
        return 0
    except (
        OSError,
        ValueError,
        DesktopServiceError,
        WebShellLaunchError,
        WebShellReleaseError,
        InstalledRuntimeMetadataError,
    ) as exc:
        if args.service_action == "run":
            return 0
        message = _MESSAGES.get(
            str(exc),
            "Desktop service operation failed. Inspect the registration and installed release.",
        )
        if isinstance(exc, FileNotFoundError):
            message = "No complete service registration was found. Install the prepared instance's service first."
        print(message, file=sys.stderr)
        return 1
