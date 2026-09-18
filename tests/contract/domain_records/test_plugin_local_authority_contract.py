from __future__ import annotations

import importlib
import unittest
from copy import deepcopy

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
)
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractInstanceValidationError,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.capabilities.catalog import CapabilityCatalog
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from branespace.plugin_api.contracts.domain_records.plugin_local_authority_v1 import (
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME,
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_DIGEST,
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_ID,
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID,
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_DATA_EGRESS_CLASS,
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_KIND,
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_OPERATIONS,
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_PROVIDER_CLASS,
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_REQUEST_SCHEMA_ID,
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_REQUIRED_RISK_CLASS,
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_RESPONSE_SCHEMA_ID,
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_SCOPE_SCHEMA_ID,
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_SETTINGS_SELECTION_KINDS,
    DomainRecordPluginLocalAuthorityContractValidationError,
    DomainRecordPluginLocalAuthorityOperationSeal,
    DomainRecordPluginLocalAuthorityScope,
    domain_record_plugin_local_authority_scope_digest,
    validate_domain_record_plugin_local_authority_operation_seal_binding,
    validate_domain_record_plugin_local_authority_operation_seal_payload,
    validate_domain_record_plugin_local_authority_scope_payload,
)
from tools.repository.repository_paths import REPOSITORY_ROOT

PLUGIN_ROOT = REPOSITORY_ROOT / "plugins"

EXPECTED_CONTRACT_DIGEST = "sha256:9339153c49f43713e4b1763ac8a694f41bcee230029726f6a5132167e664e510"
EXPECTED_SEMANTIC_PROFILE_DIGEST = (
    "sha256:b0cf0ed15ffa87e907f7d42ef108c4cbef9e525dd8c39687f5554c83f19888d4"
)
EXPECTED_REQUEST_SCHEMA_DIGEST = (
    "sha256:e995463fca7fb2a5aa7e03aa2d71714f84773e7eab58d48bd4b9f2a09f4cd83d"
)
EXPECTED_RESPONSE_SCHEMA_DIGEST = (
    "sha256:244f473c1ec3d188ba01f801a127751ca5e019f7b1a346dcc2148a0a7276f540"
)

EXACT_FACADE_EXPORTS = (
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_ID",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_DIGEST",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_REQUEST_SCHEMA_ID",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_RESPONSE_SCHEMA_ID",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_SCOPE_SCHEMA_ID",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_REQUIRED_RISK_CLASS",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_KIND",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_PROVIDER_CLASS",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_DATA_EGRESS_CLASS",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_OPERATIONS",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_SETTINGS_SELECTION_KINDS",
    "DomainRecordPluginLocalAuthorityContractValidationError",
    "DomainRecordPluginLocalAuthorityScope",
    "DomainRecordPluginLocalAuthorityOperationSeal",
    "domain_record_plugin_local_authority_scope_digest",
    "validate_domain_record_plugin_local_authority_scope_payload",
    "validate_domain_record_plugin_local_authority_operation_seal_payload",
    "validate_domain_record_plugin_local_authority_operation_seal_binding",
)

VALIDATION_BUDGET = CapabilityContractInstanceValidationBudget(
    max_nodes=10_000,
    max_depth=16,
    max_string_utf8_bytes=5_000_000,
    max_array_items=1_000,
    max_integer_bits=64,
)

PLUGIN_ID = "example.records"
PROVIDER_ID = "example.records.local"
OPERATION_ID = "00000000-0000-4000-8000-000000000001"
OPERATION_NONCE = "00000000-0000-4000-8000-000000000002"
REQUEST_DIGEST = "sha256:" + "9" * 64
DEADLINE_UNIX_MS = 1_788_489_600_000


def _digest(character: str) -> str:
    return "sha256:" + character * 64


def _scope(
    *,
    settings: dict[str, object] | None = None,
) -> DomainRecordPluginLocalAuthorityScope:
    return DomainRecordPluginLocalAuthorityScope.from_parts(
        declaring_plugin_id=PLUGIN_ID,
        plugin_version="1.2.3",
        manifest_digest=_digest("1"),
        runtime_artifact_revision=_digest("2"),
        settings=settings or {"kind": "default_without_record"},
        mode_id="local",
        provider_id=PROVIDER_ID,
        provider_plugin_id=PLUGIN_ID,
        database_binding_digest=_digest("3"),
        migration_binding_digest=_digest("4"),
        authority_declaration_digest=_digest("5"),
        record_declaration_set_digest=_digest("6"),
    )


def _grant(
    scope: DomainRecordPluginLocalAuthorityScope,
    **overrides: object,
) -> ScopedPermissionGrant:
    values: dict[str, object] = {
        "caller_plugin_id": PLUGIN_ID,
        "capability_name": DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME,
        "risk_class": DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_REQUIRED_RISK_CLASS,
        "authority_scope_schema_id": scope.schema_id,
        "authority_scope_digest": scope.digest,
    }
    values.update(overrides)
    return ScopedPermissionGrant(**values)  # type: ignore[arg-type]


def _seal(
    scope: DomainRecordPluginLocalAuthorityScope,
    grant: ScopedPermissionGrant,
    **overrides: object,
) -> DomainRecordPluginLocalAuthorityOperationSeal:
    values: dict[str, object] = {
        "scope": scope,
        "grant": grant,
        "operation_id": OPERATION_ID,
        "operation_nonce": OPERATION_NONCE,
        "operation": "read",
        "deadline_unix_ms": DEADLINE_UNIX_MS,
        "request_digest": REQUEST_DIGEST,
    }
    values.update(overrides)
    return DomainRecordPluginLocalAuthorityOperationSeal.from_parts(  # type: ignore[arg-type]
        **values
    )


class PluginLocalAuthorityScopeAndSealTests(unittest.TestCase):
    def test_exact_identities_locality_and_closed_operation_set(self) -> None:
        self.assertEqual(
            DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME,
            "domain.records.plugin_local_authority",
        )
        self.assertEqual(
            DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID,
            "ai.branespace.core.domain_records",
        )
        self.assertEqual(
            DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_ID,
            "domain.records.plugin_local_authority.v1",
        )
        self.assertEqual(
            DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_REQUEST_SCHEMA_ID,
            "domain.records.plugin_local_authority.request.v1",
        )
        self.assertEqual(
            DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_RESPONSE_SCHEMA_ID,
            "domain.records.plugin_local_authority.response.v1",
        )
        self.assertEqual(
            DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_SCOPE_SCHEMA_ID,
            "domain.records.plugin_local_authority_scope.v1",
        )
        self.assertIs(DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_REQUIRED_RISK_CLASS, RiskClass.HIGH)
        self.assertEqual(DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_KIND, "plugin_local_provider")
        self.assertEqual(DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_PROVIDER_CLASS, "local_runtime")
        self.assertEqual(DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_DATA_EGRESS_CLASS, "local_process")
        self.assertEqual(
            DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_OPERATIONS,
            {
                "query",
                "read",
                "semantic_snapshot",
                "create",
                "replace",
                "tombstone",
                "inspect_action",
            },
        )
        self.assertEqual(
            DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_SETTINGS_SELECTION_KINDS,
            {"default_without_record", "revision"},
        )

    def test_scope_is_exact_immutable_content_free_and_digest_significant(self) -> None:
        default = _scope()
        revision = _scope(settings={"kind": "revision", "revision": "settings/17"})

        self.assertEqual(default.schema_id, DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_SCOPE_SCHEMA_ID)
        self.assertEqual(default.digest, domain_record_plugin_local_authority_scope_digest(default))
        self.assertEqual(
            validate_domain_record_plugin_local_authority_scope_payload(default.payload),
            default.payload,
        )
        self.assertNotEqual(default.digest, revision.digest)
        for field_name in (
            "manifest_digest",
            "runtime_artifact_revision",
            "database_binding_digest",
            "migration_binding_digest",
            "authority_declaration_digest",
            "record_declaration_set_digest",
        ):
            changed = to_json_compatible(default.payload)
            changed[field_name] = _digest("7")
            with self.subTest(digest_significant_field=field_name):
                self.assertNotEqual(
                    default.digest,
                    DomainRecordPluginLocalAuthorityScope.from_payload(changed).digest,
                )
        self.assertEqual(
            frozenset(default.payload),
            {
                "schema_version",
                "declaring_plugin_id",
                "plugin_version",
                "manifest_digest",
                "runtime_artifact_revision",
                "settings",
                "authority_kind",
                "mode_id",
                "provider_id",
                "provider_plugin_id",
                "provider_class",
                "data_egress_class",
                "database_binding_digest",
                "migration_binding_digest",
                "authority_declaration_digest",
                "record_declaration_set_digest",
                "operations",
            },
        )
        for forbidden in (
            "connection",
            "connection_type_id",
            "connection_binding_digest",
            "credential",
            "secret",
            "path",
            "sql",
            "url",
            "caller",
            "request",
            "grant",
            "deadline",
            "nonce",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, default.payload)
        with self.assertRaises(TypeError):
            default.payload["mode_id"] = "forged"  # type: ignore[index]
        with self.assertRaises(TypeError):
            default.payload["settings"]["kind"] = "forged"  # type: ignore[index]

    def test_scope_rejects_remote_cross_plugin_drift_and_incomplete_coordinates(self) -> None:
        base = to_json_compatible(_scope().payload)
        mutations = (
            lambda value: value.update(connection_type_id="example.database"),
            lambda value: value.update(authority_kind="external_provider"),
            lambda value: value.update(provider_class="network_service"),
            lambda value: value.update(data_egress_class="user_owned_remote"),
            lambda value: value.update(provider_plugin_id="other.plugin"),
            lambda value: value.update(runtime_artifact_revision="missing"),
            lambda value: value.update(plugin_version="1." + "2" * 256 + ".3"),
            lambda value: value.pop("database_binding_digest"),
            lambda value: value.update(operations=list(reversed(value["operations"]))),
            lambda value: value.update(operations=value["operations"][:-1]),
            lambda value: value.update(
                settings={"kind": "default_without_record", "revision": "x"}
            ),
            lambda value: value.update(settings={"kind": "revision"}),
        )
        for mutate in mutations:
            value = deepcopy(base)
            mutate(value)
            with (
                self.subTest(value=value),
                self.assertRaises(DomainRecordPluginLocalAuthorityContractValidationError),
            ):
                DomainRecordPluginLocalAuthorityScope.from_payload(value)

    def test_operation_seal_carries_the_exact_scoped_grant_five_tuple(self) -> None:
        scope = _scope()
        grant = _grant(scope)
        seal = _seal(scope, grant)

        self.assertEqual(
            frozenset(seal.payload),
            {
                "schema_version",
                "operation_id",
                "operation_nonce",
                "operation",
                "deadline_unix_ms",
                "request_digest",
                "grant",
            },
        )
        self.assertEqual(
            to_json_compatible(seal.payload["grant"]),
            {
                "caller_plugin_id": grant.caller_plugin_id,
                "capability_name": grant.capability_name,
                "risk_class": grant.risk_class.value,
                "authority_scope_schema_id": grant.authority_scope_schema_id,
                "authority_scope_digest": grant.authority_scope_digest,
            },
        )
        validate_domain_record_plugin_local_authority_operation_seal_binding(
            seal,
            scope=scope,
            grant=grant,
            operation_id=OPERATION_ID,
            operation_nonce=OPERATION_NONCE,
            operation="read",
            deadline_unix_ms=DEADLINE_UNIX_MS,
            request_digest=REQUEST_DIGEST,
        )
        self.assertEqual(seal.operation_id, OPERATION_ID)
        self.assertEqual(seal.operation_nonce, OPERATION_NONCE)
        self.assertEqual(seal.operation, "read")

    def test_operation_and_nonce_are_separate_and_all_binding_drift_fails_closed(self) -> None:
        scope = _scope()
        grant = _grant(scope)
        with self.assertRaisesRegex(
            DomainRecordPluginLocalAuthorityContractValidationError,
            "nonce must differ",
        ):
            _seal(scope, grant, operation_nonce=OPERATION_ID)

        seal = _seal(scope, grant)
        binding_mutations = (
            {"operation_id": "00000000-0000-4000-8000-000000000003"},
            {"operation_nonce": "00000000-0000-4000-8000-000000000004"},
            {"operation": "query"},
            {"deadline_unix_ms": DEADLINE_UNIX_MS + 1},
            {"request_digest": _digest("8")},
        )
        for mutation in binding_mutations:
            expected = {
                "operation_id": OPERATION_ID,
                "operation_nonce": OPERATION_NONCE,
                "operation": "read",
                "deadline_unix_ms": DEADLINE_UNIX_MS,
                "request_digest": REQUEST_DIGEST,
            }
            expected.update(mutation)
            with (
                self.subTest(mutation=mutation),
                self.assertRaises(DomainRecordPluginLocalAuthorityContractValidationError),
            ):
                validate_domain_record_plugin_local_authority_operation_seal_binding(
                    seal,
                    scope=scope,
                    grant=grant,
                    **expected,  # type: ignore[arg-type]
                )

    def test_grant_and_seal_shape_drift_fail_closed(self) -> None:
        scope = _scope()
        mismatched_grants = (
            _grant(scope, caller_plugin_id="other.plugin"),
            _grant(scope, capability_name="domain.records.external_authority"),
            _grant(scope, risk_class=RiskClass.MEDIUM),
            _grant(scope, authority_scope_schema_id="other.scope.v1"),
            _grant(scope, authority_scope_digest=_digest("7")),
        )
        for grant in mismatched_grants:
            with (
                self.subTest(grant=grant),
                self.assertRaises(DomainRecordPluginLocalAuthorityContractValidationError),
            ):
                _seal(scope, grant)

        valid_grant = _grant(scope)
        base = to_json_compatible(_seal(scope, valid_grant).payload)
        invalid_payloads = (
            {**base, "connection": {}},
            {**base, "operation_id": OPERATION_NONCE},
            {**base, "operation": "execute_sql"},
            {**base, "deadline_unix_ms": False},
            {**base, "request_digest": _digest("A")},
            {**base, "grant": {**base["grant"], "risk_class": "critical"}},
            {**base, "grant": {**base["grant"], "connection_binding_digest": _digest("1")}},
        )
        for payload in invalid_payloads:
            with (
                self.subTest(payload=payload),
                self.assertRaises(DomainRecordPluginLocalAuthorityContractValidationError),
            ):
                validate_domain_record_plugin_local_authority_operation_seal_payload(payload)

        for grant_drift in (
            {"caller_plugin_id": "other.plugin"},
            {"authority_scope_digest": _digest("7")},
        ):
            payload = deepcopy(base)
            payload["grant"].update(grant_drift)
            drifted_seal = DomainRecordPluginLocalAuthorityOperationSeal.from_payload(payload)
            with (
                self.subTest(grant_drift=grant_drift),
                self.assertRaises(DomainRecordPluginLocalAuthorityContractValidationError),
            ):
                validate_domain_record_plugin_local_authority_operation_seal_binding(
                    drifted_seal,
                    scope=scope,
                    grant=valid_grant,
                    operation_id=OPERATION_ID,
                    operation_nonce=OPERATION_NONCE,
                    operation="read",
                    deadline_unix_ms=DEADLINE_UNIX_MS,
                    request_digest=REQUEST_DIGEST,
                )

    def test_facade_is_the_exact_closed_alias_surface(self) -> None:
        facade = importlib.import_module(
            "branespace.plugin_api.contracts.domain_records.plugin_local_authority_v1"
        )
        intermediate = importlib.import_module("branespace.plugin_api.contracts.domain_records")
        canonical = importlib.import_module(
            "branespace.kernel.domain.domain_records.plugin_local_authority"
        )

        self.assertEqual(facade.__all__, EXACT_FACADE_EXPORTS)
        self.assertEqual(intermediate.__all__, ())
        for name in EXACT_FACADE_EXPORTS:
            with self.subTest(name=name):
                self.assertIs(getattr(facade, name), getattr(canonical, name))
        for deferred_name in (
            "DomainRecordPluginLocalAuthorityRequest",
            "DomainRecordPluginLocalAuthorityResponse",
            "validate_domain_record_plugin_local_authority_request_payload",
            "validate_domain_record_plugin_local_authority_response_for_request",
        ):
            self.assertFalse(hasattr(facade, deferred_name))


class PluginLocalAuthorityStewardPackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.discovery = discover_source_plugins([PLUGIN_ROOT])
        if cls.discovery.errors or cls.discovery.conflicts:
            raise AssertionError("plugin source catalog is not structurally valid")
        cls.catalog = DeclaredCapabilityContractCatalog.from_source_records(cls.discovery.records)
        cls.package = next(
            package
            for package in cls.catalog.packages()
            if package.declared_steward_plugin_id
            == DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID
            and package.contract_id == DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_ID
        )
        cls.manifest = next(
            record.manifest
            for record in cls.discovery.records
            if record.manifest.id == DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID
        )

    def test_steward_package_is_exact_inert_and_release_bumped(self) -> None:
        self.assertTrue(self.catalog.structurally_valid())
        self.assertEqual(self.manifest.version, "0.1.1")
        self.assertEqual(self.manifest.entrypoints, {})
        self.assertEqual(self.manifest.capabilities.provides, ())
        self.assertEqual(self.manifest.capabilities.requires, ())
        self.assertEqual(self.manifest.runtime_artifacts, ())
        self.assertEqual(self.manifest.provider_runtime_artifacts, ())
        self.assertEqual(
            CapabilityCatalog.from_manifests([self.manifest]).providers_for(
                DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME
            ),
            (),
        )
        self.assertEqual(
            (
                self.package.contract_digest,
                self.package.semantic_profile_digest,
                self.package.request_schema_digest,
                self.package.response_schema_digest,
            ),
            (
                EXPECTED_CONTRACT_DIGEST,
                EXPECTED_SEMANTIC_PROFILE_DIGEST,
                EXPECTED_REQUEST_SCHEMA_DIGEST,
                EXPECTED_RESPONSE_SCHEMA_DIGEST,
            ),
        )
        self.assertEqual(
            self.package.contract_digest,
            DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_DIGEST,
        )

    def test_package_schemas_are_closed_bounded_structural_supersets(self) -> None:
        request = self.package.request_schema
        response = self.package.response_schema
        self.assertEqual(
            frozenset(request["properties"]["operation"]["enum"]),
            DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_OPERATIONS,
        )
        self.assertEqual(frozenset(request["required"]), {"schema_version", "operation"})
        self.assertIs(request["additionalProperties"], False)
        self.assertEqual(request["properties"]["limit"]["maximum"], 257)
        self.assertEqual(request["properties"]["cursor"]["maxLength"], 4_096)
        self.assertEqual(request["properties"]["document_json"]["maxLength"], 65_536)
        self.assertEqual(
            response["properties"]["records"]["items"],
            response["properties"]["record"],
        )
        self.assertEqual(response["properties"]["records"]["maxItems"], 257)
        self.assertIs(response["additionalProperties"], False)
        trace = response["properties"]["provider_trace"]
        self.assertEqual(
            trace["properties"]["request_schema"]["const"],
            DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_REQUEST_SCHEMA_ID,
        )
        self.assertEqual(
            trace["properties"]["response_schema"]["const"],
            DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_RESPONSE_SCHEMA_ID,
        )

    def test_generic_schema_validation_is_bounded_but_specialized_dispatch_is_deferred(
        self,
    ) -> None:
        request = {
            "schema_version": 1,
            "operation": "query",
            "record_type_id": "example.record.v1",
            "declaration_digest": _digest("a"),
            "limit": 5,
        }
        response = {
            "schema_version": 1,
            "operation": "query",
            "corpus_revision": 3,
            "provider_trace": {
                "provider_id": PROVIDER_ID,
                "provider_plugin_id": PLUGIN_ID,
                "request_schema": DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_REQUEST_SCHEMA_ID,
                "response_schema": DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_RESPONSE_SCHEMA_ID,
            },
            "record_type_id": "example.record.v1",
            "declaration_digest": _digest("a"),
            "records": [],
            "truncated": False,
        }
        validate_capability_contract_instance(
            self.package.request_schema,
            request,
            budget=VALIDATION_BUDGET,
        )
        validate_capability_contract_instance(
            self.package.response_schema,
            response,
            budget=VALIDATION_BUDGET,
        )
        with self.assertRaises(CapabilityContractInstanceValidationError):
            validate_capability_contract_instance(
                self.package.request_schema,
                {**request, "connection": "forged"},
                budget=VALIDATION_BUDGET,
            )
        self.assertNotIn(
            "DomainRecordPluginLocalAuthorityRequest",
            EXACT_FACADE_EXPORTS,
        )

    def test_semantic_profile_commits_authority_permission_failure_and_non_goals(self) -> None:
        document = self.package.semantic_profile_document
        for clause in (
            "sole logical record authority",
            "Core stores no second record truth",
            "content-free and connectionless",
            "default-without-record",
            "exact ScopedPermissionGrant five-tuple",
            "Core never blindly redispatches",
            "outcome_unknown",
            "local_process is exact",
            "no network",
            "declares a contract only",
            "no provider, handler, runtime context, transaction facade",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, document)


if __name__ == "__main__":
    unittest.main()
