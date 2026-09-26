"""Distinct remote attribution; no new grant or generic command admission."""

import unittest
from dataclasses import replace
from uuid import uuid4

from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AgentRunContractValidationError,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    REMOTE_AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
    REMOTE_AGENT_RUN_JOB_METADATA_SCHEMA_ID,
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
    SequentialAgentSessionMetadataValidationError,
    sequential_agent_run_authority_scope,
    sequential_agent_run_job_metadata,
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.governance.remote_channels import RemoteRouteBinding
from tests.contract.tools.agent.test_worker_session_v2 import function_session_binding


class RemoteRunOriginTests(unittest.TestCase):
    def setUp(self):
        self.binding = SequentialAgentRunBinding(function_session_binding())
        self.route = RemoteRouteBinding(
            str(uuid4()),
            2,
            self.binding.payload["host_generation_id"],
            "channel.fixture",
            "sha256:" + "a" * 64,
            "private-account",
            "private-chat",
            "private-participant",
            str(uuid4()),
            "profile-a",
            "revision-a",
        )
        self.initiator = AgentRunInitiator.for_remote_channel(self.route, turn_id=str(uuid4()))

    def test_remote_initiator_cannot_claim_local_operator_or_plugin_authority(self):
        value = self.initiator.payload
        self.assertEqual(self.initiator.actor_id, self.route.actor_id)
        for fields in (
            {"schema_id": "agent.run.initiator.v1"},
            {"kind": "local_operator"},
            {"actor_id": "local.node.operator"},
            {"command_origin": "local.cli"},
            {"authority_mode": "direct_command"},
            {"caller_plugin_id": "channel.fixture"},
        ):
            with self.subTest(fields=fields), self.assertRaises(AgentRunContractValidationError):
                AgentRunInitiator(dict(value) | fields)
        with self.assertRaises(AgentRunContractValidationError):
            AgentRunInitiator.for_local_operator(command_origin="remote.channel")

    def test_scope_and_job_keep_remote_identity_and_exact_binding(self):
        scope = sequential_agent_run_authority_scope(
            initiator=self.initiator,
            binding=self.binding,
            plan_commitment="hmac-sha256:" + "a" * 64,
        )
        self.assertEqual(scope.payload["schema_id"], REMOTE_AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID)
        metadata = sequential_agent_run_job_metadata(
            invocation_id=str(uuid4()),
            initiator=self.initiator,
            binding=self.binding,
            authority_scope=scope,
            delegation_id=str(uuid4()),
            delegation_scope_digest="sha256:" + "b" * 64,
            plan_commitment=scope.payload["plan_commitment"],
        )
        self.assertEqual(metadata["schema_id"], REMOTE_AGENT_RUN_JOB_METADATA_SCHEMA_ID)
        self.assertEqual(metadata["initiator"], self.initiator.payload)
        self.assertEqual(validate_recorded_sequential_agent_run_job_metadata(metadata), metadata)
        with self.assertRaises(SequentialAgentSessionMetadataValidationError):
            SequentialAgentRunAuthorityScope(
                dict(scope.payload)
                | {
                    "schema_id": "agent.run.sequential.authority_scope.v1",
                }
            )
        with self.assertRaises(SequentialAgentSessionMetadataValidationError):
            validate_sequential_agent_run_job_metadata(
                dict(metadata)
                | {
                    "schema_id": "agent.run.sequential.job_metadata.v1",
                }
            )
        with self.assertRaises(SequentialAgentSessionMetadataValidationError):
            sequential_agent_run_authority_scope(
                initiator=AgentRunInitiator.for_remote_channel(
                    replace(self.route, host_generation=str(uuid4())),
                    turn_id=str(uuid4()),
                ),
                binding=self.binding,
                plan_commitment=scope.payload["plan_commitment"],
            )
