from __future__ import annotations

import argparse
import sys

from branespace.app.cli.commands.common.administration import (
    parse_positive_cli_int,
    plugin_source_roots_from_args,
)
from branespace.app.cli.presenters.rendering_agents import (
    print_model_provider_account_catalog_result,
    print_model_provider_options_result,
)
from branespace.app.services.models.provider_account_catalog import (
    MODEL_PROVIDER_ACCOUNT_CATALOG_MAX_MODELS,
    list_model_provider_account_catalog_from_local_operator,
)
from branespace.app.services.models.provider_options import (
    MODEL_PROVIDER_OPTIONS_MAX_OPTIONS,
    list_model_provider_options_from_local_operator,
)


def run_model_provider_options_list(
    args: argparse.Namespace, *, storage_provider=None, native_stats_repository=None
) -> int:
    try:
        max_options = parse_positive_cli_int(
            "max-options",
            args.max_options,
            max_value=MODEL_PROVIDER_OPTIONS_MAX_OPTIONS,
        )
        result = list_model_provider_options_from_local_operator(
            home=args.home,
            storage_provider=storage_provider,
            native_stats_repository=native_stats_repository,
            plugin_source_roots=plugin_source_roots_from_args(args),
            provider_id=args.provider_id,
            max_options=max_options,
        )
    except OSError, RuntimeError, TypeError, ValueError:
        print("Model provider options listing failed.", file=sys.stderr)
        return 1

    print_model_provider_options_result(result)
    return 0 if result.state == "ready" else 1


def run_model_provider_account_catalog_list(
    args: argparse.Namespace, *, storage_provider=None, native_stats_repository=None
) -> int:
    try:
        max_models = parse_positive_cli_int(
            "max-models",
            args.max_models,
            max_value=MODEL_PROVIDER_ACCOUNT_CATALOG_MAX_MODELS,
        )
        result = list_model_provider_account_catalog_from_local_operator(
            home=args.home,
            storage_provider=storage_provider,
            native_stats_repository=native_stats_repository,
            plugin_source_roots=plugin_source_roots_from_args(args),
            provider_id=args.provider_id,
            max_models=max_models,
        )
    except OSError, RuntimeError, TypeError, ValueError:
        print("Model provider account catalog listing failed.", file=sys.stderr)
        return 1

    print_model_provider_account_catalog_result(result)
    return 0 if result.state == "ready" else 1
