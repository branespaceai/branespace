from __future__ import annotations

import unittest

from branespace.kernel.domain.agents.construction import (
    sequential_response_construction as contract,
)


class SequentialResponseConstructionDomainTests(unittest.TestCase):
    def test_fixed_identities_and_package_digests_are_exact(self) -> None:
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_EXPLICIT_PROFILE_ID,
            "agent.run.sequential.response_construction.explicit.v1",
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_SOURCE_ADAPTER_ID,
            "agent.run.sequential.response_source.v1",
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PORT_ID,
            "agent.run.sequential.response.before_disclosure.v1",
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_SUBJECT_SCHEMA_ID,
            "agent.run.sequential.public_text_subject.v1",
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_GATE_ID,
            "agent.run.sequential.public_response_gate.v1",
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
            "agent.run.sequential.public_response_disclosure.v1",
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_CLI_SINK_ADAPTER_ID,
            "agent.run.sequential.public_response_sink.local_cli.v1",
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_HTTP_SINK_ADAPTER_ID,
            "agent.run.sequential.public_response_sink.local_http.v1",
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_SEMANTIC_PROFILE_DIGEST,
            "sha256:422c56f5c3ca02a73402e67435112f0375b45a6747bec52e51b2c3abfd1ffcde",
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_REQUEST_SCHEMA_DIGEST,
            "sha256:750f2b313471a0c8eb28576af2e55e73e49230c7d863e3aaaef5ca1dbb95e854",
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_RESPONSE_SCHEMA_DIGEST,
            "sha256:175d73f65fef7828582f320264a276a0c0a43dfa01f8438dcefb0f828d73fcbe",
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
            "sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b",
        )


if __name__ == "__main__":
    unittest.main()
