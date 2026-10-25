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
    read_plugin_registry_sources,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.registry_sources import (
    PLUGIN_REGISTRY_PROTOCOL_VERSION,
    PLUGIN_REGISTRY_SOURCE_CREATED_EVENT_TYPE,
    PLUGIN_REGISTRY_SOURCE_DELETED_EVENT_TYPE,
    PLUGIN_REGISTRY_SOURCE_EVENT_SOURCE,
    PLUGIN_REGISTRY_SOURCE_REPLACED_EVENT_TYPE,
    PluginRegistrySourceDocument,
    PluginRegistrySourceKind,
    PluginRegistrySourceRecord,
    PluginRegistrySourceStatus,
    PluginRegistrySourceValidationError,
    PluginRegistryTrustedKey,
    PluginRegistryTrustedKeyStatus,
    plugin_registry_source_event_payload,
    plugin_registry_source_identity_digest,
    validate_plugin_registry_display_name,
    validate_plugin_registry_enabled,
    validate_plugin_registry_id,
    validate_plugin_registry_priority,
    validate_plugin_registry_source_kind,
)
from branespace.kernel.services.extensions.plugin_registry_sources import (
    PluginRegistrySourceCapacityExceeded,
    PluginRegistrySourceIdentityChanged,
    PluginRegistrySourceRevisionConflict,
    PluginRegistrySourceService,
    PluginRegistrySourceUniquenessConflict,
)

SOURCE_ID = "registry_source_0123456789abcdef0123456789abcdef"
SECOND_SOURCE_ID = "registry_source_fedcba9876543210fedcba9876543210"
REVISION_1 = "rev_11111111111111111111111111111111"
REVISION_2 = "rev_22222222222222222222222222222222"
REVISION_3 = "rev_33333333333333333333333333333333"
REVISION_4 = "rev_44444444444444444444444444444444"
REVISION_5 = "rev_55555555555555555555555555555555"
REVISION_6 = "rev_66666666666666666666666666666666"
CREATED_AT = "2026-08-20T10:00:00.000Z"
UPDATED_AT = "2026-08-20T10:00:01.000Z"
DELETED_AT = "2026-08-20T10:00:02.000Z"


class PluginRegistrySourceDomainTests(unittest.TestCase):
    def test_public_local_field_validators_close_the_pre_egress_seam(self) -> None:
        self.assertIs(
            validate_plugin_registry_source_kind("custom"),
            PluginRegistrySourceKind.CUSTOM,
        )
        self.assertEqual(validate_plugin_registry_id("registry.example"), "registry.example")
        self.assertEqual(validate_plugin_registry_display_name("Registry"), "Registry")
        self.assertTrue(validate_plugin_registry_enabled(True))
        self.assertEqual(validate_plugin_registry_priority(1_000), 1_000)

        invalid_calls = (
            lambda: validate_plugin_registry_source_kind("unknown"),
            lambda: validate_plugin_registry_id("Registry Example"),
            lambda: validate_plugin_registry_display_name(" Registry"),
            lambda: validate_plugin_registry_enabled(1),
            lambda: validate_plugin_registry_priority(True),
            lambda: validate_plugin_registry_priority(1_001),
        )
        for invalid_call in invalid_calls:
            with self.assertRaises(PluginRegistrySourceValidationError):
                invalid_call()

    def test_official_prototype_identity_matches_cross_repository_vector(self) -> None:
        public_key = "PROTOTYPE_ONLY_REPLACE_WITH_REAL_ED25519_PUBLIC_KEY"
        key = trusted_key(
            key_id="official-prototype-2026-01",
            public_key=public_key,
            status=PluginRegistryTrustedKeyStatus.PROTOTYPE_PLACEHOLDER,
        )

        self.assertEqual(
            key.fingerprint,
            "sha256:1e6d91cd6eda062439b41d80820c25bdf00f12cc242e37096d3f084afbc0acaa",
        )
        self.assertEqual(
            plugin_registry_source_identity_digest(
                registry_id="ai.branespace.registry.official",
                base_url="https://registry.branespace.ai",
                api_base_url="https://registry.branespace.ai/api/registry/v1",
                anonymous_access=True,
                trusted_keys=(key,),
            ),
            "sha256:49ce498ed8bc7845fce2ec817e2060176e81137fb5375130db33d9221269e210",
        )

    def test_identity_is_self_validating_and_key_readiness_is_structural(self) -> None:
        document = source_document(enabled=False)
        record = PluginRegistrySourceRecord(
            source_id=SOURCE_ID,
            document=document,
            revision=REVISION_1,
            status=PluginRegistrySourceStatus.ACTIVE,
            created_at=CREATED_AT,
            updated_at=CREATED_AT,
        )

        self.assertTrue(document.acquisition_ready)
        self.assertTrue(record.acquisition_ready)
        self.assertFalse(record.acquisition_available)
        self.assertFalse(active_record(source_document()).acquisition_available)
        with self.assertRaisesRegex(PluginRegistrySourceValidationError, "identity_digest"):
            dataclass_replace(document, identity_digest="sha256:" + "f" * 64)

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

    def test_custom_lan_http_is_explicitly_admitted_but_official_http_is_not(self) -> None:
        document = source_document(
            registry_id="registry.corporate",
            base_url="http://registry.company.lan:8080",
        )

        self.assertTrue(document.allow_insecure_http)
        with self.assertRaisesRegex(PluginRegistrySourceValidationError, "official.*HTTPS"):
            dataclass_replace(document, kind=PluginRegistrySourceKind.OFFICIAL)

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

    def test_store_round_trips_metadata_only_source_with_empty_key_set(self) -> None:
        record = active_record(source_document(trusted_keys=()))

        stored = self.project(record)

        self.assertEqual(stored, record)
        self.assertFalse(stored.acquisition_ready)
        self.assertEqual(read_plugin_registry_source(self.path, source_id=SOURCE_ID), record)
        self.assertEqual(
            self.store.list_records(
                limit=101,
                after_source_id=SOURCE_ID,
                include_deleted=False,
            ),
            (),
        )

    def test_service_appends_canonical_events_and_preserves_cas_tombstone(self) -> None:
        service = self.service(REVISION_1, REVISION_2, REVISION_3)
        document = source_document()

        created = service.create(
            source_id=SOURCE_ID,
            document=document,
            timestamp=CREATED_AT,
            command_origin="local.http",
            actor_id="local-user",
        )
        idempotent = service.create(
            source_id=SOURCE_ID,
            document=document,
            timestamp=UPDATED_AT,
            command_origin="local.http",
            actor_id="local-user",
        )
        disabled_document = dataclass_replace(
            document,
            display_name="Private Registry",
            enabled=False,
            priority=40,
        )
        replaced = service.replace(
            source_id=SOURCE_ID,
            expected_revision=created.record.revision,
            document=disabled_document,
            timestamp=UPDATED_AT,
            command_origin="local.cli",
            actor_id="local-user",
        )
        with self.assertRaises(PluginRegistrySourceRevisionConflict):
            service.replace(
                source_id=SOURCE_ID,
                expected_revision=created.record.revision,
                document=disabled_document,
                timestamp=UPDATED_AT,
                command_origin="local.cli",
                actor_id="local-user",
            )
        with self.assertRaises(PluginRegistrySourceIdentityChanged):
            service.replace(
                source_id=SOURCE_ID,
                expected_revision=replaced.record.revision,
                document=source_document(
                    base_url="https://other.example.test",
                    registry_id=document.registry_id,
                ),
                timestamp=DELETED_AT,
                command_origin="local.cli",
                actor_id="local-user",
            )
        deleted = service.delete(
            source_id=SOURCE_ID,
            expected_revision=replaced.record.revision,
            timestamp=DELETED_AT,
            command_origin="local.http",
            actor_id="local-user",
        )
        delete_retry = service.delete(
            source_id=SOURCE_ID,
            expected_revision=deleted.record.revision,
            timestamp=DELETED_AT,
            command_origin="local.http",
            actor_id="local-user",
        )

        self.assertTrue(created.changed)
        self.assertFalse(idempotent.changed)
        self.assertTrue(replaced.changed)
        self.assertTrue(replaced.record.acquisition_ready)
        self.assertFalse(replaced.record.acquisition_available)
        self.assertTrue(deleted.changed)
        self.assertFalse(delete_retry.changed)
        self.assertIs(deleted.record.status, PluginRegistrySourceStatus.DELETED)
        self.assertEqual(deleted.record.deleted_at, DELETED_AT)
        self.assertEqual(
            [event.event_type for event in self.events.list_events()],
            [
                PLUGIN_REGISTRY_SOURCE_CREATED_EVENT_TYPE,
                PLUGIN_REGISTRY_SOURCE_REPLACED_EVENT_TYPE,
                PLUGIN_REGISTRY_SOURCE_DELETED_EVENT_TYPE,
            ],
        )
        self.assertEqual(self.events.list_events()[1].payload["previous_revision"], REVISION_1)
        self.assertEqual(
            self.store.list_records(
                limit=101,
                after_source_id=None,
                include_deleted=False,
            ),
            (),
        )
        self.assertEqual(
            read_plugin_registry_source(self.path, source_id=SOURCE_ID),
            deleted.record,
        )

    def test_active_uniqueness_is_atomic_disabled_reserves_and_delete_releases(self) -> None:
        service = self.service(
            REVISION_1,
            REVISION_2,
            REVISION_3,
            REVISION_4,
            REVISION_5,
            REVISION_6,
        )
        document = source_document()
        created = service.create(
            source_id=SOURCE_ID,
            document=document,
            timestamp=CREATED_AT,
            command_origin="local.http",
            actor_id=None,
        )
        disabled = service.replace(
            source_id=SOURCE_ID,
            expected_revision=created.record.revision,
            document=dataclass_replace(document, enabled=False),
            timestamp=UPDATED_AT,
            command_origin="local.http",
            actor_id=None,
        )
        events_before_conflict = self.events.list_events()
        conflicts = (
            source_document(
                registry_id="other-registry.example",
                base_url=document.base_url,
            ),
            source_document(
                registry_id=document.registry_id,
                base_url="https://other-registry.example.test",
            ),
        )
        for conflicting_document in conflicts:
            with self.assertRaises(PluginRegistrySourceUniquenessConflict):
                service.create(
                    source_id=SECOND_SOURCE_ID,
                    document=conflicting_document,
                    timestamp=UPDATED_AT,
                    command_origin="local.http",
                    actor_id=None,
                )

        self.assertEqual(self.events.list_events(), events_before_conflict)
        self.assertIsNone(self.store.get(SECOND_SOURCE_ID))
        deleted = service.delete(
            source_id=SOURCE_ID,
            expected_revision=disabled.record.revision,
            timestamp=DELETED_AT,
            command_origin="local.http",
            actor_id=None,
        )
        recreated = service.create(
            source_id=SECOND_SOURCE_ID,
            document=document,
            timestamp=DELETED_AT,
            command_origin="local.http",
            actor_id=None,
        )

        self.assertIs(deleted.record.status, PluginRegistrySourceStatus.DELETED)
        self.assertTrue(recreated.changed)
        self.assertEqual(
            read_plugin_registry_sources(self.path, limit=101),
            (recreated.record,),
        )

    def test_create_rejects_more_than_100_non_deleted_sources_before_event(self) -> None:
        for ordinal in range(100):
            source_id = "registry_source_" + f"{ordinal:032x}"
            record = PluginRegistrySourceRecord(
                source_id=source_id,
                document=source_document(
                    registry_id=f"registry-{ordinal}.example",
                    base_url=f"https://r{ordinal}.example.test",
                ),
                revision="rev_" + f"{ordinal:032x}",
                status=PluginRegistrySourceStatus.ACTIVE,
                created_at=CREATED_AT,
                updated_at=CREATED_AT,
            )
            self.project(record)
        service = self.service(REVISION_1)

        with self.assertRaises(PluginRegistrySourceCapacityExceeded):
            service.create(
                source_id="registry_source_ffffffffffffffffffffffffffffffff",
                document=source_document(
                    registry_id="overflow.example",
                    base_url="https://overflow.example.test",
                ),
                timestamp=UPDATED_AT,
                command_origin="local.cli",
                actor_id=None,
            )

        self.assertEqual(len(self.events.list_events()), 100)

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
