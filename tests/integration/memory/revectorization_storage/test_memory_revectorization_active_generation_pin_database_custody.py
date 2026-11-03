from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.memory.provider_databases.corpus_controller import (
    SelectedMemoryCorpusController,
)
from branespace.app.services.memory.provider_databases.pin_reads import (
    MemoryActiveGenerationPinDatabaseReadUnavailable,
    _read_prepared_memory_active_generation_pin_database,
)
from branespace.app.services.memory.provider_databases.queries import (
    MemoryProviderDatabaseFacetUnavailable,
    _prepare_memory_provider_database,
    _prepare_memory_revectorization_active_generation_pin_database,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_active_generation_pins import (
    MemoryRevectorizationActiveGenerationPinDatabaseBinding,
    MemoryRevectorizationProviderContextPinReadPurpose,
    MemoryRevectorizationStartPinReadPurpose,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_CONTRACT_DIGEST,
    MEMORY_REVECTORIZE_CONTRACT_ID,
    MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
    MemoryProviderDatabaseMode,
)
from branespace.plugin_api.memory.corpus_v1 import MemoryCorpusUnavailable
from tests.support.memory.providers.provider_database import (
    FixtureProvider,
    MemoryDatabaseFacetFixture,
    _write_json,
)

_MEMORY_SCOPE_DIGEST = "sha256:" + ("c" * 64)
_OPERATION_NONCE = "30d195ae-dd59-4a6a-a3ae-a35bd1699617"
_JOB_ID = "30d195ae-dd59-4a6a-a3ae-a35bd1699618"
_JOB_AUTHORIZATION_DIGEST = "sha256:" + ("d" * 64)
_ACQUISITION_GENERATION = 7
_OPERATION_BINDING_DIGEST = "sha256:" + ("e" * 64)


class MemoryRevectorizationActiveGenerationPinDatabaseCustodyTests(unittest.TestCase):
    def test_current_provider_evidence_seals_the_distinct_revectorization_shape(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = _add_revectorization_provider(fixture, "binding")
            mounted = fixture.mount()
            purpose = MemoryRevectorizationStartPinReadPurpose()
            prepared = _prepare_revectorization_pin(
                fixture,
                mounted,
                provider,
                purpose=purpose,
            )
            ordinary = _prepare_memory_provider_database(
                home=fixture.app_home,
                plugin_source_roots=fixture.source_roots,
                mounted_runtime=mounted,
                provider_id=provider.provider_id,
                capability_name=MEMORY_REVECTORIZE_CAPABILITY_NAME,
                operation_binding_digest=_OPERATION_BINDING_DIGEST,
            ).binding
            binding = prepared.binding

            self.assertIs(
                type(binding),
                MemoryRevectorizationActiveGenerationPinDatabaseBinding,
            )
            assert type(binding) is MemoryRevectorizationActiveGenerationPinDatabaseBinding
            self.assertEqual(binding.provider_id, ordinary.provider_id)
            self.assertEqual(binding.provider_plugin_id, ordinary.provider_plugin_id)
            self.assertEqual(binding.capability_name, ordinary.capability_name)
            self.assertEqual(binding.contract_id, ordinary.contract_id)
            self.assertEqual(binding.contract_digest, ordinary.contract_digest)
            self.assertEqual(
                binding.provider_activated_manifest_digest,
                ordinary.activated_manifest_digest,
            )
            self.assertEqual(
                binding.provider_runtime_artifact_revision,
                ordinary.runtime_artifact_revision,
            )
            self.assertEqual(binding.activation_event_id, ordinary.activation_event_id)
            self.assertEqual(binding.migrations, ordinary.migrations)
            self.assertIs(binding.mode, MemoryProviderDatabaseMode.READ)
            self.assertEqual(binding.memory_scope_digest, _MEMORY_SCOPE_DIGEST)
            self.assertEqual(binding.operation_nonce, _OPERATION_NONCE)
            self.assertIs(
                type(binding.read_purpose),
                MemoryRevectorizationStartPinReadPurpose,
            )
            self.assertIsNot(binding.read_purpose, purpose)
            self.assertNotIn(_OPERATION_NONCE, repr(prepared))

    def test_start_and_acquisition_bindings_use_the_same_one_shot_read_membrane(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = _add_revectorization_provider(fixture, "read")
            mounted = fixture.mount()
            transaction_count = 0
            original = SelectedMemoryCorpusController.with_transaction

            def tracked(
                controller: SelectedMemoryCorpusController,
                work: Any,
            ) -> Any:
                nonlocal transaction_count
                transaction_count += 1
                return original(controller, work)

            purposes = (
                MemoryRevectorizationStartPinReadPurpose(),
                MemoryRevectorizationProviderContextPinReadPurpose(
                    job_id=_JOB_ID,
                    job_authorization_digest=_JOB_AUTHORIZATION_DIGEST,
                    acquisition_generation=_ACQUISITION_GENERATION,
                ),
            )
            retained_databases: list[Any] = []
            with patch.object(
                SelectedMemoryCorpusController,
                "with_transaction",
                new=tracked,
            ):
                for purpose in purposes:
                    with self.subTest(purpose_type=type(purpose).__name__):
                        prepared = _prepare_revectorization_pin(
                            fixture,
                            mounted,
                            provider,
                            purpose=purpose,
                        )

                        def read(database: Any) -> object:
                            retained_databases.append(database)
                            self.assertEqual(
                                tuple(name for name in dir(database) if not name.startswith("_")),
                                (
                                    "decline",
                                    "native_search_profile",
                                    "observation",
                                    "read_page",
                                    "reserve",
                                    "retain",
                                    "search_native",
                                    "snapshot",
                                ),
                            )
                            return database.snapshot().generation

                        self.assertEqual(
                            _read_prepared_memory_active_generation_pin_database(
                                prepared=prepared,
                                memory_scope_id="fixture.memory.scope.v1",
                                work=read,
                                revalidate=lambda: None,
                            ),
                            None,
                        )

            self.assertEqual(transaction_count, 2)
            self.assertEqual(len(retained_databases), 2)
            for database in retained_databases:
                with self.assertRaises(MemoryCorpusUnavailable):
                    database.snapshot()

    def test_revectorization_preparation_is_capability_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            observe_provider = fixture.add_provider("wrong_capability")
            mounted = fixture.mount()

            with self.assertRaises(MemoryProviderDatabaseFacetUnavailable):
                _prepare_revectorization_pin(
                    fixture,
                    mounted,
                    observe_provider,
                    purpose=MemoryRevectorizationStartPinReadPurpose(),
                )

    def test_lifecycle_or_acquisition_authorization_drift_blocks_the_callback(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = _add_revectorization_provider(fixture, "drift")
            mounted = fixture.mount()
            purpose = MemoryRevectorizationProviderContextPinReadPurpose(
                job_id=_JOB_ID,
                job_authorization_digest=_JOB_AUTHORIZATION_DIGEST,
                acquisition_generation=_ACQUISITION_GENERATION,
            )
            prepared = _prepare_revectorization_pin(
                fixture,
                mounted,
                provider,
                purpose=purpose,
            )
            callback_called = False

            object.__setattr__(
                prepared.binding.read_purpose,
                "job_authorization_digest",
                "sha256:" + ("f" * 64),
            )

            def forbidden(_database: Any) -> None:
                nonlocal callback_called
                callback_called = True

            with self.assertRaises(MemoryActiveGenerationPinDatabaseReadUnavailable):
                _read_prepared_memory_active_generation_pin_database(
                    prepared=prepared,
                    memory_scope_id="fixture.memory.scope.v1",
                    work=forbidden,
                    revalidate=lambda: None,
                )
            self.assertFalse(callback_called)

            current = _prepare_revectorization_pin(
                fixture,
                mounted,
                provider,
                purpose=purpose,
            )
            disable_plugin(
                home=fixture.app_home,
                plugin_id=provider.plugin_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            with self.assertRaises(MemoryActiveGenerationPinDatabaseReadUnavailable):
                _read_prepared_memory_active_generation_pin_database(
                    prepared=current,
                    memory_scope_id="fixture.memory.scope.v1",
                    work=forbidden,
                    revalidate=lambda: None,
                )
            self.assertFalse(callback_called)


def _prepare_revectorization_pin(
    fixture: MemoryDatabaseFacetFixture,
    mounted: Any,
    provider: FixtureProvider,
    *,
    purpose: MemoryRevectorizationStartPinReadPurpose
    | MemoryRevectorizationProviderContextPinReadPurpose,
):
    return _prepare_memory_revectorization_active_generation_pin_database(
        home=fixture.app_home,
        plugin_source_roots=fixture.source_roots,
        mounted_runtime=mounted,
        provider_id=provider.provider_id,
        memory_scope_digest=_MEMORY_SCOPE_DIGEST,
        operation_nonce=_OPERATION_NONCE,
        read_purpose=purpose,
    )


def _add_revectorization_provider(
    fixture: MemoryDatabaseFacetFixture,
    suffix: str,
) -> FixtureProvider:
    plugin_id = f"ai.branespace.fixture.memory_revectorization_{suffix}"
    provider_id = f"fixture.memory_revectorization_{suffix}.revectorize"
    plugin_dir = fixture.plugin_root / f"memory-revectorization-{suffix}"
    plugin_dir.mkdir()
    marker_path = fixture.root / f"handler-revectorization-{suffix}-called"
    (plugin_dir / "runtime.py").write_text(
        f"""
from pathlib import Path

MARKER = Path({str(marker_path)!r})

def handle(_request, _provider_context):
    MARKER.write_text("called", encoding="utf-8")
    raise AssertionError("database custody must not invoke the provider handler")

def register(context):
    context.provide_capability(
        provider_id={provider_id!r},
        capability_name={MEMORY_REVECTORIZE_CAPABILITY_NAME!r},
        risk_class="high",
        handler=handle,
    )
    context.declare_provider_contract(
        provider_id={provider_id!r},
        steward_plugin_id={MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MEMORY_REVECTORIZE_CONTRACT_ID!r},
        contract_digest={MEMORY_REVECTORIZE_CONTRACT_DIGEST!r},
    )
""".strip(),
        encoding="utf-8",
    )
    _write_json(
        plugin_dir / "plugin.json",
        {
            "id": plugin_id,
            "name": plugin_id,
            "version": "0.1.0",
            "type": "provider",
            "entrypoints": {"python": "runtime:register"},
            "capabilities": {
                "provides": [
                    {
                        "name": MEMORY_REVECTORIZE_CAPABILITY_NAME,
                        "risk_class": "high",
                        "contract_references": [
                            {
                                "steward_plugin_id": (
                                    MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID
                                ),
                                "contract_id": MEMORY_REVECTORIZE_CONTRACT_ID,
                                "contract_digest": MEMORY_REVECTORIZE_CONTRACT_DIGEST,
                            }
                        ],
                    }
                ],
                "requires": [],
            },
            "brane_types": [],
            "relation_types": [],
            "event_types": [],
            "projections": [],
            "streams": [],
            "migrations": [],
            "runtime_artifacts": ["runtime.py"],
            "settings_schema": {},
        },
    )
    fixture._install_enable_activate(plugin_id)
    return FixtureProvider(
        plugin_id=plugin_id,
        provider_id=provider_id,
        plugin_dir=plugin_dir,
        marker_path=marker_path,
    )


if __name__ == "__main__":
    unittest.main()
