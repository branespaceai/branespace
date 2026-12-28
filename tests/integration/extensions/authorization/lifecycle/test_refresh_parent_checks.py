"""Refresh admission and publication replay preserve exact parents and fresh authority."""

import unittest
from contextlib import closing, contextmanager
from dataclasses import replace
from types import MappingProxyType
from unittest.mock import patch

from branespace.app.services.governance.authorizations.custody.credentials import (
    OAuthCredentialVault,
)
from branespace.data_layer.common.authorization_journal.ceremony.commands.metadata_effects import (
    AuthorizationMetadataEffectStore,
)
from branespace.data_layer.common.authorization_journal.ceremony.history.dependencies import (
    HistoryDependencies,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection import publications
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.governance.authorizations import ceremony_read_memo
from branespace.data_layer.sqlite.governance.authorizations import refresh as refresh_records
from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
    SQLiteAuthorizationCeremonyStore,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray, freeze_json_like
from branespace.kernel.services.connections.oauth._authorization.credentials import (
    OAuthCredentialValidation,
)
from branespace.kernel.services.connections.oauth._authorization.refresh import (
    OAuthRefreshValidation,
    maintenance_scope,
    refresh_grant_key,
)
from branespace.kernel.services.connections.oauth._authorization.refresh_environment import (
    OAuthRefreshEnvironment,
)
from tests.integration.extensions.authorization.discovery import test_discovery_attempt as scenario

from . import test_refresh as fixture


class OAuthRefreshParentCheckTests(scenario.OAuthDiscoveryScenario, unittest.TestCase):
    initial = fixture.OAuthRefreshTests.initial
    refresh = fixture.OAuthRefreshTests.refresh

    def test_each_refresh_admission_checks_recipient_before_and_after_policy_once(self):
        previous, vault = self.initial()
        original_admit = AuthorizationMetadataEffectStore._admit
        original_recipient = SQLiteAuthorizationCeremonyStore.require_recipient_current
        original_policy = OAuthRefreshEnvironment.require_policy
        active = []
        admissions = []

        def recipient(journal, binding_digest):
            if active:
                self.assertTrue(journal._db.in_transaction)
                active[-1].append("recipient")
            return original_recipient(journal, binding_digest)

        def policy(attempt):
            if active:
                active[-1].append("policy")
            return original_policy(attempt)

        def admit(effects, *args):
            checks = []
            active.append(checks)
            try:
                return original_admit(effects, *args)
            finally:
                admissions.append(active.pop())

        with (
            patch.object(AuthorizationMetadataEffectStore, "_admit", admit),
            patch.object(SQLiteAuthorizationCeremonyStore, "require_recipient_current", recipient),
            patch.object(OAuthRefreshEnvironment, "require_policy", policy),
            self.network(
                (
                    {
                        "access_token": "refreshed.parent.fixture",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                    },
                )
            ),
        ):
            result = self.refresh(previous, vault)
        self.assertEqual(result.lifecycle.state, "ready")
        self.assertEqual(result.operations[-1].state.outcome, "succeeded")
        self.assertEqual(result.binding, previous.binding)
        self.assertEqual(result.pointer["bundle_revision"], previous.pointer["bundle_revision"] + 1)
        self.assertEqual(len(self.sockets), 1)
        self.assertGreater(len(admissions), 1)
        self.assertEqual(admissions, [["recipient", "policy", "recipient"]] * len(admissions))

    def test_dispatch_policy_denial_is_rejected_before_network_dispatch(self):
        previous, vault = self.initial()
        authority = maintenance_scope(binding=previous.binding, approval=previous.approvals[-1])
        grant_key = refresh_grant_key(authority)
        original_admit = AuthorizationMetadataEffectStore._admit
        original_policy = OAuthRefreshEnvironment.require_policy
        active = []
        denied = []

        def admit(effects, scope, *args):
            active.append((effects._journal, scope))
            try:
                return original_admit(effects, scope, *args)
            finally:
                active.pop()

        def policy(attempt):
            original_policy(attempt)
            if active and not denied:
                # The fixed owner evaluates inert policy, not an extensible
                # database callback. Revocation and substituted callbacks have
                # separate SelectedRefreshContract adversarial cases.
                denied.append(True)
                raise ValueError("fixture policy denied refresh")

        with (
            patch.object(AuthorizationMetadataEffectStore, "_admit", admit),
            patch.object(OAuthRefreshEnvironment, "require_policy", policy),
            patch("socket.getaddrinfo", side_effect=AssertionError("denied DNS")) as dns,
        ):
            result = self.refresh(previous, vault)
        self.assertEqual(denied, [True])
        dns.assert_not_called()
        self.assertEqual(result.pointer, previous.pointer)
        self.assertEqual(result.lifecycle.state, "ready")
        self.assertEqual(result.operations[-1].state.outcome, "no_effect")
        self.assertFalse(result.effects[-1].state.dispatched)
        self.assertIsNone(result.lease.operation_id)
        with closing(connect_existing_database(database_path(self.home))) as database:
            grant, _ = SQLiteScopedPermissionGrantStore(database).get_current_with_event_revision(
                **grant_key
            )
        self.assertEqual(grant.status.value, "active")


@contextmanager
def changed_attribute(target, name, value):
    previous = getattr(target, name)
    object.__setattr__(target, name, value)
    try:
        yield
    finally:
        object.__setattr__(target, name, previous)


class OAuthPublicationParentProofTests(scenario.OAuthDiscoveryScenario, unittest.TestCase):
    initial = fixture.OAuthRefreshTests.initial
    refresh = fixture.OAuthRefreshTests.refresh

    def publication_inputs(self):
        previous, vault = self.initial()
        with self.network(
            (
                {
                    "access_token": "publication.proof.fixture",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                },
            )
        ):
            expected = self.refresh(previous, vault)
        captured, checked, grants = {}, [], []
        original_apply = publications.CredentialPublicationReplay.apply
        original_grant = HistoryDependencies._require_refresh_grant
        active = []

        def apply(replay, event, **kwargs):
            active.append((event.event_type, event.sequence))
            try:
                captured[(kwargs["operation"].state.kind, event.event_type)] = (
                    event,
                    kwargs,
                    replay.binding,
                    replay.pointer,
                    replay.binding_revision,
                    replay.pointer_revision,
                )
                return original_apply(replay, event, **kwargs)
            finally:
                active.pop()

        def require(getter):
            def check(validation, **parents):
                checked.append(type(validation))
                return getter(validation, **parents)

            return check

        def grant(*args, **kwargs):
            if active:
                kind, sequence = active[-1]
                grants.append((kind, sequence, kwargs["before_sequence"]))
            return original_grant(*args, **kwargs)

        ceremony_read_memo._memo.clear()
        with (
            patch.object(publications.CredentialPublicationReplay, "apply", apply),
            patch.object(
                OAuthCredentialValidation,
                "require_parents",
                require(OAuthCredentialValidation.require_parents),
            ),
            patch.object(
                OAuthRefreshValidation,
                "require_parents",
                require(OAuthRefreshValidation.require_parents),
            ),
            patch.object(HistoryDependencies, "_require_refresh_grant", grant),
            patch("socket.getaddrinfo", side_effect=AssertionError("Replay attempted DNS")),
            patch.object(
                OAuthCredentialVault,
                "read_candidate",
                side_effect=AssertionError("Replay read token"),
            ),
        ):
            fixture.OAuthRefreshTests.assert_durable_current(self, expected, history=self.inspect())
        self.assertEqual(checked, [OAuthCredentialValidation, OAuthRefreshValidation])
        kinds = (publications.CANDIDATE_VALIDATED, publications.POINTER_PUBLISHED)
        self.assertEqual([kind for kind, _, _ in grants], list(kinds))
        for kind, sequence, cutoff in grants:
            self.assertEqual(cutoff, sequence, kind)
        return captured

    def test_replay_reuses_exact_parents_and_rejects_changed_contents_or_heads(self):
        captured = self.publication_inputs()
        for kind, validation_type in (
            ("authorize", OAuthCredentialValidation),
            ("refresh", OAuthRefreshValidation),
        ):
            event, kwargs, binding, pointer, _, _ = captured[
                (kind, publications.CANDIDATE_VALIDATED)
            ]
            validation = validation_type(event.payload["validation_fact"])
            parents = publications.candidate_parents(
                **{
                    key: kwargs[key]
                    for key in ("operation", "approval", "effects", "custody", "lifecycle")
                },
                binding=binding,
                pointer=pointer,
            )
            operation, approval = parents["operation"], parents["approval"]
            effect, custody = parents["effect"], parents["custody"]
            corrupt = "sha256:" + "f" * 64
            changes = [
                (
                    "operation record",
                    operation.record,
                    "payload",
                    freeze_json_like(
                        dict(operation.record.payload, request_commitment_digest=corrupt)
                    ),
                ),
                (
                    "operation state",
                    operation,
                    "state",
                    replace(operation.state, revision=operation.state.revision + 1),
                ),
                (
                    "approval payload",
                    approval,
                    "payload",
                    freeze_json_like(dict(approval.payload, state="revoked")),
                ),
                (
                    "effect record",
                    effect.record,
                    "payload",
                    freeze_json_like(
                        dict(
                            effect.record.payload,
                            operation_revision=effect.record.payload["operation_revision"] + 1,
                        )
                    ),
                ),
                ("effect state", effect.state, "stage", "dispatched"),
                (
                    "effect trace",
                    effect,
                    "trace",
                    freeze_json_like(dict(effect.trace, terminal_state="failed")),
                ),
                (
                    "custody record",
                    custody,
                    "record",
                    freeze_json_like(
                        dict(custody.record, bundle_revision=custody.record["bundle_revision"] + 1)
                    ),
                ),
                ("custody state", custody.state, "status", "quarantined"),
                (
                    "candidate nested array",
                    validation.payload["candidate_metadata"]["granted_scopes"],
                    "_values",
                    ("changed.scope",),
                ),
                (
                    "approval nested array",
                    approval.payload["parents"]["requested_scopes"],
                    "_values",
                    ("changed.scope",),
                ),
            ]
            if kind == "refresh":
                changes += [
                    (
                        "binding nested array",
                        parents["binding"]["granted_scopes"],
                        "_values",
                        ("changed.scope",),
                    ),
                ]
            else:
                changes += [
                    (
                        "pending payload",
                        effect.pending,
                        "payload",
                        freeze_json_like(
                            dict(effect.pending.payload, request_commitment_digest=corrupt)
                        ),
                    ),
                ]
            for name, target, attribute, value in changes:
                with self.subTest(kind=kind, changed=name):
                    replay = publications.CredentialPublicationReplay(None)
                    original = validation_type.require_parents
                    with patch.object(
                        validation_type, "require_parents", autospec=True, side_effect=original
                    ) as check:
                        replay._require_validation_parents(validation, parents, initial=True)
                        replay._require_validation_parents(validation, parents)
                        self.assertEqual(check.call_count, 1)
                        with (
                            changed_attribute(target, attribute, value),
                            self.assertRaises(ValueError),
                        ):
                            replay._require_validation_parents(validation, parents)
                        self.assertEqual(check.call_count, 2)
                        replay._require_validation_parents(validation, parents)
                        self.assertEqual(check.call_count, 3)
            replacements = {
                "authorization_revision": parents["authorization_revision"] + 1,
                "credential_revision": parents["credential_revision"] + 1,
            }
            if kind == "refresh":
                replacements["pointer"] = freeze_json_like(
                    dict(pointer, bundle_revision=pointer["bundle_revision"] + 1)
                )
                replacements["binding"] = freeze_json_like(
                    dict(binding, generation=binding["generation"] + 1)
                )
            for name, value in replacements.items():
                with self.subTest(kind=kind, replaced=name):
                    replay = publications.CredentialPublicationReplay(None)
                    replay._require_validation_parents(validation, parents, initial=True)
                    with self.assertRaises(ValueError):
                        replay._require_validation_parents(
                            validation, dict(parents, **{name: value})
                        )

    def test_publication_still_requires_fresh_grant_and_unique_current_parents(self):
        captured = self.publication_inputs()
        candidate, kwargs, binding, pointer, binding_revision, pointer_revision = captured[
            ("refresh", publications.CANDIDATE_VALIDATED)
        ]
        publication, next_kwargs, *_ = captured[("refresh", publications.POINTER_PUBLISHED)]
        with closing(connect_existing_database(database_path(self.home))) as database:

            def prepared():
                replay = publications.CredentialPublicationReplay(
                    lambda **kwargs: refresh_records.require_refresh_grant(database, **kwargs)
                )
                replay.binding, replay.pointer = binding, pointer
                replay.binding_revision, replay.pointer_revision = (
                    binding_revision,
                    pointer_revision,
                )
                replay.apply(candidate, **kwargs)
                return replay

            replay = prepared()
            with patch.object(
                refresh_records, "require_refresh_grant", side_effect=ValueError("revoked")
            ) as grant:
                with self.assertRaises(ValueError):
                    replay.apply(publication, **next_kwargs)
                grant.assert_called_once()
            self.assertEqual(replay.pointer, pointer)
            for key in ("effects", "custody"):
                with (
                    self.subTest(duplicate=key),
                    self.assertRaises(publications.AuthorizationPublicationConflict),
                ):
                    prepared().apply(
                        publication, **dict(next_kwargs, **{key: next_kwargs[key] * 2})
                    )
            replay = prepared()
            replay.apply(publication, **next_kwargs)
            self.assertEqual(replay.pointer, publication.payload["pointer_record"])


class PublicationWitnessShapeTests(unittest.TestCase):
    def test_witness_is_detached_typed_and_falls_back_for_unsupported_or_unbounded_inputs(self):
        witness = publications._parent_proof_witness
        array = FrozenJsonArray(iter([1]))
        original = {"nested": MappingProxyType({"array": array})}
        snapshot = witness(None, original)
        array._values = (2,)
        self.assertNotEqual(snapshot, witness(None, original))
        self.assertNotEqual(witness(None, {"value": 1}), witness(None, {"value": True}))
        cycle = []
        cycle.append(cycle)
        for value in (object(), cycle, [None] * 65537, "a" * 1048577, 1 << 100000):
            self.assertIsNone(witness(None, {"value": value}))

        class CallbackDictionary(dict):
            def items(self):
                raise AssertionError("Unsupported container callback was invoked")

        self.assertIsNone(witness(None, CallbackDictionary()))

        class Validation:
            def __init__(self):
                self.calls = []

            def require_parents(self, **parents):
                self.calls.append(parents)

        validation = Validation()
        replay = publications.CredentialPublicationReplay(None)
        for _ in range(2):
            replay._require_validation_parents(validation, {"unchanged": True})
        self.assertEqual(validation.calls, [{"unchanged": True}] * 2)
