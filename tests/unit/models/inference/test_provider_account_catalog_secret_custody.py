from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from threading import RLock
from typing import Any
from unittest.mock import patch

from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    ModelInferenceProviderAuthorityDescriptor,
    ModelProviderAccountCatalogResolverReference,
    MountedPluginRuntime,
    ProviderHandlerReference,
)
from branespace.app.services.models.provider_account_catalog import (
    list_model_provider_account_catalog_from_mounted_runtime,
)
from branespace.app.services.models.provider_account_catalog import queries as catalog_queries
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.substrate.secrets import SecretValue
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from tests.support.substrate.home import durable_snapshot, initialized_home

_CANARY = "provider-account-catalog-secret-canary"
_CONNECTION_TYPE_ID = "ai.example.catalog_provider.connection.v1"
_DIGEST = "sha256:" + ("a" * 64)
_PLUGIN_ID = "ai.example.catalog_provider"
_PROVIDER_ID = "ai.example.catalog_provider.default"


class ProviderAccountCatalogSecretCustodyTests(unittest.TestCase):
    def test_revealed_secret_result_collapses_to_sanitized_unavailable_without_storage(
        self,
    ) -> None:
        contexts: list[RecordingCatalogContext] = []

        def resolve(_query: Any, context: RecordingCatalogContext) -> dict[str, Any]:
            raw_secret = context.require_bound_connection().require_secret("api_key").reveal()
            return {
                "schema_id": "model.provider_account_catalog.v1",
                "provider_id": _PROVIDER_ID,
                "capability_name": MODEL_INFER_CAPABILITY_NAME,
                "models": [
                    {
                        "model_id": raw_secret,
                        "classification": "account_available",
                        "owned_by": None,
                        "created_at": None,
                    }
                ],
            }

        selected = _selected_catalog_provider(resolve)
        runtime_snapshot = object()
        mounted = object.__new__(MountedPluginRuntime)
        mounted._loading_result = runtime_snapshot
        mounted._generation_lock = RLock()

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            before = durable_snapshot(app_home)

            def build_context(**kwargs: Any) -> RecordingCatalogContext:
                context = RecordingCatalogContext(**kwargs)
                contexts.append(context)
                return context

            with (
                patch.object(
                    MountedPluginRuntime,
                    "loading_result_for_host",
                    return_value=runtime_snapshot,
                ),
                patch.object(
                    catalog_queries,
                    "_select_catalog_provider",
                    return_value=selected,
                ),
                patch.object(
                    catalog_queries,
                    "ProviderAccountCatalogContext",
                    side_effect=build_context,
                ),
            ):
                result = list_model_provider_account_catalog_from_mounted_runtime(
                    home=app_home,
                    plugin_source_roots=(),
                    mounted_runtime=mounted,
                    provider_id=_PROVIDER_ID,
                    vault=object(),
                )

            after = durable_snapshot(app_home)
            persisted_bytes = b"".join(
                path.read_bytes() for path in app_home.rglob("*") if path.is_file()
            )

        self.assertEqual(result.state, "unavailable")
        self.assertEqual(result.reason, "model provider account catalog unavailable.")
        self.assertEqual(result.models, ())
        self.assertEqual(before, after)
        self.assertNotIn(_CANARY.encode(), persisted_bytes)
        self.assertNotIn(_CANARY, repr(result))
        self.assertEqual(len(contexts), 1)
        self.assertTrue(contexts[0].invalidated)


class RecordingCatalogContext:
    def __init__(self, *, secret_value_recorder: Any, **_kwargs: Any) -> None:
        self._secret_value_recorder = secret_value_recorder
        self.invalidated = False

    def require_bound_connection(self) -> RecordingCatalogContext:
        return self

    def require_secret(self, _requirement_name: str) -> SecretValue:
        self._secret_value_recorder(_CANARY)
        return SecretValue(_CANARY)

    def _invalidate_operation_scope(self) -> None:
        self.invalidated = True


def _selected_catalog_provider(resolve: Any) -> Any:
    provider = ActiveCapabilityProviderDescriptor(
        provider_id=_PROVIDER_ID,
        provider_plugin_id=_PLUGIN_ID,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class=RiskClass.HIGH,
    )
    return catalog_queries._SelectedCatalogProvider(
        provider=provider,
        resolver=ModelProviderAccountCatalogResolverReference(
            provider_id=_PROVIDER_ID,
            provider_plugin_id=_PLUGIN_ID,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            resolver=resolve,
        ),
        authority=ModelInferenceProviderAuthorityDescriptor(
            provider_id=_PROVIDER_ID,
            provider_plugin_id=_PLUGIN_ID,
            provider_class="cloud_api",
            data_egress_class="external_provider",
            connection_type_id=_CONNECTION_TYPE_ID,
        ),
        activation=ActivatedPluginManifestDigest(
            plugin_id=_PLUGIN_ID,
            manifest_digest=_DIGEST,
            runtime_artifact_revision=_DIGEST,
        ),
        sidecars=(),
        handler=ProviderHandlerReference(
            provider_id=_PROVIDER_ID,
            provider_plugin_id=_PLUGIN_ID,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            handler=lambda _request, _context: {},
        ),
    )


if __name__ == "__main__":
    unittest.main()
