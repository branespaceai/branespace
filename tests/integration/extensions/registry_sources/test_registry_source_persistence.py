from __future__ import annotations

import base64
import hashlib
import tempfile
import unittest
from dataclasses import replace as dataclass_replace
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
    load_migrations,
)
from branespace.data_layer.sqlite.extensions.plugin_registry_sources import (
    PluginRegistrySourceReadError,
    SQLitePluginRegistrySourceStore,
    read_plugin_registry_source,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.registry_sources import (
    PLUGIN_REGISTRY_PROTOCOL_VERSION,
    PLUGIN_REGISTRY_SOURCE_CREATED_EVENT_TYPE,
    PLUGIN_REGISTRY_SOURCE_EVENT_SOURCE,
    PluginRegistrySourceDocument,
    PluginRegistrySourceKind,
    PluginRegistrySourceRecord,
    PluginRegistrySourceStatus,
    PluginRegistrySourceValidationError,
    PluginRegistryTrustedKey,
    PluginRegistryTrustedKeyStatus,
    plugin_registry_source_event_payload,
    plugin_registry_source_identity_digest,
)
from branespace.kernel.services.extensions.plugin_registry_sources import (
    PluginRegistrySourceService,
)

SOURCE_ID = "registry_source_0123456789abcdef0123456789abcdef"
SECOND_SOURCE_ID = "registry_source_fedcba9876543210fedcba9876543210"
REVISION_1 = "rev_11111111111111111111111111111111"
CREATED_AT = "2026-08-20T10:00:00.000Z"
UPDATED_AT = "2026-08-20T10:00:01.000Z"


class PluginRegistrySourceDomainTests(unittest.TestCase):
    def test_prototype_key_is_persistable_but_never_acquisition_ready(self) -> None:
        public_key = "PROTOTYPE_ONLY_REPLACE_WITH_REAL_ED25519_PUBLIC_KEY"
        key = trusted_key(
            public_key=public_key,
            status=PluginRegistryTrustedKeyStatus.PROTOTYPE_PLACEHOLDER,
        )
        document = source_document(trusted_keys=(key,))

        self.assertFalse(document.acquisition_ready)
        self.assertFalse(source_document(trusted_keys=()).acquisition_ready)

    def test_document_rejects_noncanonical_or_weakened_v1_identity(self) -> None:
        document = source_document()
        invalid_mutations = (
            {"anonymous_access": False},
            {"api_base_url": "https://api.example.test/api/registry/v1"},
            {"api_base_url": "https://registry.example.test/api/registry/v2"},
            {"base_url": "https://registry.example.test:0"},
            {"base_url": "https://[0:0:0:0:0:0:0:1]"},
            {"base_url": "https://999.1.1.1"},
            {"base_url": "https://bad_host.example"},
            {"display_name": "Registry\u0085name"},
        )
        for mutation in invalid_mutations:
            with (
                self.subTest(mutation=mutation),
                self.assertRaises(PluginRegistrySourceValidationError),
            ):
                dataclass_replace(document, **mutation)

    def test_public_key_requires_canonical_base64url_matching_fingerprint(self) -> None:
        key = trusted_key()
        with self.assertRaisesRegex(PluginRegistrySourceValidationError, "unpadded base64url"):
            dataclass_replace(key, public_key=key.public_key + "=")
        with self.assertRaisesRegex(PluginRegistrySourceValidationError, "fingerprint"):
            dataclass_replace(key, fingerprint="sha256:" + "0" * 64)


class PluginRegistrySourcePersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.home = ensure_home(Path(self._temporary.name) / ".branespace")
        initialize_database(self.home)
        self.path = database_path(self.home)
        self.connection = connect_database(self.path)
        self.addCleanup(self.connection.close)
        self.store = SQLitePluginRegistrySourceStore(self.connection)
        self.events = SQLiteEventStore(self.connection)
        self.transactions = SQLiteUnitOfWork(self.connection)

    def project(self, record):
        with self.transactions.transaction():
            self.events.append(
                event_type=PLUGIN_REGISTRY_SOURCE_CREATED_EVENT_TYPE,
                source=PLUGIN_REGISTRY_SOURCE_EVENT_SOURCE,
                actor_id=None,
                payload=plugin_registry_source_event_payload(
                    record, previous_revision=None, command_origin="local.cli"
                ),
            )
            return self.store.create(record=record)

    def service(self, *revisions: str) -> PluginRegistrySourceService:
        revision_iterator = iter(revisions)
        return PluginRegistrySourceService(
            sources=self.store,
            events=self.events,
            transactions=self.transactions,
            revision_factory=revision_iterator.__next__,
        )

    def test_migration_adds_empty_unseeded_registry_source_projection(self) -> None:
        migrations = [
            migration
            for migration in load_migrations()
            if migration.name == "extensions_observability"
        ]

        self.assertEqual([migration.name for migration in migrations], ["extensions_observability"])
        self.assertEqual(
            self.store.list_records(limit=101, after_source_id=None, include_deleted=True),
            (),
        )

    def test_read_recomputes_identity_digest_and_rejects_tampered_projection(self) -> None:
        record = active_record(source_document())
        self.project(record)
        self.connection.execute(
            "UPDATE plugin_registry_sources SET identity_digest = ? WHERE source_id = ?",
            ("sha256:" + "f" * 64, SOURCE_ID),
        )

        with self.assertRaises(PluginRegistrySourceReadError):
            read_plugin_registry_source(self.path, source_id=SOURCE_ID)


def trusted_key(
    *,
    key_id: str = "registry-2026-01",
    public_key: str | None = None,
    status: PluginRegistryTrustedKeyStatus = PluginRegistryTrustedKeyStatus.ACTIVE,
) -> PluginRegistryTrustedKey:
    if public_key is None:
        public_key = base64.urlsafe_b64encode(b"k" * 32).decode("ascii").rstrip("=")
    decoded = base64.urlsafe_b64decode(public_key + "=" * (-len(public_key) % 4))
    return PluginRegistryTrustedKey(
        key_id=key_id,
        algorithm="ed25519",
        public_key=public_key,
        fingerprint="sha256:" + hashlib.sha256(decoded).hexdigest(),
        status=status,
    )


def source_document(
    *,
    registry_id: str = "registry.example",
    base_url: str = "https://registry.example.test",
    enabled: bool = True,
    trusted_keys: tuple[PluginRegistryTrustedKey, ...] | None = None,
) -> PluginRegistrySourceDocument:
    keys = (trusted_key(),) if trusted_keys is None else trusted_keys
    api_base_url = base_url + "/api/registry/v1"
    identity_digest = plugin_registry_source_identity_digest(
        registry_id=registry_id,
        base_url=base_url,
        api_base_url=api_base_url,
        anonymous_access=True,
        trusted_keys=keys,
    )
    return PluginRegistrySourceDocument(
        kind=PluginRegistrySourceKind.CUSTOM,
        registry_id=registry_id,
        display_name="Example Registry",
        base_url=base_url,
        api_base_url=api_base_url,
        protocol_version=PLUGIN_REGISTRY_PROTOCOL_VERSION,
        anonymous_access=True,
        enabled=enabled,
        priority=20,
        allow_insecure_http=base_url.startswith("http://"),
        identity_digest=identity_digest,
        trusted_keys=keys,
    )


def active_record(document: PluginRegistrySourceDocument) -> PluginRegistrySourceRecord:
    return PluginRegistrySourceRecord(
        source_id=SOURCE_ID,
        document=document,
        revision=REVISION_1,
        status=PluginRegistrySourceStatus.ACTIVE,
        created_at=CREATED_AT,
        updated_at=CREATED_AT,
    )


if __name__ == "__main__":
    unittest.main()
