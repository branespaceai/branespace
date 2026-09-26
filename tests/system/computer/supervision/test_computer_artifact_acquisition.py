from __future__ import annotations

import base64
import hashlib
import time
import unittest
from unittest.mock import patch

from branespace.app.runtime.computer import acquisition_protocol
from branespace.app.runtime.computer.recipe import ComputerSupervisorLaunchRecipe
from branespace.app.runtime.computer.supervisor import (
    ComputerProviderSupervisorManager,
    ComputerProviderSupervisorOutcomeUnknownError,
)
from branespace.kernel.domain.computer.resources.artifact_acquisition import (
    COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_DIGEST,
    COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_ID,
    COMPUTER_ARTIFACT_ACQUISITION_STEWARD_PLUGIN_ID,
    ComputerArtifactAcquisitionRequest,
)
from tests.support.computer.supervision import supervisor as support

_ACQUISITION_ID = support._PROVIDER_ID + ".artifacts"


def _fixture(mode: str):
    source = (
        support._runtime_source()
        + f"""
from branespace.plugin_api.contracts.computer.artifact_acquisition_v1 import ComputerArtifactAcquisitionResponse
import base64, hashlib

def acquire(request, context):
    if {mode!r} == 'raises':
        raise RuntimeError('private-provider-acquisition-error')
    if {mode!r} == 'cancel':
        while not context.cancellation_requested():
            time.sleep(0.002)
        return ComputerArtifactAcquisitionResponse({{'schema_version':1,'outcome':'unavailable','reason':'cancelled'}})
    if {mode!r} == 'unavailable':
        return ComputerArtifactAcquisitionResponse({{
            'schema_version':1,'outcome':'unavailable','reason':'file_unavailable'}})
    content = b'x' * 2200000
    return ComputerArtifactAcquisitionResponse({{'schema_version':1,'outcome':'acquired','artifact':{{
        'display_name':'fixture.bin','media_type':'application/octet-stream',
        'size_bytes':len(content),'sha256':'sha256:'+hashlib.sha256(content).hexdigest(),
        'data_base64':base64.b64encode(content).decode('ascii'),
    }}}})

_register_execution = register
def register(context):
    _register_execution(context)
    context.declare_computer_artifact_acquisition(
        provider_id=PROVIDER_ID, acquisition_provider_id={_ACQUISITION_ID!r},
        steward_plugin_id={COMPUTER_ARTIFACT_ACQUISITION_STEWARD_PLUGIN_ID!r},
        contract_id={COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_ID!r},
        contract_digest={COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_DIGEST!r}, handler=acquire)
"""
    )
    with patch.object(support, "_runtime_source", return_value=source):
        fixture = support._SupervisorFixture()
    old = fixture.recipe
    fixture.recipe = ComputerSupervisorLaunchRecipe(
        provider_id=old.provider_id,
        provider_plugin_id=old.provider_plugin_id,
        capability_name=old.capability_name,
        activated_manifest_digest=old.activated_manifest_digest,
        runtime_artifact_revision=old.runtime_artifact_revision,
        runtime_artifact_paths=old.runtime_artifact_paths,
        runtime_entrypoint=old.runtime_entrypoint,
        steward_plugin_id=old.steward_plugin_id,
        contract_id=old.contract_id,
        contract_digest=old.contract_digest,
        artifact_acquisition_provider_id=_ACQUISITION_ID,
    )
    return fixture


class ComputerArtifactSupervisorTests(unittest.TestCase):
    def _start(self, mode):
        fixture = _fixture(mode)
        self.addCleanup(fixture.close)
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        self.addCleanup(manager.close)
        proxy = manager.launch(
            recipe=fixture.recipe,
            mounted_resource=fixture.mounted,
            binding=fixture.binding,
            declaration=fixture.declaration,
        )
        return proxy, proxy.freeze_for_operation(support._OPERATION_ID)

    def _invoke(self, lease, **overrides):
        kwargs = dict(
            request=ComputerArtifactAcquisitionRequest(
                {"schema_version": 1, "path": "/private/synthetic-fixture"}
            ),
            maximum_bytes=3_000_000,
            deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
        )
        return lease.acquire_artifact(**(kwargs | overrides))

    def test_acquisition_has_separate_large_frame_and_is_one_use(self):
        proxy, lease = self._start("acquired")
        result = self._invoke(lease)
        artifact = result.payload["artifact"]
        self.assertEqual(base64.b64decode(artifact["data_base64"]), b"x" * 2_200_000)
        self.assertEqual(
            artifact["sha256"], "sha256:" + hashlib.sha256(b"x" * 2_200_000).hexdigest()
        )
        self.assertTrue(proxy._custody.snapshot().was_host_reaped)
        with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
            self._invoke(lease)

    def test_known_unavailable_remains_known_and_has_no_bytes(self):
        proxy, lease = self._start("unavailable")
        result = self._invoke(lease)
        self.assertEqual(
            dict(result.payload),
            {"schema_version": 1, "outcome": "unavailable", "reason": "file_unavailable"},
        )
        self.assertTrue(proxy._custody.snapshot().was_host_reaped)

    def test_exact_cancellation_signal_preserves_known_response(self):
        proxy, lease = self._start("cancel")
        started = time.monotonic()
        result = self._invoke(
            lease, cancellation_requested=lambda: time.monotonic() - started > 0.05
        )
        self.assertEqual(result.payload["reason"], "cancelled")
        self.assertTrue(proxy._custody.snapshot().was_host_reaped)

    def test_provider_failure_is_sanitized_unknown_and_cannot_repeat(self):
        proxy, lease = self._start("raises")
        with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError) as raised:
            self._invoke(lease)
        self.assertIsNone(raised.exception.__cause__)
        self.assertIsNone(raised.exception.__context__)
        self.assertNotIn("private-provider", str(raised.exception))
        self.assertTrue(proxy._custody.snapshot().was_host_reaped)
        with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
            self._invoke(lease)

    def test_overbound_provider_response_never_escapes_as_partial_success(self):
        proxy, lease = self._start("acquired")
        with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
            self._invoke(lease, maximum_bytes=1024)
        self.assertTrue(proxy._custody.snapshot().was_host_reaped)

    def test_response_correlation_checks_every_identity_field(self):
        proxy, lease = self._start("unavailable")
        identity = acquisition_protocol.acquisition_identity(
            proxy._identity,
            operation_id=support._OPERATION_ID,
            acquisition_provider_id=_ACQUISITION_ID,
        )
        body = identity | {
            "response": {"schema_version": 1, "outcome": "unavailable", "reason": "changed"}
        }
        for key in identity:
            with self.subTest(key=key), self.assertRaises(ValueError):
                acquisition_protocol.parse_acquisition_response(
                    body | {key: "drift"},
                    identity=proxy._identity,
                    operation_id=support._OPERATION_ID,
                    acquisition_provider_id=_ACQUISITION_ID,
                    maximum_bytes=1024,
                )
        lease.close()
