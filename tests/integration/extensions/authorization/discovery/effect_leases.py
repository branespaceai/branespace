"""Observe active storage leases at OAuth effect boundaries."""

import sys
from contextlib import contextmanager


@contextmanager
def observe_effect_leases(self, vault):
    from tests.unit.connections.test_oauth_metadata_http import FakeTlsSocket

    provider = self.runtime._publication_metadata.storage_provider
    handler = next(
        item for item in self.runtime.provider_handlers if item.provider_id == self.source_id
    )
    codes = {handler.handler.__code__: "handler", FakeTlsSocket.sendall.__code__: "send"}
    codes.update(
        (getattr(type(vault), name).__code__, name)
        for name in ("has_secret", "read_secret", "store_secret", "delete_secret")
    )
    effects = []

    def observe(code, _offset):
        effects.append((codes[code], self.active_storage_leases(provider)))

    monitoring, event = sys.monitoring, sys.monitoring.events.PY_START
    for tool_id in range(6):
        try:
            monitoring.use_tool_id(tool_id, "branespace.oauth_effect_leases")
        except ValueError:
            continue
        break
    else:
        self.fail("No monitoring tool slot is available for effect lease observation")
    try:
        monitoring.register_callback(tool_id, event, observe)
        for code in codes:
            monitoring.set_local_events(tool_id, code, event)
        yield effects
    finally:
        for code in codes:
            monitoring.set_local_events(tool_id, code, 0)
        monitoring.register_callback(tool_id, event, None)
        monitoring.free_tool_id(tool_id)


def assert_effects_released(self, effects):
    self.assertTrue({"handler", "send", "read_secret"} <= {name for name, _ in effects})
    self.assertTrue(all(active == 0 for _, active in effects), effects)
