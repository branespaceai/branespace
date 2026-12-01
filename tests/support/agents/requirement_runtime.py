"""Load Agent requirement declarations from a normally activated fixture plugin."""

import json
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from branespace.app.services.extensions.runtime.loading.runtime_loading import (
    load_plugin_runtime_providers,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_payload
from tests.support.plugins.lifecycle import (
    MODEL_PLUGIN_ID,
    install_enable_activate_plugin,
    write_model_plugin,
)
from tests.support.substrate.home import initialized_home


@contextmanager
def installed_requirement_runtime(
    manifest: PluginManifest, *, model_provider: str, memory_provider: str | None = None
):
    """Keep the exact selected store alive while the caller inspects publication."""
    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        home = initialized_home(root)
        catalog = root / "plugins"
        plugin = catalog / "fixture"
        plugin.mkdir(parents=True)
        (plugin / "plugin.json").write_text(
            json.dumps(manifest_contract_payload(manifest)), encoding="utf-8"
        )
        program = f"""def handle(request, context):
    raise AssertionError("inspecting a requirement cannot dispatch its provider")


def register(context):
    context.provide_capability(
        provider_id={model_provider!r}, capability_name="agent.run", risk_class="high", handler=handle
    )
    context.declare_agent_run_model_requirement(
        provider_id={model_provider!r}, execution_profile="agent.run.single_move.model_only.v1"
    )
"""
        if memory_provider is not None:
            program += f"""    context.provide_capability(
        provider_id={memory_provider!r}, capability_name="agent.run", risk_class="high", handler=handle
    )
    context.declare_agent_run_memory_aware_requirement(provider_id={memory_provider!r})
"""
        (plugin / "fixture_runtime.py").write_text(program, encoding="utf-8")
        write_model_plugin(catalog)
        install_enable_activate_plugin(home, MODEL_PLUGIN_ID, catalog, require_activated=True)
        install_enable_activate_plugin(home, manifest.id, catalog, require_activated=True)
        with load_plugin_runtime_providers(
            home=home, plugin_source_roots=(catalog,), included_plugin_ids=(manifest.id,)
        ) as loaded:
            yield loaded
