from __future__ import annotations

import copy
import importlib
import pickle
import unittest

from branespace.kernel.domain.domain_records.external_authority import (
    DomainRecordExternalAuthorityScope,
)
from branespace.kernel.domain.domain_records.external_authority_provider_context import (
    DomainRecordExternalAuthorityProviderContextUnavailableError,
    DomainRecordExternalAuthorityProviderContextValidationError,
    seal_domain_record_external_authority_provider_context,
)
from branespace.plugin_api.runtime.domain_records.external_authority_v1 import (
    DomainRecordExternalAuthorityProviderContext,
)


class ExternalAuthorityProviderContextTests(unittest.TestCase):
    def test_public_runtime_leaf_exports_only_the_provider_context_alias(self) -> None:
        facade = importlib.import_module(
            "branespace.plugin_api.runtime.domain_records.external_authority_v1"
        )
        canonical = importlib.import_module(
            "branespace.kernel.domain.domain_records.external_authority_provider_context"
        )

        self.assertEqual(facade.__all__, ("DomainRecordExternalAuthorityProviderContext",))
        self.assertIs(
            facade.DomainRecordExternalAuthorityProviderContext,
            canonical.DomainRecordExternalAuthorityProviderContext,
        )
        self.assertFalse(hasattr(facade, "seal_domain_record_external_authority_provider_context"))

    def test_context_exposes_only_exact_coordinates_settings_and_named_secrets(self) -> None:
        requested: list[str] = []
        control = seal_domain_record_external_authority_provider_context(
            authority_coordinate=_coordinate(),
            record_declarations=_declarations(),
            connection_settings={"endpoint_url": "https://example.invalid"},
            secret_resolver=lambda name: requested.append(name) or "resolved-value",
        )

        with control as context:
            self.assertIs(type(context), DomainRecordExternalAuthorityProviderContext)
            self.assertEqual(context.authority_coordinate["mode_id"], "remote")
            self.assertEqual(context.record_declarations, tuple(_declarations()))
            self.assertEqual(
                context.connection_settings["endpoint_url"],
                "https://example.invalid",
            )
            self.assertEqual(context.require_secret("authority_credential"), "resolved-value")
            self.assertEqual(requested, ["authority_credential"])
            for forbidden in (
                "connection_id",
                "connection_ref",
                "vault",
                "capability_invoker",
                "record_store",
            ):
                self.assertFalse(hasattr(context, forbidden))

        with self.assertRaises(DomainRecordExternalAuthorityProviderContextUnavailableError):
            _ = context.connection_settings

    def test_context_cannot_be_constructed_copied_pickled_or_reentered(self) -> None:
        with self.assertRaises(TypeError):
            DomainRecordExternalAuthorityProviderContext()
        control = seal_domain_record_external_authority_provider_context(
            authority_coordinate=_coordinate(),
            record_declarations=_declarations(),
            connection_settings={},
            secret_resolver=lambda _name: "value",
        )
        with control as context:
            with self.assertRaises(TypeError):
                copy.copy(context)
            with self.assertRaises(TypeError):
                pickle.dumps(context)
        with (
            self.assertRaises(DomainRecordExternalAuthorityProviderContextUnavailableError),
            control,
        ):
            pass

    def test_secret_like_connection_settings_and_unsorted_declarations_fail_closed(self) -> None:
        with self.assertRaises(DomainRecordExternalAuthorityProviderContextValidationError):
            seal_domain_record_external_authority_provider_context(
                authority_coordinate=_coordinate(),
                record_declarations=_declarations(),
                connection_settings={"api_key": "not-even-a-real-secret"},
                secret_resolver=lambda _name: "value",
            )
        with self.assertRaises(DomainRecordExternalAuthorityProviderContextValidationError):
            seal_domain_record_external_authority_provider_context(
                authority_coordinate=_coordinate(),
                record_declarations=tuple(reversed(_declarations())),
                connection_settings={},
                secret_resolver=lambda _name: "value",
            )

    def test_connection_settings_reject_credentials_embedded_in_urls(self) -> None:
        for endpoint_url in (
            "https://fixture-user:embedded-value@example.invalid/api",
            "https://example.invalid/api?access_token=embedded-value",
            "https://example.invalid/api?key=embedded-value",
            "https://example.invalid/api?X-Amz-Signature=embedded-value",
            "https://example.invalid/api#token=embedded-value",
        ):
            with (
                self.subTest(endpoint_url=endpoint_url),
                self.assertRaises(DomainRecordExternalAuthorityProviderContextValidationError),
            ):
                seal_domain_record_external_authority_provider_context(
                    authority_coordinate=_coordinate(),
                    record_declarations=_declarations(),
                    connection_settings={"endpoint_url": endpoint_url},
                    secret_resolver=lambda _name: "value",
                )


def _scope() -> DomainRecordExternalAuthorityScope:
    return DomainRecordExternalAuthorityScope.from_parts(
        declaring_plugin_id="example.records",
        plugin_version="1.2.3",
        manifest_digest="sha256:" + "1" * 64,
        runtime_artifact_revision="sha256:" + "2" * 64,
        settings_revision="01/opaque",
        mode_id="remote",
        provider_id="example.records.remote",
        provider_plugin_id="example.records",
        connection_type_id="example.database",
        connection_type_digest="sha256:" + "3" * 64,
        connection_binding_digest="sha256:" + "4" * 64,
        authority_declaration_digest="sha256:" + "5" * 64,
        record_declaration_set_digest="sha256:" + "6" * 64,
    )


def _coordinate() -> dict[str, object]:
    return {
        key: value
        for key, value in _scope().payload.items()
        if key not in {"schema_version", "operations"}
    }


def _declarations() -> list[dict[str, str]]:
    return [
        {
            "record_type_id": "example.record_a.v1",
            "declaration_digest": "sha256:" + "7" * 64,
        },
        {
            "record_type_id": "example.record_b.v1",
            "declaration_digest": "sha256:" + "8" * 64,
        },
    ]


if __name__ == "__main__":
    unittest.main()
