from __future__ import annotations

import argparse
import asyncio
import io
import json
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from typing import Any

from branespace.app.cli.main import main as cli_main
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.app.services.memory.provider_databases.commands import (
    _open_memory_provider_database,
)
from branespace.app.services.memory.provider_databases.queries import (
    _prepare_memory_provider_database,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from tests.support.memory.providers.provider_database import selected_corpus_binding

GENERATION_PIN = "restart-generation"
PROVIDER_PLUGIN_IDS = (
    "ai.branespace.fixture.memory_restart_a",
    "ai.branespace.fixture.memory_restart_b",
)
PROVIDER_IDS = {
    "a": {
        MEMORY_OBSERVE_CAPABILITY_NAME: ("ai.branespace.fixture.memory_restart_a.observe"),
        MEMORY_RECALL_CAPABILITY_NAME: ("ai.branespace.fixture.memory_restart_a.recall"),
    },
    "b": {
        MEMORY_OBSERVE_CAPABILITY_NAME: ("ai.branespace.fixture.memory_restart_b.observe"),
        MEMORY_RECALL_CAPABILITY_NAME: ("ai.branespace.fixture.memory_restart_b.recall"),
    },
}
OPERATION_BINDING_DIGESTS = {
    MEMORY_OBSERVE_CAPABILITY_NAME: "sha256:" + ("a" * 64),
    MEMORY_RECALL_CAPABILITY_NAME: "sha256:" + ("b" * 64),
}
EXPECTED_VALUES = {"a": "memory owned by provider A", "b": "memory owned by provider B"}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--phase", choices=("write", "read"), required=True)
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--plugin-source-root", type=Path, required=True)
    args = parser.parse_args()

    app_home = args.home.expanduser().resolve()
    plugin_source_root = args.plugin_source_root.expanduser().resolve()
    if args.phase == "write":
        _initialize_and_activate(app_home, plugin_source_root)

    mounted = load_and_mount_plugin_runtime(
        home=app_home,
        plugin_source_roots=(plugin_source_root,),
    )
    try:
        if args.phase == "write":
            results = {
                suffix: _invoke_handler(
                    app_home=app_home,
                    plugin_source_root=plugin_source_root,
                    mounted=mounted,
                    provider_id=PROVIDER_IDS[suffix][MEMORY_OBSERVE_CAPABILITY_NAME],
                    capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
                    request={
                        "schema_version": 1,
                        "input": [{"type": "text", "text": EXPECTED_VALUES[suffix]}],
                    },
                )
                for suffix in ("a", "b")
            }
        else:
            results = {
                suffix: _invoke_handler(
                    app_home=app_home,
                    plugin_source_root=plugin_source_root,
                    mounted=mounted,
                    provider_id=PROVIDER_IDS[suffix][MEMORY_RECALL_CAPABILITY_NAME],
                    capability_name=MEMORY_RECALL_CAPABILITY_NAME,
                    request={
                        "schema_version": 1,
                        "input": [{"type": "text", "text": "recall the saved value"}],
                    },
                )
                for suffix in ("a", "b")
            }
        active_provider_ids = tuple(
            sorted(
                descriptor.provider_id
                for descriptor in mounted.loading_result.active_capabilities.descriptors()
                if descriptor.provider_plugin_id in PROVIDER_PLUGIN_IDS
            )
        )
    finally:
        asyncio.run(mounted.stop())

    print(
        json.dumps(
            {
                "phase": args.phase,
                "results": results,
                "active_provider_ids": active_provider_ids,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )
    return 0


def _initialize_and_activate(app_home: Path, plugin_source_root: Path) -> None:
    init_output = io.StringIO()
    with redirect_stdout(init_output):
        init_status = cli_main(("init", "--home", str(app_home)))
    if init_status != 0:
        raise RuntimeError("test home initialization failed")

    for plugin_id in PROVIDER_PLUGIN_IDS:
        install_plugin(
            home=app_home,
            plugin_id=plugin_id,
            plugin_source_roots=(plugin_source_root,),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        enable_plugin(
            home=app_home,
            plugin_id=plugin_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        activation = activate_plugin(
            home=app_home,
            plugin_id=plugin_id,
            plugin_source_roots=(plugin_source_root,),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        if not activation.activated:
            raise RuntimeError(f"test plugin activation failed: {plugin_id}")


def _invoke_handler(
    *,
    app_home: Path,
    plugin_source_root: Path,
    mounted: Any,
    provider_id: str,
    capability_name: str,
    request: dict[str, Any],
) -> Any:
    handlers = tuple(
        reference
        for reference in mounted.loading_result.provider_handlers
        if reference.provider_id == provider_id and reference.capability_name == capability_name
    )
    if len(handlers) != 1 or not handlers[0].accepts_context:
        raise RuntimeError("test provider handler unavailable")

    prepared = _prepare_memory_provider_database(
        home=app_home,
        plugin_source_roots=(plugin_source_root,),
        mounted_runtime=mounted,
        provider_id=provider_id,
        capability_name=capability_name,
        operation_binding_digest=OPERATION_BINDING_DIGESTS[capability_name],
    )
    binding = selected_corpus_binding(prepared)
    if capability_name == MEMORY_RECALL_CAPABILITY_NAME:
        # A later turn may recall the observation from the original turn.
        binding = replace(binding, generation_pin=GENERATION_PIN, causal_exclusion_id="next-turn")
    with _open_memory_provider_database(prepared, corpus_binding=binding) as operation:
        return handlers[0].handler(request, operation.provider_context)


if __name__ == "__main__":
    raise SystemExit(main())
