from __future__ import annotations

import base64
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.extensions.registry import (
    RegistryHttpResponse,
    RegistryReadTransport,
    RegistryTransportError,
)
from branespace.app.services.extensions.registry_sources import (
    OFFICIAL_PLUGIN_REGISTRY_ID,
    PluginRegistrySourceCommandConflict,
    PluginRegistrySourceCommandError,
    PluginRegistrySourceCommandNotFound,
    PluginRegistrySourceCommandOutcomeUnknown,
    PluginRegistrySourceCommandUnavailable,
    PluginRegistrySourceQueryError,
    create_plugin_registry_source,
    delete_plugin_registry_source,
    get_plugin_registry_source,
    list_plugin_registry_catalog,
    list_plugin_registry_sources,
    probe_plugin_registry_source,
    recommend_plugin_registry_source,
    replace_plugin_registry_source,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugin_registry_sources import (
    PluginRegistrySourceProjectionError,
    PluginRegistrySourceReadError,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError

OFFICIAL_ORIGIN = "https://registry.branespace.ai"
CUSTOM_ORIGIN = "https://registry.company.lan"
SOURCE_ID = "registry_source_00000000000000000000000000000001"
UNCONFIRMED_DIGEST = "sha256:" + "0" * 64
ACTIVE_KEY = base64.urlsafe_b64encode(bytes(range(32))).decode("ascii").rstrip("=")


class PluginRegistrySourceServiceTests(unittest.TestCase):
    def test_recommendation_and_empty_list_perform_no_egress_or_implicit_create(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = _initialized_home(tmpdir)
            with patch(
                "branespace.app.runtime.plugins.registry_http.UrllibRegistryReadTransport.get"
            ) as registry_read:
                recommendation = recommend_plugin_registry_source()
                listed = list_plugin_registry_sources(home=home)
            registry_read.assert_not_called()
            events = _source_events(home)

        self.assertEqual(recommendation.base_url, OFFICIAL_ORIGIN)
        self.assertTrue(recommendation.requires_explicit_confirmation)
        self.assertEqual(listed.sources, ())
        self.assertEqual(listed.recommended, recommendation)
        self.assertFalse(listed.acquisition_available)
        self.assertEqual(events, ())

    def test_list_projects_the_full_capped_set_by_priority_then_source_id(self) -> None:
        configurations = (
            (
                "registry_source_00000000000000000000000000000003",
                "https://registry-z.company.lan",
                "com.company.registry.z",
                20,
            ),
            (
                "registry_source_00000000000000000000000000000002",
                "https://registry-b.company.lan",
                "com.company.registry.b",
                10,
            ),
            (
                "registry_source_00000000000000000000000000000001",
                "https://registry-a.company.lan",
                "com.company.registry.a",
                10,
            ),
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            home = _initialized_home(tmpdir)
            for source_id, origin, registry_id, priority in configurations:
                discovery = _discovery(origin=origin, registry_id=registry_id)
                probe = _probe_source(_FakeTransport([_json_response(discovery)]), base_url=origin)
                _create_source(
                    home,
                    _FakeTransport([_json_response(discovery)]),
                    kind="custom",
                    base_url=origin,
                    display_name=registry_id,
                    priority=priority,
                    expected_registry_id=probe.registry_id,
                    expected_identity_digest=probe.identity_digest,
                    source_id_factory=lambda value=source_id: value,
                )

            listed = list_plugin_registry_sources(home=home)

        self.assertEqual(
            tuple(source.source_id for source in listed.sources),
            (
                "registry_source_00000000000000000000000000000001",
                "registry_source_00000000000000000000000000000002",
                "registry_source_00000000000000000000000000000003",
            ),
        )

    def test_explicit_probe_create_mutable_cas_catalog_and_tombstone_flow(self) -> None:
        transport = _FakeTransport(
            [
                _json_response(_discovery()),
                _json_response(_discovery()),
                _json_response(_discovery()),
                _json_response(_catalog_page()),
            ]
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            home = _initialized_home(tmpdir)
            probe = _probe_source(transport)
            created = _create_source(
                home,
                transport,
                expected_registry_id=probe.registry_id,
                expected_identity_digest=probe.identity_digest,
            )
            listed = list_plugin_registry_sources(home=home)
            disabled = replace_plugin_registry_source(
                home=home,
                source_id=SOURCE_ID,
                expected_revision=created.source.revision,
                display_name="Corporate-approved official registry",
                enabled=False,
                priority=20,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            calls_before_rejected_catalog = len(transport.calls)
            with self.assertRaisesRegex(PluginRegistrySourceQueryError, "disabled"):
                _list_catalog(home, transport)
            self.assertEqual(len(transport.calls), calls_before_rejected_catalog)
            enabled = replace_plugin_registry_source(
                home=home,
                source_id=SOURCE_ID,
                expected_revision=disabled.source.revision,
                display_name=disabled.source.display_name,
                enabled=True,
                priority=disabled.source.priority,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            catalog = _list_catalog(home, transport, q="memory", page=1, page_size=12)
            deleted = delete_plugin_registry_source(
                home=home,
                source_id=SOURCE_ID,
                expected_revision=enabled.source.revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            after_delete = list_plugin_registry_sources(home=home)
            event_types = tuple(event.event_type for event in _source_events(home))

        self.assertTrue(created.changed)
        self.assertEqual(listed.sources, (created.source,))
        self.assertNotIn(ACTIVE_KEY, repr(created.source))
        self.assertFalse(disabled.source.enabled)
        self.assertEqual(catalog.source_revision, enabled.source.revision)
        self.assertEqual(catalog.items[0].plugin_id, "ai.branespace.memory")
        self.assertFalse(catalog.acquisition_available)
        self.assertEqual(deleted.source.status, "deleted")
        self.assertEqual(after_delete.sources, ())
        self.assertEqual(
            event_types,
            (
                "kernel.plugin_registry_source.created",
                "kernel.plugin_registry_source.replaced",
                "kernel.plugin_registry_source.replaced",
                "kernel.plugin_registry_source.deleted",
            ),
        )

    def test_create_requires_exact_reprobe_identity_and_does_not_persist_mismatch(
        self,
    ) -> None:
        transport = _FakeTransport([_json_response(_discovery())])
        with tempfile.TemporaryDirectory() as tmpdir:
            home = _initialized_home(tmpdir)
            with self.assertRaises(PluginRegistrySourceCommandConflict):
                _create_source(home, transport, expected_identity_digest=UNCONFIRMED_DIGEST)
            listed = list_plugin_registry_sources(home=home)
            events = _source_events(home)

        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(listed.sources, ())
        self.assertEqual(events, ())

    def test_malformed_create_input_is_rejected_before_registry_egress(self) -> None:
        cases = (
            ("kind", "community"),
            ("display_name", ""),
            ("display_name", "x" * 129),
            ("enabled", 1),
            ("priority", True),
            ("priority", -1),
            ("priority", 1_001),
            ("allow_insecure_http", "false"),
            ("expected_registry_id", "Not Canonical"),
            ("expected_identity_digest", "0" * 64),
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            home = _initialized_home(tmpdir)
            for field_name, invalid_value in cases:
                with self.subTest(field_name=field_name, invalid_value=invalid_value):
                    transport = _FakeTransport([_json_response(_discovery())])
                    arguments = {
                        "expected_identity_digest": UNCONFIRMED_DIGEST,
                        field_name: invalid_value,
                    }
                    with self.assertRaises(PluginRegistrySourceCommandError):
                        _create_source(home, transport, **arguments)
                    self.assertEqual(transport.calls, [])

            self.assertEqual(list_plugin_registry_sources(home=home).sources, ())

            with self.assertRaisesRegex(PluginRegistrySourceQueryError, "source_id"):
                get_plugin_registry_source(
                    home=Path(tmpdir) / "must-not-be-resolved",
                    source_id="not-a-source-id",
                )

    def test_probe_and_create_reject_incoherent_transport_flags_without_egress(
        self,
    ) -> None:
        cases = (
            (OFFICIAL_ORIGIN, True),
            ("http://registry.company.lan", False),
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            home = _initialized_home(tmpdir)
            for base_url, allow_insecure_http in cases:
                with self.subTest(
                    base_url=base_url,
                    allow_insecure_http=allow_insecure_http,
                ):
                    probe_transport = _FakeTransport([_json_response(_discovery())])
                    with self.assertRaises(PluginRegistrySourceQueryError):
                        _probe_source(
                            probe_transport,
                            base_url=base_url,
                            allow_insecure_http=allow_insecure_http,
                        )
                    self.assertEqual(probe_transport.calls, [])

                    create_transport = _FakeTransport([_json_response(_discovery())])
                    with self.assertRaises(PluginRegistrySourceCommandError):
                        _create_source(
                            home,
                            create_transport,
                            kind="custom",
                            base_url=base_url,
                            display_name="Registry",
                            allow_insecure_http=allow_insecure_http,
                            expected_registry_id="com.company.registry",
                            expected_identity_digest=UNCONFIRMED_DIGEST,
                        )
                    self.assertEqual(create_transport.calls, [])

    def test_catalog_reprobe_rejects_key_drift_before_catalog_fetch(self) -> None:
        initial = _discovery()
        drifted = _discovery()
        drifted["publicKeys"] = [
            {
                "id": "registry-2026-02",
                "algorithm": "ed25519",
                "publicKey": base64.urlsafe_b64encode(bytes(range(1, 33)))
                .decode("ascii")
                .rstrip("="),
                "status": "active",
            }
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            home = _initialized_home(tmpdir)
            probe = _probe_source(_FakeTransport([_json_response(initial)]))
            _create_source(
                home,
                _FakeTransport([_json_response(initial)]),
                expected_registry_id=probe.registry_id,
                expected_identity_digest=probe.identity_digest,
            )
            drift_transport = _FakeTransport([_json_response(drifted)])
            with self.assertRaisesRegex(
                PluginRegistrySourceQueryError,
                "no longer matches",
            ):
                _list_catalog(home, drift_transport)

        self.assertEqual(len(drift_transport.calls), 1)

    def test_malformed_catalog_input_is_rejected_before_identity_reprobe(self) -> None:
        discovery = _discovery()
        with tempfile.TemporaryDirectory() as tmpdir:
            home = _initialized_home(tmpdir)
            probe = _probe_source(_FakeTransport([_json_response(discovery)]))
            _create_source(
                home,
                _FakeTransport([_json_response(discovery)]),
                expected_registry_id=probe.registry_id,
                expected_identity_digest=probe.identity_digest,
            )
            cases = (
                {"q": "x" * 129},
                {"q": "unsafe\x00query"},
                {"page": True},
                {"page": 0},
                {"page": 10_001},
                {"page_size": True},
                {"page_size": 0},
                {"page_size": 51},
            )
            for override in cases:
                with self.subTest(override=override):
                    transport = _FakeTransport([])
                    with self.assertRaises(PluginRegistrySourceQueryError):
                        _list_catalog(home, transport, **override)
                    self.assertEqual(transport.calls, [])

    def test_host_curated_kind_and_insecure_acknowledgement_cannot_be_spoofed(
        self,
    ) -> None:
        cases = (
            (
                "official",
                CUSTOM_ORIGIN,
                "com.company.registry",
                False,
            ),
            (
                "custom",
                OFFICIAL_ORIGIN,
                OFFICIAL_PLUGIN_REGISTRY_ID,
                False,
            ),
            (
                "custom",
                OFFICIAL_ORIGIN,
                "com.company.registry.spoofed-official-base",
                False,
            ),
            (
                "custom",
                CUSTOM_ORIGIN,
                OFFICIAL_PLUGIN_REGISTRY_ID,
                False,
            ),
        )
        for kind, origin, registry_id, allow_insecure in cases:
            with self.subTest(kind=kind, origin=origin, allow_insecure=allow_insecure):
                transport = _FakeTransport(
                    [_json_response(_discovery(origin=origin, registry_id=registry_id))]
                )
                with tempfile.TemporaryDirectory() as tmpdir:
                    home = _initialized_home(tmpdir)
                    probe = _probe_source(
                        _FakeTransport(
                            [_json_response(_discovery(origin=origin, registry_id=registry_id))]
                        ),
                        base_url=origin,
                        allow_insecure_http=allow_insecure,
                    )
                    with self.assertRaises(PluginRegistrySourceCommandError):
                        _create_source(
                            home,
                            transport,
                            kind=kind,
                            base_url=origin,
                            display_name="Spoofed presentation",
                            allow_insecure_http=allow_insecure,
                            expected_registry_id=probe.registry_id,
                            expected_identity_digest=probe.identity_digest,
                        )
                    self.assertEqual(
                        list_plugin_registry_sources(home=home).sources,
                        (),
                    )

    def test_create_rejects_a_discovery_without_anonymous_read_access(self) -> None:
        discovery = _discovery(origin=CUSTOM_ORIGIN, registry_id="com.company.registry")
        discovery["anonymousAccess"] = False
        probe = _probe_source(_FakeTransport([_json_response(discovery)]), base_url=CUSTOM_ORIGIN)
        with tempfile.TemporaryDirectory() as tmpdir:
            home = _initialized_home(tmpdir)
            with self.assertRaisesRegex(
                PluginRegistrySourceCommandError,
                "anonymous",
            ):
                _create_source(
                    home,
                    _FakeTransport([_json_response(discovery)]),
                    kind="custom",
                    base_url=CUSTOM_ORIGIN,
                    display_name="Private registry",
                    expected_registry_id=probe.registry_id,
                    expected_identity_digest=probe.identity_digest,
                )
            self.assertEqual(list_plugin_registry_sources(home=home).sources, ())

    def test_command_admission_and_sanitized_transport_failures_precede_state(self) -> None:
        transport = _FakeTransport([_json_response(_discovery())])
        with self.assertRaises(PluginRegistrySourceQueryError):
            probe_plugin_registry_source(
                base_url=OFFICIAL_ORIGIN,
                allow_insecure_http=False,
                command_origin="remote.http",
                transport=transport,
            )
        self.assertEqual(transport.calls, [])

        private_sentinel = "private-key-body-sentinel"
        failed = _FailingTransport(private_sentinel)
        with (
            self.assertRaises(PluginRegistrySourceCommandUnavailable) as raised,
            tempfile.TemporaryDirectory() as tmpdir,
        ):
            home = _initialized_home(tmpdir)
            _create_source(home, failed, expected_identity_digest=UNCONFIRMED_DIGEST)
        self.assertNotIsInstance(raised.exception, PluginRegistrySourceCommandOutcomeUnknown)
        self.assertNotIn(private_sentinel, str(raised.exception))

    def test_mutation_outcome_unknown_is_not_collapsed_into_retriable_unavailability(
        self,
    ) -> None:
        transport = _FakeTransport([_json_response(_discovery())])
        with tempfile.TemporaryDirectory() as tmpdir:
            home = _initialized_home(tmpdir)
            probe = _probe_source(_FakeTransport([_json_response(_discovery())]))
            with (
                patch(
                    "branespace.app.services.extensions.registry_sources.commands."
                    "PluginRegistrySourceService.create",
                    side_effect=TransactionCommitOutcomeUnknownError("ambiguous"),
                ),
                self.assertRaises(PluginRegistrySourceCommandOutcomeUnknown),
            ):
                _create_source(
                    home,
                    transport,
                    expected_registry_id=probe.registry_id,
                    expected_identity_digest=probe.identity_digest,
                )

    def test_missing_mutations_and_projection_failures_keep_distinct_taxonomy(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = _initialized_home(tmpdir)
            for operation in (
                lambda: replace_plugin_registry_source(
                    home=home,
                    source_id=SOURCE_ID,
                    expected_revision="rev_00000000000000000000000000000001",
                    display_name="Missing",
                    enabled=True,
                    priority=10,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                ),
                lambda: delete_plugin_registry_source(
                    home=home,
                    source_id=SOURCE_ID,
                    expected_revision="rev_00000000000000000000000000000001",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                ),
            ):
                with (
                    self.subTest(operation=operation),
                    self.assertRaises(PluginRegistrySourceCommandNotFound),
                ):
                    operation()

            with (
                patch(
                    "branespace.app.services.extensions.registry_sources.commands.read_source",
                    side_effect=PluginRegistrySourceReadError("private-read-sentinel"),
                ),
                self.assertRaises(PluginRegistrySourceCommandUnavailable) as read_failure,
            ):
                replace_plugin_registry_source(
                    home=home,
                    source_id=SOURCE_ID,
                    expected_revision="rev_00000000000000000000000000000001",
                    display_name="Unavailable",
                    enabled=True,
                    priority=10,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
            self.assertNotIsInstance(
                read_failure.exception, PluginRegistrySourceCommandOutcomeUnknown
            )
            self.assertNotIn("private-read-sentinel", str(read_failure.exception))

            with (
                patch(
                    "branespace.app.services.extensions.registry_sources.commands."
                    "PluginRegistrySourceService.delete",
                    side_effect=PluginRegistrySourceProjectionError("private-projection-sentinel"),
                ),
                self.assertRaises(PluginRegistrySourceCommandUnavailable) as projection_failure,
            ):
                delete_plugin_registry_source(
                    home=home,
                    source_id=SOURCE_ID,
                    expected_revision="rev_00000000000000000000000000000001",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
            self.assertNotIsInstance(
                projection_failure.exception, PluginRegistrySourceCommandOutcomeUnknown
            )
            self.assertNotIn(
                "private-projection-sentinel",
                str(projection_failure.exception),
            )


def _source_events(home: Path):
    with closing(connect_database(database_path(home))) as connection:
        return SQLiteEventStore(connection).list_events_by_type(
            event_types=(
                "kernel.plugin_registry_source.created",
                "kernel.plugin_registry_source.replaced",
                "kernel.plugin_registry_source.deleted",
            )
        )


def _probe_source(
    transport: RegistryReadTransport,
    *,
    base_url: str = OFFICIAL_ORIGIN,
    allow_insecure_http: bool = False,
):
    return probe_plugin_registry_source(
        base_url=base_url,
        allow_insecure_http=allow_insecure_http,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        transport=transport,
    )


def _create_source(
    home: Path, transport: RegistryReadTransport, *, expected_identity_digest: str, **overrides
):
    arguments: dict[str, object] = {
        "home": home,
        "kind": "official",
        "base_url": OFFICIAL_ORIGIN,
        "display_name": "Official registry",
        "enabled": True,
        "priority": 10,
        "allow_insecure_http": False,
        "expected_registry_id": OFFICIAL_PLUGIN_REGISTRY_ID,
        "expected_identity_digest": expected_identity_digest,
        "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
        "transport": transport,
        "source_id_factory": lambda: SOURCE_ID,
        **overrides,
    }
    return create_plugin_registry_source(**arguments)


def _list_catalog(home: Path, transport: RegistryReadTransport, **options):
    return list_plugin_registry_catalog(
        home=home,
        source_id=SOURCE_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        transport=transport,
        **options,
    )


class _FakeTransport:
    def __init__(self, responses: list[RegistryHttpResponse]) -> None:
        self._responses = responses
        self.calls: list[str] = []

    def get(self, url: str, *, max_bytes: int, timeout_seconds: float) -> RegistryHttpResponse:
        self.calls.append(url)
        response = self._responses.pop(0)
        return RegistryHttpResponse(
            requested_url=url,
            final_url=url,
            status=response.status,
            content_type=response.content_type,
            body=response.body,
            content_encoding=response.content_encoding,
        )


class _FailingTransport:
    def __init__(self, detail: str) -> None:
        self._detail = detail

    def get(self, url: str, *, max_bytes: int, timeout_seconds: float) -> RegistryHttpResponse:
        raise RegistryTransportError(self._detail)


def _json_response(value: object) -> RegistryHttpResponse:
    return RegistryHttpResponse(
        requested_url="unused",
        final_url="unused",
        status=200,
        content_type="application/json",
        body=json.dumps(value).encode("utf-8"),
    )


def _discovery(
    *,
    origin: str = OFFICIAL_ORIGIN,
    registry_id: str = OFFICIAL_PLUGIN_REGISTRY_ID,
) -> dict[str, object]:
    return {
        "protocol": "ai.branespace.registry",
        "protocolVersion": "1.0",
        "id": registry_id,
        "name": "Registry",
        "origin": origin,
        "apiBaseUrl": origin + "/api/registry/v1",
        "catalogSnapshotUrl": origin + "/api/registry/v1/catalog/snapshot",
        "publicKeys": [
            {
                "id": "registry-2026-01",
                "algorithm": "ed25519",
                "publicKey": ACTIVE_KEY,
                "status": "active",
            }
        ],
        "capabilities": ["search", "packages"],
        "anonymousAccess": True,
        "generatedAt": "2026-08-20T12:00:00.000Z",
    }


def _catalog_page() -> dict[str, object]:
    return {
        "items": [
            {
                "id": "ai.branespace.memory",
                "slug": "memory",
                "displayName": "Memory",
                "summary": "Local-first memory plugin.",
                "publisher": {
                    "id": "ai.branespace",
                    "slug": "branespace",
                    "displayName": "Branespace",
                    "description": "The official project.",
                    "verification": "official",
                },
                "currentVersion": "1.0.0",
                "releaseChannel": "stable",
                "trustMode": "trusted-native",
                "verification": "official",
                "categories": ["memory"],
                "tags": ["local-first"],
                "iconUrl": "/icons/memory.svg",
                "licenseSpdx": "Apache-2.0",
                "compatibility": {
                    "kernel": ">=1.0.0",
                    "platforms": ["macOS", "Linux"],
                },
                "updatedAt": "2026-08-20T12:00:00.000Z",
                "featured": True,
                "official": True,
            }
        ],
        "page": 1,
        "pageSize": 12,
        "total": 1,
        "totalPages": 1,
    }


def _initialized_home(tmpdir: str) -> Path:
    home = ensure_home(Path(tmpdir) / ".branespace")
    initialize_selected_core(home)
    return home


if __name__ == "__main__":
    unittest.main()
