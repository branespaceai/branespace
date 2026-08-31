from __future__ import annotations

import unittest
from dataclasses import replace

from branespace.kernel.domain.substrate.connections import (
    ConnectionRecord,
    ConnectionStatus,
    connection_binding_digest,
)


class ConnectionBindingDigestTests(unittest.TestCase):
    def test_every_current_binding_coordinate_changes_the_digest(self) -> None:
        baseline = _record()
        baseline_digest = connection_binding_digest(baseline)
        changes = (
            replace(baseline, connection_id="conn_" + "2" * 32),
            replace(baseline, connection_type_id="example.other"),
            replace(baseline, declaring_plugin_id="example.other"),
            replace(baseline, connection_type_digest="sha256:" + "2" * 64),
            replace(baseline, status=ConnectionStatus.DISABLED, disabled_at="now"),
            replace(baseline, settings={"project": "other"}),
            replace(
                baseline,
                secret_refs={"token": "plugin:example_other"},
            ),
            replace(baseline, updated_at="2026-08-31T00:00:01.000Z"),
        )

        self.assertRegex(baseline_digest, r"^sha256:[0-9a-f]{64}$")
        self.assertTrue(
            all(connection_binding_digest(changed) != baseline_digest for changed in changes)
        )

    def test_secret_ref_order_does_not_change_the_digest(self) -> None:
        baseline = _record(
            secret_refs={
                "token": "plugin:example_token",
                "service.key": "plugin:example_service_key",
            }
        )
        reordered = replace(
            baseline,
            secret_refs={
                "service.key": "plugin:example_service_key",
                "token": "plugin:example_token",
            },
        )

        self.assertEqual(
            connection_binding_digest(baseline),
            connection_binding_digest(reordered),
        )


def _record(*, secret_refs: dict[str, str] | None = None) -> ConnectionRecord:
    return ConnectionRecord(
        connection_id="conn_" + "1" * 32,
        display_name="Example",
        connection_type_id="example.remote",
        declaring_plugin_id="example.records",
        connection_type_digest="sha256:" + "1" * 64,
        status=ConnectionStatus.ACTIVE,
        settings={"project": "primary"},
        secret_refs=({"token": "plugin:example_token"} if secret_refs is None else secret_refs),
        created_at="2026-08-31T00:00:00.000Z",
        updated_at="2026-08-31T00:00:00.000Z",
    )


if __name__ == "__main__":
    unittest.main()
