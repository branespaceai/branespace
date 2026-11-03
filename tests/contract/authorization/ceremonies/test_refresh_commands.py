"""Closed refresh command values and deterministic reservation construction."""

import unittest
from dataclasses import FrozenInstanceError, replace
from types import SimpleNamespace

from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChangeCursor
from branespace.kernel.domain.external_authorizations.effects import (
    ExternalCustodyState,
    ExternalEffectState,
)
from branespace.kernel.domain.external_authorizations.operations import (
    ExternalAuthorizationLease,
    ExternalAuthorizationOperationState,
    ExternalAuthorizationState,
)
from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_AUTHORIZATION_PROFILE_ID,
    OAUTH_CODE_EXCHANGE,
    OAUTH_STEWARD_PLUGIN_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.ceremony_approvals import (
    OAuthCeremonyApproval,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.ceremony_effects import (
    PENDING_SCHEMA_ID,
    OAuthCeremonyEffect,
    OAuthPendingAttempt,
    authorization_parameters_digest,
    ceremony_operation_seal,
    ceremony_scope,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
    _PARENTS,
    BINDING_SCHEMA_ID,
    BUNDLE_METADATA_SCHEMA_ID,
    POINTER_SCHEMA_ID,
    OAuthCredentialBundleMetadata,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
    OAuthRefreshEffect,
    OAuthRefreshValidation,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh_commands import (
    DispatchRefresh,
    PublishRefreshCandidate,
    ReadRefreshCurrent,
    RecordRefreshCustody,
    ReserveRefresh,
    TraceRefresh,
    ValidateRefreshCandidate,
    build_refresh_reservation,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.metadata_effects import (
    INVOCATION_SCHEMA_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
    OAuthMetadataEffectSnapshot,
    trace_record,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OAuthOperationSnapshot,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.operations import (
    OAuthAuthorizationOperation,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    value_digest,
)

from .test_ceremony_records import CONNECTION_ID, DIGEST, EPOCH, OTHER, operation_payload, uid
from .test_ceremony_scope_history import ceremony_payload


def reservation_inputs():
    approval = OAuthCeremonyApproval(ceremony_payload(current=True))
    for successor in ("approved", "consumed"):
        approval = approval.transition(expected=approval, successor=successor)
    operation = OAuthOperationSnapshot(
        OAuthAuthorizationOperation(operation_payload()),
        ExternalAuthorizationOperationState("authorize", "exchanging", 6),
    )
    o, a, p = operation.record.payload, approval.payload, approval.payload["parents"]
    pending_value = {
        "schema_id": PENDING_SCHEMA_ID,
        "schema_version": 1,
        **{key: o[key] for key in ("operation_id", "authorization_id", "lease_generation")},
        "generation": 1,
        "bundle_revision": 1,
        "approval_id": a["approval_id"],
        "approval_record_digest": approval.digest,
        **{
            key: p[key]
            for key in (
                "network_binding_digest",
                "resource_indicator_digest",
                "resource_endpoint_binding_digest",
            )
        },
        "state_digest": DIGEST,
        "pkce_challenge_digest": DIGEST,
        "issued_at_epoch_ms": EPOCH + 2000,
        "deadline_epoch_ms": EPOCH + 60000,
    }
    pending_value["authorization_parameters_digest"] = authorization_parameters_digest(
        pending_value
    )
    pending = OAuthPendingAttempt(pending_value)
    scope = ceremony_scope(
        kind="code_exchange", operation=operation, approval=approval, pending=pending
    )
    package = OAUTH_CODE_EXCHANGE
    effect = {
        "schema_id": INVOCATION_SCHEMA_ID,
        "schema_version": 1,
        "effect_id": uid(50),
        **{key: o[key] for key in ("operation_id", "authorization_id", "lease_generation")},
        "operation_revision": 6,
        "deadline_epoch_ms": EPOCH + 60000,
        "initiator": {
            "schema_id": "connection.authorization.oauth.initiator.v1",
            "actor_id": "local.node.operator",
            "origin": "local.cli",
        },
        "capability_name": package.capability_name,
        "provider_id": package.provider_id,
        "provider_plugin_id": OAUTH_STEWARD_PLUGIN_ID,
        "contract_steward_plugin_id": OAUTH_STEWARD_PLUGIN_ID,
        "contract_id": package.contract_id,
        "contract_digest": package.contract_digest,
        "risk_class": package.risk_class,
        "activated_manifest_digest": DIGEST,
        "runtime_artifact_revision": DIGEST,
        "authority_scope_schema_id": "connection.authorization.oauth.code_exchange.scope.v1",
        "authority_scope": scope,
        "authority_scope_digest": scoped_authority_scope_digest(scope),
        "operation_seal_schema_id": "connection.authorization.oauth.code_exchange.operation_seal.v1",
        "nonce": "c" * 64,
    }
    effect["operation_seal_digest"] = ceremony_operation_seal(effect)
    effect = OAuthMetadataEffectSnapshot(
        OAuthCeremonyEffect(effect),
        ExternalEffectState(),
        pending=pending,
    )
    metadata = OAuthCredentialBundleMetadata(
        {
            "schema_id": BUNDLE_METADATA_SCHEMA_ID,
            "schema_version": 1,
            "authorization_id": uid(2),
            "operation_id": uid(1),
            "generation": 1,
            "bundle_revision": 1,
            "resource_indicator_digest": p["resource_indicator_digest"],
            "granted_scopes": ["offline_access", "read"],
            "refresh_available": True,
            "issued_at_epoch_ms": EPOCH - 100000,
            "expires_at_epoch_ms": EPOCH + 110000,
        }
    )
    binding = {
        "schema_id": BINDING_SCHEMA_ID,
        "schema_version": 1,
        "authorization_id": uid(2),
        "generation": 1,
        "connection_id": CONNECTION_ID,
        "authorization_profile_id": OAUTH_AUTHORIZATION_PROFILE_ID,
        "protected_resource": p["registration_record"]["protected_resource"],
        "issuer": p["registration_record"]["issuer"],
        "principal_digest": None,
        "granted_scopes": ["offline_access", "read"],
        "parent_bindings": {key: p.get(key, DIGEST) for key in _PARENTS},
        "ceremony_approval_digest": approval.digest,
    }
    pointer = {
        "schema_id": POINTER_SCHEMA_ID,
        "schema_version": 1,
        "authorization_id": uid(2),
        "generation": 1,
        "bundle_revision": 1,
        "candidate_metadata_digest": metadata.digest,
        "binding_digest": value_digest(BINDING_SCHEMA_ID, binding),
        "validation_fact_digest": DIGEST,
    }
    request = ReserveRefresh(
        uid(100),
        uid(101),
        "a" * 64,
        OTHER,
        EPOCH + 3000,
        EPOCH + 60000,
        value_digest(POINTER_SCHEMA_ID, pointer),
    )
    return request, dict(
        lifecycle=ExternalAuthorizationState("ready", 2),
        lease=ExternalAuthorizationLease(1),
        binding=binding,
        pointer=pointer,
        metadata=metadata,
        approval=approval,
        ceremony_operation=operation,
        ceremony_effect=effect,
        grant_event_revision=50,
        activated_manifest_digest=DIGEST,
        runtime_artifact_revision=DIGEST,
    )


class RefreshCommandTests(unittest.TestCase):
    def setUp(self):
        self.request, self.inputs = reservation_inputs()
        self.reserved = build_refresh_reservation(self.request, **self.inputs)

    def test_pure_reservation_keeps_exact_scope_and_caps_only_its_new_deadline(self):
        actual = self.reserved
        self.assertEqual(actual, build_refresh_reservation(self.request, **self.inputs))
        self.assertEqual(actual.operation.payload["deadline_epoch_ms"], EPOCH + 33000)
        self.assertEqual(actual.operation.payload["lease_generation"], 2)
        self.assertEqual(actual.invocation.payload["credential_revision"], 1)
        self.assertEqual(actual.invocation.payload["grant_event_revision"], 50)
        self.assertEqual(
            actual.invocation.payload["credential_pointer_digest"],
            self.request.expected_pointer_digest,
        )
        self.assertEqual(actual.approval, self.inputs["approval"])
        self.assertEqual(actual.ceremony_operation, self.inputs["ceremony_operation"])
        self.assertEqual(self.inputs["lease"], ExternalAuthorizationLease(1))
        with self.assertRaises(FrozenInstanceError):
            self.request.nonce = "b" * 64
        with self.assertRaises(TypeError):
            actual.invocation.payload["credential_revision"] = 2

    def test_fresh_credential_returns_no_reservation_without_refresh_authority(self):
        metadata = OAuthCredentialBundleMetadata(
            {
                **self.inputs["metadata"].payload,
                "expires_at_epoch_ms": EPOCH + 1000000,
                "refresh_available": False,
            }
        )
        pointer = {**self.inputs["pointer"], "candidate_metadata_digest": metadata.digest}
        request = replace(
            self.request, expected_pointer_digest=value_digest(POINTER_SCHEMA_ID, pointer)
        )
        self.assertIsNone(
            build_refresh_reservation(
                request,
                **{
                    **self.inputs,
                    "metadata": metadata,
                    "pointer": pointer,
                    "approval": None,
                    "ceremony_operation": None,
                    "ceremony_effect": None,
                    "grant_event_revision": None,
                    "activated_manifest_digest": None,
                    "runtime_artifact_revision": None,
                },
            )
        )

    def test_reservation_rejects_changed_pointer_binding_identity_or_lease(self):
        cases = [
            (replace(self.request, expected_pointer_digest=OTHER), self.inputs),
            (self.request, {**self.inputs, "lease": ExternalAuthorizationLease()}),
            (self.request, {**self.inputs, "runtime_artifact_revision": OTHER}),
        ]
        for field, value in (("authorization_id", uid(999)), ("generation", 2)):
            binding = {**self.inputs["binding"], field: value}
            pointer = {
                **self.inputs["pointer"],
                "binding_digest": value_digest(BINDING_SCHEMA_ID, binding),
            }
            request = replace(
                self.request, expected_pointer_digest=value_digest(POINTER_SCHEMA_ID, pointer)
            )
            cases.append((request, {**self.inputs, "binding": binding, "pointer": pointer}))
        for request, inputs in cases:
            with self.subTest(inputs=tuple(inputs)), self.assertRaises(ValueError):
                build_refresh_reservation(request, **inputs)

    def test_reservation_rejects_inexact_scalars_and_noncanonical_coordinates(self):
        class Number(int):
            pass

        for field, value in (
            ("now_epoch_ms", True),
            ("now_epoch_ms", 1.5),
            ("now_epoch_ms", Number(EPOCH)),
            ("dependent_deadline_epoch_ms", EPOCH),
            ("dependent_deadline_epoch_ms", 2**63),
            ("nonce", "A" * 64),
            ("nonce", "a" * 65),
            ("operation_id", "invalid"),
            ("effect_id", self.request.operation_id),
            ("owner_digest", "sha256:" + "F" * 64),
        ):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                replace(self.request, **{field: value})

    def test_effect_requests_are_exact_stage_and_operation_bound(self):
        operation, invocation = self.reserved.operation, self.reserved.invocation
        reserved = OAuthMetadataEffectSnapshot(invocation, ExternalEffectState())
        dispatched = OAuthMetadataEffectSnapshot(invocation, ExternalEffectState("dispatched", 2))
        DispatchRefresh(operation, invocation, reserved)
        TraceRefresh(operation, invocation, dispatched, DIGEST)
        RecordRefreshCustody(operation, invocation, DIGEST)
        with self.assertRaises(ValueError):
            DispatchRefresh(operation, invocation, dispatched)
        with self.assertRaises(ValueError):
            TraceRefresh(operation, invocation, reserved, DIGEST)
        other = OAuthAuthorizationOperation({**operation.payload, "operation_id": uid(999)})
        with self.assertRaises(ValueError):
            DispatchRefresh(other, invocation, reserved)

        class Effect(OAuthRefreshEffect):
            pass

        with self.assertRaises(ValueError):
            RecordRefreshCustody(operation, Effect(invocation.payload), DIGEST)

    def test_candidate_requests_bind_metadata_and_validation_to_exact_attempt(self):
        operation, invocation = self.reserved.operation, self.reserved.invocation
        metadata = OAuthCredentialBundleMetadata(
            {
                **self.inputs["metadata"].payload,
                "operation_id": operation.payload["operation_id"],
                "bundle_revision": 2,
                "issued_at_epoch_ms": EPOCH + 3100,
                "expires_at_epoch_ms": EPOCH + 1000000,
            }
        )
        ValidateRefreshCandidate(operation, invocation, metadata, DIGEST)
        effect = OAuthMetadataEffectSnapshot(invocation, ExternalEffectState("dispatched", 2))
        effect = replace(
            effect,
            state=ExternalEffectState("traced", 3),
            trace=trace_record(effect, result_commitment_digest=DIGEST),
        )
        validation = OAuthRefreshValidation.from_parents(
            candidate=metadata,
            operation=OAuthOperationSnapshot(
                operation, ExternalAuthorizationOperationState("refresh", "refreshing", 2)
            ),
            approval=self.inputs["approval"],
            effect=effect,
            custody=SimpleNamespace(
                record={
                    "authorization_id": operation.payload["authorization_id"],
                    "operation_id": operation.payload["operation_id"],
                    "generation": 1,
                    "bundle_kind": "credential",
                    "bundle_revision": 2,
                },
                state=ExternalCustodyState("written", 2),
            ),
            authorization_revision=3,
            observed_at_epoch_ms=EPOCH + 4000,
            credential_revision=1,
            binding=self.inputs["binding"],
            pointer=self.inputs["pointer"],
        )
        PublishRefreshCandidate(operation, invocation, metadata, DIGEST, validation)
        changed = OAuthCredentialBundleMetadata(
            {**metadata.payload, "expires_at_epoch_ms": EPOCH + 999999}
        )
        with self.assertRaises(ValueError):
            PublishRefreshCandidate(operation, invocation, changed, DIGEST, validation)
        with self.assertRaises(ValueError):
            ValidateRefreshCandidate(operation, invocation, self.inputs["metadata"], DIGEST)

    def test_read_selection_rejects_executable_values_without_invoking_them(self):
        called = []

        class Text(str):
            def strip(self):
                called.append("strip")
                return super().strip()

            def __hash__(self):
                called.append("hash")
                return super().__hash__()

        for kwargs in (
            {"connection_id": Text(CONNECTION_ID)},
            {"plugin_ids": (Text("ai.fixture.provider"),)},
        ):
            with self.assertRaises(ValueError):
                ReadRefreshCurrent(
                    **{
                        "connection_id": CONNECTION_ID,
                        "profile_id": OAUTH_AUTHORIZATION_PROFILE_ID,
                        **kwargs,
                    }
                )
        self.assertEqual(called, [])

    def test_read_selection_normalizes_plugins_and_rejects_incomplete_or_foreign_pairs(self):
        request = ReadRefreshCurrent(
            CONNECTION_ID,
            OAUTH_AUTHORIZATION_PROFILE_ID,
            plugin_ids=("ai.fixture.b", "ai.fixture.a", "ai.fixture.b"),
        )
        self.assertEqual(request.plugin_ids, ("ai.fixture.a", "ai.fixture.b"))
        operation, invocation = self.reserved.operation, self.reserved.invocation
        expected = OAuthMetadataEffectSnapshot(invocation, ExternalEffectState())
        read = replace(
            request,
            operation_id=operation.payload["operation_id"],
            expected_operation=operation,
            expected_effect=expected,
        )
        for change in (
            {"expected_effect": None},
            {"expected_operation": None},
            {"connection_id": "conn_" + "f" * 32},
            {"planned_operation_id": uid(500)},
            {"planned_operation_id": uid(500), "planned_effect_id": uid(501)},
        ):
            with self.subTest(change=tuple(change)), self.assertRaises(ValueError):
                replace(read, **change)

    def test_read_selection_validates_cursor_leaves_and_empty_prefix(self):
        cursor = ProfilePreparationChangeCursor(uid(800), uid(801), 0, None, None, None)
        request = ReadRefreshCurrent(
            CONNECTION_ID, OAUTH_AUTHORIZATION_PROFILE_ID, runtime_cursor=cursor
        )
        for change in (
            {"sequence": True},
            {"event_id": uid(802)},
            {"sequence": 1},
            {"store_id": object()},
            {
                "sequence": 1,
                "event_id": uid(802),
                "event_type": object(),
                "event_source": "fixture",
            },
        ):
            with self.subTest(change=tuple(change)), self.assertRaises(ValueError):
                replace(request, runtime_cursor=replace(cursor, **change))
