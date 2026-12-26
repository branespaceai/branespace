from __future__ import annotations

from pathlib import Path
from textwrap import dedent

from tests.support.extensions.runtime_loading import write_manifest


def handlerless_provider_source(
    provider_id: str, *, capability_name: str = "model.chat.infer", risk_class: str = "low"
) -> str:
    return dedent(
        f"""\
        def register(context):
            context.provide_capability(
                provider_id={provider_id!r},
                capability_name={capability_name!r},
                risk_class={risk_class!r},
            )
        """
    )


def write_chat_manifest(plugin_dir: Path, plugin_id: str, entrypoint: str) -> Path:
    return write_manifest(
        plugin_dir / "plugin.json",
        plugin_id=plugin_id,
        entrypoint=entrypoint,
        provides=("model.chat.infer",),
    )
