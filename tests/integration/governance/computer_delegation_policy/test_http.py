"""Authenticated capability policy lifecycle, canonical revisions, and failure handling."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
from threading import Barrier

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.server.features.governance.computer_delegation_policy import (
    AppComputerDelegationPolicyEndpoint,
)
from branespace.app.services.governance.computer_delegation_policy import (
    ComputerDelegationPolicyConflict,
    inspect_computer_delegation_policy,
    replace_computer_delegation_policy,
)
from branespace.kernel.domain.governance.computer_delegation_policy import (
    MAX_EXACT_INTEGER,
    computer_delegation_policy_from_value,
    computer_delegation_policy_schema,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.support.http.capability_policy import CapabilityPolicyHttpContract
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService
from tests.support.substrate.home import initialized_home

PATH = "/api/v1/computer-delegation-policy"
HEADERS = {"Authorization": "Bearer disposable-policy-authority"}
BASELINE = {
    "maximum_computer_allowance": 16,
    "maximum_delegation_lifetime_seconds": 1800,
}
CUSTOM = {
    "maximum_computer_allowance": 42,
    "maximum_delegation_lifetime_seconds": 7200,
}


class ComputerDelegationPolicyHttpTests(CapabilityPolicyHttpContract, unittest.TestCase):
    path = PATH
    headers = HEADERS
    baseline = BASELINE
    custom = CUSTOM
    unknown_detail = "computer_delegation_policy_outcome_unknown"

    def setUp(self):
        self.home = initialized_home(self.enterContext(TemporaryDirectory()))
        self.selected = self.enterContext(select_core_storage(self.home))
        self.provider = self.selected.conversation_storage()
        self.endpoint = AppComputerDelegationPolicyEndpoint(storage_provider=self.provider)
        self.services = HttpServices(
            status_service=StaticStatusService(
                KernelStatus(
                    checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
                )
            ),
            local_http_command_authority_verifier=FakeAuthorityVerifier(),
            computer_delegation_policy_endpoint=self.endpoint,
        )
        self.client = TestClient(create_asgi_app(services=self.services))
        self.addCleanup(self.client.close)

    def test_policy_schema_is_read_only_and_matches_owner_validation(self):
        self.assert_policy_schema(
            computer_delegation_policy_schema,
            computer_delegation_policy_from_value,
            max_integer=MAX_EXACT_INTEGER,
            field="maximum_computer_allowance",
        )

    def test_concurrent_same_revision_has_one_winner(self):
        barrier = Barrier(2)

        def attempt(allowance):
            barrier.wait()
            try:
                with select_core_storage(self.home) as selected:
                    return replace_computer_delegation_policy(
                        storage_provider=selected.conversation_storage(),
                        expected_revision=None,
                        policy=BASELINE | {"maximum_computer_allowance": allowance},
                        command_origin="local.http",
                    )
            except ComputerDelegationPolicyConflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            a, b = pool.submit(attempt, 2), pool.submit(attempt, 3)
            values = (a.result(), b.result())
        self.assertEqual(sum(value is not None for value in values), 1)
        self.assertEqual(len(self.events()), 1)

    def test_unknown_commit_is_inspectable_and_never_retried(self):
        self.put_with_lost_commit_acknowledgement()
        with select_core_storage(self.home) as selected:
            inspected = inspect_computer_delegation_policy(
                storage_provider=selected.conversation_storage()
            )
        self.assertEqual(inspected.policy.value(), CUSTOM)
        self.assertEqual(self.put(CUSTOM).status_code, 409)
        self.assertEqual(len(self.events()), 1)

    def test_post_commit_projection_failure_stays_unknown(self):
        self.assert_lost_projection(
            "branespace.app.server.features.governance.computer_delegation_policy.endpoint."
            "replace_computer_delegation_policy",
            replace_computer_delegation_policy,
        )
