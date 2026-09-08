"""Trusted CLI registration; normal HTTP and Shell routes remain inspection-only."""

from __future__ import annotations

import asyncio
import json
import sys

from branespace.app.cli.commands.administration import plugin_source_roots_from_args
from branespace.app.server.application.main import DEFAULT_SERVER_PORT
from branespace.app.services.authorizations.client_registrations import (
    ClientRegistrationDeclined,
    ClientRegistrationOutcomeUnknown,
    OAuthClientRegistrationCommands,
    inspect_oauth_client_registration,
)
from branespace.app.services.plugin_runtime import load_and_mount_plugin_runtime
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_AUTHORIZATION_PROFILE_ID,
)


def register_oauth_client_parsers(
    subcommands, *, add_home_argument, add_plugin_source_roots_argument
):
    clients = subcommands.add_parser(
        "oauth-client-registrations",
        help="Inspect client registrations and register through the controlling terminal.",
    )
    actions = clients.add_subparsers(dest="oauth_client_action", required=True)
    show = actions.add_parser("show", help="Inspect one immutable client registration.")
    add_home_argument(show)
    show.add_argument("registration_id")
    show.set_defaults(func=run_show)
    register = actions.add_parser(
        "register",
        help="Review and register exact public client metadata on the controlling terminal.",
    )
    add_home_argument(register)
    add_plugin_source_roots_argument(register)
    register.add_argument("--source", required=True)
    register.add_argument("--expected-source-revision", type=int, required=True)
    register.add_argument(
        "--authorization-profile",
        default=OAUTH_AUTHORIZATION_PROFILE_ID,
        choices=(OAUTH_AUTHORIZATION_PROFILE_ID,),
    )
    register.add_argument("--issuer-constraint", required=True)
    register.add_argument("--resource-constraint", required=True)
    register.add_argument("--client-id", required=True)
    register.add_argument("--client-class", required=True, choices=("public", "confidential"))
    register.add_argument(
        "--client-auth",
        required=True,
        choices=("none", "client_secret_basic", "client_secret_post"),
    )
    register.add_argument("--default-scope", action="append", default=[])
    register.add_argument("--allowed-scope", action="append", default=[])
    register.add_argument("--client-secret-requirement")
    register.add_argument(
        "--core-port",
        type=int,
        default=DEFAULT_SERVER_PORT,
        help="Configured local Core listener port for its fixed OAuth callback.",
    )
    register.set_defaults(func=run_register)


def _render(registration):
    print(
        json.dumps(
            {
                "registration": to_json_compatible(registration.payload),
                "record_digest": registration.digest,
            },
            sort_keys=True,
            ensure_ascii=True,
            allow_nan=False,
        )
    )


def run_show(args):
    try:
        registration = inspect_oauth_client_registration(
            home=args.home, registration_id=args.registration_id
        )
        if registration is None:
            print("Client registration not found.", file=sys.stderr)
            return 1
        _render(registration)
        return 0
    except Exception, KeyboardInterrupt:
        print("Client registration inspection unavailable.", file=sys.stderr)
        return 1


def run_register(args):
    mounted, exit_code = None, 1
    try:
        home, roots = resolve_home(args.home), plugin_source_roots_from_args(args)
        mounted = load_and_mount_plugin_runtime(home=home, plugin_source_roots=roots)
        asyncio.run(mounted.start())
        commands = OAuthClientRegistrationCommands(
            home=home, plugin_source_roots=roots, mounted_runtime=mounted, core_port=args.core_port
        )
        registration = commands.register_from_controlling_terminal(
            source_id=args.source,
            expected_source_revision=args.expected_source_revision,
            fields={
                "issuer": args.issuer_constraint,
                "protected_resource": args.resource_constraint,
                "client_id": args.client_id,
                "client_class": args.client_class,
                "token_endpoint_auth_method": args.client_auth,
                "default_scopes": sorted(args.default_scope),
                "allowed_scopes": sorted(args.allowed_scope),
                "client_secret_requirement": args.client_secret_requirement,
            },
        )
        _render(registration)
        exit_code = 0
    except ClientRegistrationDeclined:
        print("Client registration cancelled.", file=sys.stderr)
    except ClientRegistrationOutcomeUnknown as exc:
        print(
            json.dumps(
                {"outcome": "unknown", "registration_id": exc.registration_id}, ensure_ascii=True
            ),
            file=sys.stderr,
        )
    except Exception, KeyboardInterrupt:
        print("Client registration unavailable; no authorization was granted.", file=sys.stderr)
    finally:
        if mounted is not None:
            try:
                asyncio.run(mounted.stop())
            except Exception, KeyboardInterrupt:
                print("Client registration runtime shutdown failed.", file=sys.stderr)
                exit_code = 1
    return exit_code
