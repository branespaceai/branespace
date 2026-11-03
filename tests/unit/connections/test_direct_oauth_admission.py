import copy
import pickle
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.services.governance.authorizations.lifecycle.readiness import (
    resolve_oauth_typed_authorization_from_facts,
)
from branespace.app.services.governance.capabilities.invocations.oauth_admission import (
    DirectOAuthAdmission,
)
from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    ResolvedConnectionType,
)
from branespace.kernel.domain.substrate.connections import ConnectionRecord, ConnectionStatus


class DirectOAuthAdmissionTests(unittest.TestCase):
    def test_admission_is_exact_one_use_and_cannot_be_copied_or_serialized(self):
        request, runtime = object(), object()
        admission = DirectOAuthAdmission(request, runtime)
        for operation in (copy.copy, copy.deepcopy, pickle.dumps):
            with self.assertRaises(TypeError):
                operation(admission)
        for wrong in ((object(), runtime), (request, object())):
            with self.assertRaises(ValueError):
                admission.consume(*wrong)
        admission.consume(request, runtime)
        with self.assertRaises(ValueError):
            admission.consume(request, runtime)

    def test_concurrent_invokers_cannot_both_enter_maintenance(self):
        request, runtime = object(), object()
        admission = DirectOAuthAdmission(request, runtime)

        def consume(_):
            try:
                admission.consume(request, runtime)
            except ValueError:
                return False
            return True

        with ThreadPoolExecutor(max_workers=4) as executor:
            self.assertEqual(sum(executor.map(consume, range(8))), 1)

    def test_two_available_reads_still_allow_only_one_atomic_consumer(self):
        request, runtime = object(), object()
        admission, joined = DirectOAuthAdmission(request, runtime), Barrier(2)

        def enter(_):
            admission.require_available(request, runtime)
            joined.wait(timeout=1)
            try:
                admission.consume(request, runtime)
            except ValueError:
                return False
            return True

        with ThreadPoolExecutor(max_workers=2) as executor:
            self.assertEqual(sum(executor.map(enter, range(2))), 1)
        with self.assertRaises(ValueError):
            admission.require_available(request, runtime)

    def test_rejected_preentry_does_not_consume_exact_admission(self):
        request, runtime = object(), object()
        admission = DirectOAuthAdmission(request, runtime)
        for _ in range(2):
            admission.require_available(request, runtime)
        for wrong in ((object(), runtime), (request, object())):
            with self.assertRaises(ValueError):
                admission.require_available(*wrong)
        admission.consume(request, runtime)


class SuppliedOAuthDefaultValidationTests(unittest.TestCase):
    """Exercise pure default validation; actual fact issuance is tested by the reader."""

    def setUp(self):
        self.connection = ConnectionRecord(
            connection_id="conn_" + "1" * 32,
            display_name="Example",
            connection_type_id="example.remote",
            declaring_plugin_id="example.provider",
            connection_type_digest="sha256:" + "1" * 64,
            status=ConnectionStatus.ACTIVE,
            settings={"project": "primary"},
            secret_refs={"token": "plugin:example_token"},
            created_at="now",
            updated_at="now",
        )
        self.declaration = ResolvedConnectionType(
            plugin_id=self.connection.declaring_plugin_id,
            connection_type_id=self.connection.connection_type_id,
            digest=self.connection.connection_type_digest,
            settings_schema={
                "type": "object",
                "additionalProperties": False,
                "properties": {"project": {"type": "string"}},
                "required": ["project"],
            },
            required_secret_names=frozenset({"token"}),
            allowed_secret_names=frozenset({"token"}),
        )

    def _resolve(self, connection, *, accepted):
        facts = SimpleNamespace(
            require_issued=Mock(),
            inputs=SimpleNamespace(connection=connection),
            activations=(),
            connection_type_id=self.declaration.connection_type_id,
            current=object(),
        )
        marker = object()
        with (
            patch(
                "branespace.app.services.governance.authorizations.registration.observation."
                "_observe_oauth_sources",
                return_value=SimpleNamespace(activated_plugins=()),
            ),
            patch(
                "branespace.app.services.governance.connections.lifecycle.contract_resolution."
                "_resolve_connection_type_from_activated",
                return_value=self.declaration,
            ),
            patch(
                "branespace.app.services.governance.authorizations.lifecycle.readiness."
                "_resolve_resource_inputs",
                return_value=marker,
            ) as resolve,
        ):
            values = dict(
                home=None,
                plugin_source_roots=(),
                mounted_runtime=object(),
                provider_id="example.provider.default",
                facts=facts,
                source_inputs=(object(), ()),
            )
            if accepted:
                self.assertIs(resolve_oauth_typed_authorization_from_facts(**values), marker)
                resolve.assert_called_once()
            else:
                with self.assertRaises(ValueError):
                    resolve_oauth_typed_authorization_from_facts(**values)
                resolve.assert_not_called()
        facts.require_issued.assert_called_once_with()

    def test_valid_default_keeps_the_existing_pure_resource_join(self):
        self._resolve(self.connection, accepted=True)

    def test_invalid_secret_shape_and_default_contract_never_reach_resource_join(self):
        changes = (
            dict(secret_refs={}),
            dict(secret_refs={"token": "plugin:example_token", "other": "plugin:other"}),
            dict(settings={}),
            dict(settings={"project": 1}),
            dict(declaring_plugin_id="example.other"),
            dict(connection_type_digest="sha256:" + "2" * 64),
            dict(status=ConnectionStatus.DISABLED, disabled_at="now"),
        )
        for change in changes:
            with self.subTest(fields=tuple(change)):
                self._resolve(replace(self.connection, **change), accepted=False)
