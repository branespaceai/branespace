from __future__ import annotations


def on_ready(context):
    context.record_observation(
        kind="ready",
        data={"probe": "app_lifecycle_ready"},
    )


def register(context):
    context.register_app_lifecycle_hook(
        hook_id="ready",
        signal_name="app.lifecycle.ready",
        handler=on_ready,
    )
