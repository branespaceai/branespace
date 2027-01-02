"""Explicit init/maintenance CLI; credentials stay in the pre-Core vault."""

import json
import sys
from pathlib import Path


def register_managed_storage_parsers(actions, *, add_home_argument):
    initialize = actions.add_parser(
        "init", help="Initialize one explicitly selected managed Core namespace."
    )
    add_home_argument(initialize)
    initialize.add_argument(
        "--destination",
        type=Path,
        required=True,
        help="Private non-secret destination JSON validated by the selected adapter.",
    )
    initialize.add_argument(
        "--storage-provider", help="Select an admitted managed storage package."
    )
    initialize.set_defaults(func=run_managed_storage_command)
    maintain = actions.add_parser(
        "maintain", help="Settle the exact provider upgrade after an explicit namespace drain."
    )
    add_home_argument(maintain)
    maintain.set_defaults(func=run_managed_storage_command)


def run_managed_storage_command(args):
    from branespace.app.cli.main.storage import setup_failure_message
    from branespace.app.runtime.storage.destination_input import load_destination_bytes
    from branespace.app.runtime.storage.managed import initialize_managed_core
    from branespace.app.runtime.storage.managed_maintenance import maintain_managed_core
    from branespace.app.runtime.storage.selection import close_selected_storage
    from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
    from branespace.bootstrap.home.paths import resolve_home
    from branespace.kernel.ports.infrastructure.core_storage import StorageSetupProbeFailure

    try:
        vault, home = default_secret_vault_registry(), resolve_home(args.home)
        if args.managed_service_action == "init":
            selected = initialize_managed_core(
                home,
                destination=load_destination_bytes(args.destination.absolute()),
                vault=vault,
                provider_id=args.storage_provider,
            )
        else:
            selected = maintain_managed_core(home, vault=vault)
        try:
            print(
                json.dumps(
                    {
                        "store_id": selected.identity.store_id,
                        "history_id": selected.identity.history_id,
                        "profile": selected.binding.profile,
                        "provider_id": selected.binding.provider_id,
                        "revision": selected.binding.selection_revision,
                    },
                    sort_keys=True,
                )
            )
        except BaseException as error:
            close_selected_storage(selected, error=error)
            raise
        try:
            selected.close()
        except Exception:
            print(
                "Selected storage cleanup could not be confirmed. "
                "The storage outcome is as reported above; inspect it before retrying.",
                file=sys.stderr,
            )
            return 1
        return 0
    except StorageSetupProbeFailure as error:
        print(setup_failure_message(error), file=sys.stderr)
        return 1
    except Exception:
        print(
            "Managed storage setup is unsettled; inspect the exact binding and target artifact before resuming.",
            file=sys.stderr,
        )
        return 1
