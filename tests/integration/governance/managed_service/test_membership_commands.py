"""Actual CLI policy/transactions; bootstrap selection is the only fixture seam."""

import io
import json
import os
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from unittest.mock import patch

from branespace.app.cli.main import main
from branespace.app.runtime.managed_service.composition import ManagedOperatorComposition
from branespace.app.runtime.managed_service.configuration import ManagedIssuerPolicy
from branespace.kernel.domain.governance.managed_identity import ExternalIdentityKey
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
)
from tests.integration.substrate.runtime import test_managed_namespace as native


class MembershipCommandContract:
    fixture_type = None

    def setUp(self):
        self.fixture = self.fixture_type()
        self.fixture.addCleanup = self.addCleanup
        self.fixture.setUp()
        self.service = self.fixture.namespace.start_service()
        self.addCleanup(self.service.close)
        self.policy = ManagedIssuerPolicy(
            context_id="company",
            issuer="https://id.example.test",
            discovery_url="https://id.example.test/.well-known/openid-configuration",
            client_id="branespace-native",
            redirect_uri="http://127.0.0.1:49152/callback",
            signing_algorithm="ES256",
            resource="https://core.example.test/api",
        )
        self.lost_response = None
        self.drain_before_writer = False

    @contextmanager
    def selected_operator(self, **_options):
        operator = self.fixture.namespace.operator_admission()
        real_admission = operator.admission

        @contextmanager
        def admission(session):
            with real_admission(session):
                if self.drain_before_writer:
                    self.fixture.namespace.drain()
                yield

        operator.admission = admission
        try:
            yield ManagedOperatorComposition(
                self.fixture.operator_provider, operator, "https://core.example.test", self.policy
            )
            if self.lost_response is not None:
                raise self.lost_response("synthetic unconfirmed transaction custody")
        finally:
            operator.close()

    def command(self, action, *options, expected=0):
        output, error = io.StringIO(), io.StringIO()
        with (
            patch(
                "branespace.app.runtime.managed_service.composition.open_managed_operator",
                self.selected_operator,
            ),
            redirect_stdout(output),
            redirect_stderr(error),
        ):
            result = main(
                [
                    "managed-service",
                    "identity",
                    action,
                    "--configuration",
                    "/private/tmp/fixture-service.json",
                    "--subject",
                    "CaseSensitiveSubject",
                    *options,
                ]
            )
        self.assertEqual(result, expected, error.getvalue())
        if expected:
            self.assertEqual(output.getvalue(), "")
            return error.getvalue()
        self.assertEqual(error.getvalue(), "")
        return json.loads(output.getvalue())

    def test_captain_changes_membership_beside_service_without_changing_generation(self):
        initial = self.command("provision")
        self.assertEqual(self.command("inspect"), initial)
        revoked = self.command("revoke", "--expected-revision", "1")
        self.assertEqual((revoked["state"], revoked["revision"]), ("revoked", 2))
        active = self.command("activate", "--expected-revision", "2")
        self.assertEqual((active["state"], active["revision"]), ("active", 3))
        self.assertEqual(active["principal_id"], initial["principal_id"])
        self.assertEqual(active["private_space_id"], initial["private_space_id"])
        self.assertEqual(self.fixture.namespace.inspect()[0], self.service.stamp)
        with (
            self.fixture.operator_provider.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            member = session.managed_identities.get_binding(
                ExternalIdentityKey(
                    self.policy.context_id, self.policy.issuer, "CaseSensitiveSubject"
                )
            )
            self.assertEqual(member.principal_scope.principal_id, initial["principal_id"])

    def test_drain_after_early_permit_denies_before_membership_change(self):
        self.drain_before_writer = True
        self.command("provision", expected=1)
        with (
            self.fixture.operator_provider.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertIsNone(
                session.managed_identities.get_binding(
                    ExternalIdentityKey(
                        self.policy.context_id, self.policy.issuer, "CaseSensitiveSubject"
                    )
                )
            )

    def test_uncertain_commit_and_rollback_never_claim_failed_or_repeat_mutation(self):
        for failure in (
            TransactionCommitOutcomeUnknownError,
            TransactionRollbackOutcomeUnknownError,
        ):
            self.lost_response = failure
            message = self.command("provision", expected=1)
            self.assertIn("outcome is unconfirmed", message)
            self.assertNotIn("failed", message)
            self.lost_response = None
            self.assertEqual(self.command("inspect")["revision"], 1)


class SQLiteMembershipCommandTests(MembershipCommandContract, unittest.TestCase):
    fixture_type = native.SQLiteManagedNamespaceTests


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLMembershipCommandTests(MembershipCommandContract, unittest.TestCase):
    fixture_type = native.PostgreSQLManagedNamespaceTests
