"""Authenticated capability policy lifecycle, canonical revisions, and failure handling."""

import unittest
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from branespace.app.server.features.governance.agent_run_policy import (
    AppAgentRunPolicyEndpoint,
)
from branespace.app.services.governance.agent_run_policy import (
    inspect_agent_run_policy,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.support.http.capability_policy import CapabilityPolicyHttpContract
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService
from tests.support.substrate.home import initialized_home

PATH = "/api/v1/agent-run-policy"
HEADERS = {"Authorization": "Bearer disposable-policy-authority"}
BASELINE = {
    "maximum_model_rounds": 33,
}
CUSTOM = {
    "maximum_model_rounds": 60,
}


class AgentRunPolicyHttpTests(CapabilityPolicyHttpContract, unittest.TestCase):
    path = PATH
    headers = HEADERS
    baseline = BASELINE
    custom = CUSTOM
    unknown_detail = "agent_run_policy_outcome_unknown"

    def setUp(self):
        self.home = initialized_home(self.enterContext(TemporaryDirectory()))
        self.endpoint = AppAgentRunPolicyEndpoint(app_home=self.home)
        self.addCleanup(self.endpoint.close)
        self.services = HttpServices(
            status_service=StaticStatusService(
                KernelStatus(
                    checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
                )
            ),
            local_http_command_authority_verifier=FakeAuthorityVerifier(),
            agent_run_policy_endpoint=self.endpoint,
        )
        self.client = TestClient(create_asgi_app(services=self.services))
        self.addCleanup(self.client.close)

    def test_unknown_commit_is_inspectable_and_never_retried(self):
        self.put_with_lost_commit_acknowledgement()
        inspected = inspect_agent_run_policy(home=self.home)
        self.assertEqual(inspected.policy.value(), CUSTOM)
        self.assertEqual(self.put(CUSTOM).status_code, 409)
        self.assertEqual(len(self.events()), 1)
