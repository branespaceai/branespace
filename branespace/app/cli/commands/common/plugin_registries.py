from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable
from typing import Any

from branespace.app.cli.commands.common.administration import parse_positive_cli_int
from branespace.app.cli.presenters.rendering_values import format_cli_value, yes_no
from branespace.app.services.extensions.registry.contracts import (
    REGISTRY_CATALOG_DEFAULT_PAGE_SIZE,
    REGISTRY_CATALOG_MAX_PAGE_SIZE,
)
from branespace.app.services.extensions.registry_sources import (
    PluginRegistrySourceCommandError,
    PluginRegistrySourceCommandOutcomeUnknown,
    PluginRegistrySourceQueryError,
    create_plugin_registry_source,
    delete_plugin_registry_source,
    get_plugin_registry_source,
    list_plugin_registry_catalog,
    list_plugin_registry_sources,
    plugin_registry_source_recommendation_from_environment,
    probe_plugin_registry_source,
    replace_plugin_registry_source,
)
from branespace.app.services.extensions.registry_sources.dtos import (
    PluginRegistryCatalogItemResult,
    PluginRegistryCatalogPageResult,
    PluginRegistryProbeResult,
    PluginRegistryPublicKeyResult,
    PluginRegistrySourceListResult,
    PluginRegistrySourceMutationResult,
    PluginRegistrySourceRecommendationResult,
    PluginRegistrySourceResult,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

ParserArgumentAdder = Callable[[argparse.ArgumentParser], None]


def register_plugin_registry_parsers(
    subcommands: Any,
    *,
    add_home_argument: ParserArgumentAdder,
) -> None:
    parser = subcommands.add_parser(
        "plugin-registries",
        help="Manage explicit remote plugin catalog sources.",
    )
    registry_commands = parser.add_subparsers(
        dest="plugin_registry_command",
        required=True,
    )

    list_parser = registry_commands.add_parser(
        "list",
        help="List durable sources without contacting any registry.",
    )
    add_home_argument(list_parser)
    list_parser.set_defaults(func=run_plugin_registries_list)

    inspect_parser = registry_commands.add_parser(
        "inspect",
        help="Inspect one durable source without contacting its registry.",
    )
    inspect_parser.add_argument("source_id")
    add_home_argument(inspect_parser)
    inspect_parser.set_defaults(func=run_plugin_registries_inspect)

    probe_parser = registry_commands.add_parser(
        "probe",
        help="Explicitly inspect one registry identity without saving it.",
    )
    probe_parser.add_argument("--base-url", required=True)
    probe_parser.add_argument("--allow-insecure-http", action="store_true")
    probe_parser.set_defaults(func=run_plugin_registries_probe)

    add_parser = registry_commands.add_parser(
        "add",
        help="Re-probe and save an explicitly confirmed browsing source.",
    )
    add_home_argument(add_parser)
    add_parser.add_argument("--kind", choices=("official", "custom"), required=True)
    add_parser.add_argument("--base-url", required=True)
    add_parser.add_argument("--display-name", required=True)
    add_parser.add_argument("--priority", required=True)
    add_parser.add_argument("--expected-registry-id", required=True)
    add_parser.add_argument("--expected-identity-digest", required=True)
    add_parser.add_argument("--allow-insecure-http", action="store_true")
    add_parser.add_argument("--disabled", action="store_true")
    add_parser.set_defaults(func=run_plugin_registries_add)

    replace_parser = registry_commands.add_parser(
        "replace",
        help="Replace local source presentation and enablement by revision.",
    )
    replace_parser.add_argument("source_id")
    add_home_argument(replace_parser)
    replace_parser.add_argument("--expected-revision", required=True)
    replace_parser.add_argument("--display-name", required=True)
    replace_parser.add_argument("--priority", required=True)
    enabled_group = replace_parser.add_mutually_exclusive_group(required=True)
    enabled_group.add_argument("--enabled", dest="enabled", action="store_true")
    enabled_group.add_argument("--disabled", dest="enabled", action="store_false")
    replace_parser.set_defaults(func=run_plugin_registries_replace)

    delete_parser = registry_commands.add_parser(
        "delete",
        help="Tombstone one local registry source by revision.",
    )
    delete_parser.add_argument("source_id")
    add_home_argument(delete_parser)
    delete_parser.add_argument("--expected-revision", required=True)
    delete_parser.set_defaults(func=run_plugin_registries_delete)

    catalog_parser = registry_commands.add_parser(
        "catalog",
        help="Explicitly browse one enabled source; no plugin is acquired.",
    )
    catalog_parser.add_argument("source_id")
    add_home_argument(catalog_parser)
    catalog_parser.add_argument("--query", default=None)
    catalog_parser.add_argument("--page", default="1")
    catalog_parser.add_argument(
        "--page-size",
        default=str(REGISTRY_CATALOG_DEFAULT_PAGE_SIZE),
        help=f"Maximum catalog records (1-{REGISTRY_CATALOG_MAX_PAGE_SIZE}).",
    )
    catalog_parser.set_defaults(func=run_plugin_registries_catalog)

    for name, help_text in (
        ("acquisition-probe", "Inspect the signed package root for explicit confirmation."),
        ("trust", "Confirm one exact package root for this source."),
        ("install", "Verify, acquire and install an exact registry release."),
        ("reconcile-install", "Finish a receipt-backed local installation without network access."),
    ):
        command = registry_commands.add_parser(name, help=help_text)
        command.add_argument("source_id")
        command.add_argument("--expected-revision", required=True)
        add_home_argument(command)
        if name == "trust":
            command.add_argument("--expected-root-sha256", required=True)
        if name in {"install", "reconcile-install"}:
            command.add_argument("plugin_id")
            command.add_argument("--version", required=True)
        command.set_defaults(func=run_registry_acquisition)


def run_plugin_registries_list(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = list_plugin_registry_sources(
            home=args.home,
            storage_provider=storage_provider,
            recommendation=plugin_registry_source_recommendation_from_environment(os.environ),
        )
    except (PluginRegistrySourceQueryError, ValueError) as exc:
        return _print_failure("Plugin registry source listing failed", exc)
    print_plugin_registry_source_list_result(result)
    return 0


def run_plugin_registries_inspect(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = get_plugin_registry_source(
            home=args.home,
            storage_provider=storage_provider,
            source_id=args.source_id,
        )
    except (PluginRegistrySourceQueryError, ValueError) as exc:
        return _print_failure("Plugin registry source inspection failed", exc)
    print_plugin_registry_source_result(result)
    return 0


def run_plugin_registries_probe(args: argparse.Namespace) -> int:
    try:
        result = probe_plugin_registry_source(
            base_url=args.base_url,
            allow_insecure_http=args.allow_insecure_http,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
    except (PluginRegistrySourceQueryError, ValueError) as exc:
        return _print_failure("Plugin registry probe failed", exc)
    print_plugin_registry_probe_result(result)
    return 0


def run_plugin_registries_add(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = create_plugin_registry_source(
            home=args.home,
            storage_provider=storage_provider,
            kind=args.kind,
            base_url=args.base_url,
            display_name=args.display_name,
            priority=_parse_cli_int("priority", args.priority),
            expected_registry_id=args.expected_registry_id,
            expected_identity_digest=args.expected_identity_digest,
            allow_insecure_http=args.allow_insecure_http,
            enabled=not args.disabled,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
    except PluginRegistrySourceCommandOutcomeUnknown as exc:
        return _reconcile_outcome_unknown(
            label="Plugin registry source addition failed",
            error=exc,
            home=args.home,
        )
    except (PluginRegistrySourceCommandError, ValueError) as exc:
        return _print_failure("Plugin registry source addition failed", exc)
    print_plugin_registry_source_mutation_result(result)
    return 0


def run_plugin_registries_replace(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = replace_plugin_registry_source(
            home=args.home,
            storage_provider=storage_provider,
            source_id=args.source_id,
            expected_revision=args.expected_revision,
            display_name=args.display_name,
            priority=_parse_cli_int("priority", args.priority),
            enabled=args.enabled,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
    except PluginRegistrySourceCommandOutcomeUnknown as exc:
        return _reconcile_outcome_unknown(
            label="Plugin registry source replacement failed",
            error=exc,
            home=args.home,
            source_id=args.source_id,
        )
    except (PluginRegistrySourceCommandError, ValueError) as exc:
        return _print_failure("Plugin registry source replacement failed", exc)
    print_plugin_registry_source_mutation_result(result)
    return 0


def run_plugin_registries_delete(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = delete_plugin_registry_source(
            home=args.home,
            storage_provider=storage_provider,
            source_id=args.source_id,
            expected_revision=args.expected_revision,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
    except PluginRegistrySourceCommandOutcomeUnknown as exc:
        return _reconcile_outcome_unknown(
            label="Plugin registry source deletion failed",
            error=exc,
            home=args.home,
            source_id=args.source_id,
        )
    except (PluginRegistrySourceCommandError, ValueError) as exc:
        return _print_failure("Plugin registry source deletion failed", exc)
    print_plugin_registry_source_mutation_result(result)
    return 0


def run_plugin_registries_catalog(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = list_plugin_registry_catalog(
            home=args.home,
            storage_provider=storage_provider,
            source_id=args.source_id,
            q=args.query,
            page=parse_positive_cli_int("page", args.page),
            page_size=parse_positive_cli_int(
                "page-size",
                args.page_size,
                max_value=REGISTRY_CATALOG_MAX_PAGE_SIZE,
            ),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
    except (PluginRegistrySourceQueryError, ValueError) as exc:
        return _print_failure("Plugin registry catalog browsing failed", exc)
    print_plugin_registry_catalog_page_result(result)
    return 0


def _reconcile_outcome_unknown(
    *,
    label: str,
    error: PluginRegistrySourceCommandOutcomeUnknown,
    home: Any,
    source_id: str | None = None,
) -> int:
    code = _print_failure(label, error)
    if error.storage_provider is None:
        print(
            "The original storage selection is no longer available. "
            "Inspect the original operation before retrying.",
            file=sys.stderr,
        )
        return code
    try:
        if source_id is None:
            result = list_plugin_registry_sources(
                home=home,
                storage_provider=error.storage_provider,
                recommendation=plugin_registry_source_recommendation_from_environment(os.environ),
            )
            print("Authoritative Core state after the ambiguous command:")
            print_plugin_registry_source_list_result(result)
        else:
            result = get_plugin_registry_source(
                home=home, source_id=source_id, storage_provider=error.storage_provider
            )
            print("Authoritative Core state after the ambiguous command:")
            print_plugin_registry_source_result(result)
    except (PluginRegistrySourceQueryError, ValueError) as refetch_error:
        _print_failure("Plugin registry source reconciliation failed", refetch_error)
    return code


def print_plugin_registry_probe_result(result: PluginRegistryProbeResult) -> None:
    print("Plugin registry probe:")
    values = (
        ("registry_name", result.registry_name),
        ("base_url", result.base_url),
        ("registry_id", result.registry_id),
        ("protocol_version", result.protocol_version),
        ("identity_digest", result.identity_digest),
        ("api_base_url", result.api_base_url),
        ("catalog_snapshot_url", result.catalog_snapshot_url),
        ("anonymous_access", result.anonymous_access),
        ("capabilities", list(result.capabilities)),
        ("terms_url", result.terms_url),
        ("privacy_url", result.privacy_url),
        ("generated_at", result.generated_at),
        ("acquisition_ready", result.acquisition_ready),
    )
    for label, value in values:
        print(f"{label}: {format_cli_value(value)}")
    _print_public_key_fingerprints(
        result.public_keys,
        label="presented_key_fingerprints",
    )
    _print_browsing_only_notice(
        acquisition_available=result.acquisition_available,
        reason=result.acquisition_unavailable_reason,
    )


def print_plugin_registry_source_list_result(
    result: PluginRegistrySourceListResult,
) -> None:
    print_plugin_registry_recommendation(result.recommended)
    _print_browsing_only_notice(
        acquisition_available=result.acquisition_available,
        reason=result.acquisition_unavailable_reason,
    )
    if not result.sources:
        print("sources: none")
        print("No registry was contacted.")
        return
    for index, source in enumerate(result.sources):
        print(f"source_{index}:")
        print_plugin_registry_source_result(source, prefix="  ", include_notice=False)


def print_plugin_registry_recommendation(
    result: PluginRegistrySourceRecommendationResult,
) -> None:
    print("recommended_source:")
    print(f"  kind: {format_cli_value(result.kind)}")
    print(f"  display_name: {format_cli_value(result.display_name)}")
    print(f"  base_url: {format_cli_value(result.base_url)}")
    print(f"  allow_insecure_http: {yes_no(result.allow_insecure_http)}")
    print(f"  protocol_version: {format_cli_value(result.protocol_version)}")
    print(f"  requires_explicit_confirmation: {yes_no(result.requires_explicit_confirmation)}")
    print("  contacted: no")


def print_plugin_registry_source_mutation_result(
    result: PluginRegistrySourceMutationResult,
) -> None:
    print(f"changed: {yes_no(result.changed)}")
    print_plugin_registry_source_result(result.source)


def print_plugin_registry_source_result(
    result: PluginRegistrySourceResult,
    *,
    prefix: str = "",
    include_notice: bool = True,
) -> None:
    values = (
        ("source_id", result.source_id),
        ("kind", result.kind),
        ("display_name", result.display_name),
        ("base_url", result.base_url),
        ("registry_id", result.registry_id),
        ("protocol_version", result.protocol_version),
        ("identity_digest", result.identity_digest),
        ("api_base_url", result.api_base_url),
        ("catalog_snapshot_url", result.catalog_snapshot_url),
        ("anonymous_access", result.anonymous_access),
        ("allow_insecure_http", result.allow_insecure_http),
        ("enabled", result.enabled),
        ("priority", result.priority),
        ("revision", result.revision),
        ("status", result.status),
        ("created_at", result.created_at),
        ("updated_at", result.updated_at),
        ("deleted_at", result.deleted_at),
        ("acquisition_ready", result.acquisition_ready),
    )
    for label, value in values:
        print(f"{prefix}{label}: {format_cli_value(value)}")
    _print_public_key_fingerprints(result.public_keys, prefix=prefix)
    if include_notice:
        _print_browsing_only_notice(
            acquisition_available=result.acquisition_available,
            reason=result.acquisition_unavailable_reason,
            prefix=prefix,
        )


def print_plugin_registry_catalog_page_result(
    result: PluginRegistryCatalogPageResult,
) -> None:
    values = (
        ("source_id", result.source_id),
        ("source_revision", result.source_revision),
        ("registry_id", result.registry_id),
        ("identity_digest", result.identity_digest),
        ("page", result.page),
        ("page_size", result.page_size),
        ("total", result.total),
        ("total_pages", result.total_pages),
    )
    for label, value in values:
        print(f"{label}: {format_cli_value(value)}")
    _print_browsing_only_notice(
        acquisition_available=result.acquisition_available,
        reason=result.acquisition_unavailable_reason,
    )
    if not result.items:
        print("plugins: none")
        return
    for index, item in enumerate(result.items):
        print(f"plugin_{index}:")
        _print_plugin_registry_catalog_item(item)


def _print_plugin_registry_catalog_item(result: PluginRegistryCatalogItemResult) -> None:
    values = (
        ("plugin_id", result.plugin_id),
        ("display_name", result.display_name),
        ("summary", result.summary),
        ("current_version", result.current_version),
        ("release_channel", result.claimed_release_channel),
        ("publisher_id", result.publisher.publisher_id),
        ("publisher_name", result.publisher.display_name),
        ("claimed_publisher_verification", result.publisher.claimed_verification),
        ("claimed_trust_mode", result.claimed_trust_mode),
        ("claimed_verification", result.claimed_verification),
        ("categories", list(result.categories)),
    )
    for label, value in values:
        print(f"  {label}: {format_cli_value(value)}")


def _print_public_key_fingerprints(
    public_keys: tuple[PluginRegistryPublicKeyResult, ...],
    *,
    prefix: str = "",
    label: str = "trusted_key_fingerprints",
) -> None:
    if not public_keys:
        print(f"{prefix}{label}: none")
        return
    print(f"{prefix}{label}:")
    for key in public_keys:
        print(f"{prefix}  - key_id: {format_cli_value(key.key_id)}")
        print(f"{prefix}    algorithm: {format_cli_value(key.algorithm)}")
        print(f"{prefix}    fingerprint: {format_cli_value(key.fingerprint)}")
        print(f"{prefix}    status: {format_cli_value(key.status)}")


def _print_browsing_only_notice(
    *,
    acquisition_available: bool,
    reason: str,
    prefix: str = "",
) -> None:
    print(f"{prefix}acquisition_available: {yes_no(acquisition_available)}")
    print(f"{prefix}acquisition_unavailable_reason: {format_cli_value(reason)}")
    notice = (
        "Signed package installation is available for confirmed sources. Activation remains separate."
        if acquisition_available
        else "Browsing only: plugin acquisition and installation require separate root confirmation."
    )
    print(f"{prefix}{notice}")


def _print_failure(label: str, exc: Exception) -> int:
    print(f"{label}: {exc}", file=sys.stderr)
    return 1


def _parse_cli_int(label: str, value: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be an integer.") from exc


def run_registry_acquisition(args: argparse.Namespace, *, storage_provider=None) -> int:
    import json

    from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

    try:
        from branespace.app.runtime.registry_acquisition.profile import (
            RegistryInstallSourceConflict,
        )
        from branespace.app.services.extensions.registry_acquisition.commands import (
            acquire_plugin,
            probe_acquisition,
            reconcile_install,
            trust_acquisition,
        )

        operations = {
            "acquisition-probe": probe_acquisition,
            "trust": trust_acquisition,
            "install": acquire_plugin,
            "reconcile-install": reconcile_install,
        }
        values = {
            "home": args.home,
            "storage_provider": storage_provider,
            "source_id": args.source_id,
            "expected_revision": args.expected_revision,
            "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
        }
        for field in ("plugin_id", "version", "expected_root_sha256"):
            if hasattr(args, field):
                values[field] = getattr(args, field)
        result = operations[args.plugin_registry_command](**values)
    except ModuleNotFoundError:
        return _print_failure(
            "Registry acquisition unavailable",
            ValueError("Install branespace[registry] for signed acquisition."),
        )
    except TransactionOutcomeUnknownError:
        return _print_failure(
            "Registry acquisition outcome unknown",
            ValueError("Inspect the current source revision and receipt before retrying."),
        )
    except RegistryInstallSourceConflict as exc:
        return _print_failure("Registry acquisition rejected", exc)
    except ValueError, RuntimeError, OSError:
        return _print_failure(
            "Registry acquisition rejected",
            ValueError(
                "Source authority, compatibility, signed metadata or package verification failed. "
                "Inspect the source before retrying."
            ),
        )
    print(json.dumps(result, sort_keys=True))
    return 0


STORAGE_COMMANDS = (
    run_plugin_registries_list,
    run_plugin_registries_inspect,
    run_plugin_registries_add,
    run_plugin_registries_replace,
    run_plugin_registries_delete,
    run_plugin_registries_catalog,
    run_registry_acquisition,
)
