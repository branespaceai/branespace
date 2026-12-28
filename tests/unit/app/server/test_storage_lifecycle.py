"""Selected storage owns resources across composition, pins and public admission."""

import asyncio
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.runtime.storage import managed, selection
from branespace.app.runtime.storage.managed_restore import _with_history
from branespace.app.runtime.storage.package_manifest import storage_api_digest
from branespace.app.runtime.storage.packages import (
    admit_storage_package,
    admitted_package,
    inspect_storage_package,
)
from branespace.app.runtime.storage.personal_history import bind_personal_history
from branespace.app.server.application.local_transport import run_local_uvicorn
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage.history import CoreHistoryBinding, HistoryAnchorDescriptor
from branespace.kernel.domain.substrate.storage import (
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.plugin_api.infrastructure.core_storage_v1 import (
    CORE_STORAGE_CONTRACT,
    CoreStorageContext,
    CoreStorageServices,
)
from branespace.plugin_api.infrastructure.managed_storage_v1 import (
    ManagedCoreStorageContext,
    ManagedCoreStorageServices,
)


def _services(*, managed_profile=False, close):
    participant = Mock()
    if managed_profile:
        return ManagedCoreStorageServices(
            bootstrap=participant,
            runtime=participant,
            operator=participant,
            namespace=participant,
            maintenance=participant,
            restoration=participant,
            probe_initialization=participant,
            location="synthetic",
            close=close,
        )
    return CoreStorageServices(
        bootstrap=participant,
        conversations=participant,
        configuration=participant,
        statistics=participant,
        browser_bindings=participant,
        probe_initialization=participant,
        require_revision=participant,
        migration_digest=participant,
        require_maintenance_target=participant,
        maintain=participant,
        location="synthetic",
        close=close,
    )


class SelectedStorageLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.home = Path("/synthetic/storage-lifecycle")
        self.identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        self.revision = CoreStorageRevision(self.identity, 1, "b" * 64, "a" * 64)
        self.credentials = Mock(read_secret=Mock(side_effect=AssertionError("credential read")))
        self.context = CoreStorageContext(self.revision, b"{}", self.credentials)
        descriptor = HistoryAnchorDescriptor(
            self.identity, str(uuid4()), str(self.home), "/synthetic/independent-anchor"
        )
        self.history = CoreHistoryBinding(descriptor, descriptor.initial_admission())

    def test_managed_services_are_composed_once_and_pins_change_only_after_close(self):
        events, services = [], []

        def factory(context):
            events.append(("compose", context.history))
            result = _services(
                managed_profile=True, close=lambda: events.append(("close", context.history))
            )
            services.append(result)
            return result

        selected = managed.SelectedManagedCoreStorage(
            self.home, SimpleNamespace(identity=self.identity), self.context, factory
        )
        self.assertIs(selected.runtime_storage(), services[0].runtime)
        self.assertIs(selected.operator_storage(), services[0].operator)
        self.assertIs(selected.maintenance_storage(), services[0].maintenance)
        self.assertIs(selected.operator_namespace(), services[0].namespace)
        self.assertIs(selected.restoration_storage(), services[0].restoration)
        self.assertEqual(events, [("compose", None)])
        current = selected.with_history(self.history)
        self.assertEqual(
            events, [("compose", None), ("close", None), ("compose", self.history.admission)]
        )
        self.assertIsNot(selected._services(), current._services())
        current.close()
        self.assertEqual(events[-1], ("close", self.history.admission))
        self.credentials.read_secret.assert_not_called()

    def test_temporary_restore_pin_closes_after_use_and_preserves_primary_failure(self):
        closes = []

        def factory(context):
            close = Mock()
            closes.append(close)
            return _services(managed_profile=True, close=close)

        selected = managed.SelectedManagedCoreStorage(
            self.home, None, self.context, factory, self.history
        )
        failure = CoreStorageUnavailable("restore outcome remains unknown")
        with (
            self.assertRaises(CoreStorageUnavailable) as caught,
            _with_history(selected, self.history.admission) as replacement,
        ):
            closes[1].side_effect = RuntimeError("cleanup failed")
            self.assertIsNot(replacement._services(), selected._services())
            raise failure
        self.assertIs(caught.exception, failure)
        closes[1].assert_called_once_with()
        closes[0].assert_not_called()
        self.assertEqual(failure.__notes__, ["Selected storage cleanup could not be confirmed."])

    def test_history_withdrawal_does_not_block_resource_closure(self):
        close = Mock()
        services = bind_personal_history(_services(close=close), self.history)
        with patch(
            "branespace.app.runtime.storage.personal_history.admitted_history",
            side_effect=AssertionError("new admission"),
        ):
            services.close()
        close.assert_called_once_with()


class LocalTransportClosureTests(unittest.TestCase):
    def test_failed_or_skipped_lifespan_shutdown_cannot_report_success(self):
        for behavior in ("closed", "failed", "skipped", "forced"):
            with self.subTest(behavior=behavior):

                class Server:
                    def __init__(self, config, behavior=behavior):
                        self.behavior = behavior
                        self.started = False
                        self.force_exit = behavior == "forced"
                        self.lifespan = SimpleNamespace(
                            startup_failed=False,
                            shutdown_failed=behavior == "failed",
                            error_occurred=False,
                        )

                    async def shutdown(self, sockets=None):
                        pass

                    def run(self):
                        self.started = True
                        if self.behavior != "skipped":
                            asyncio.run(self.shutdown())

                uvicorn = SimpleNamespace(Server=Server, Config=lambda *args, **kwargs: None)
                arguments = dict(
                    app=object(),
                    uvicorn=uvicorn,
                    host="127.0.0.1",
                    port=0,
                    request_drain_signal=asyncio.Event(),
                    timeout_graceful_shutdown=1,
                )
                if behavior == "closed":
                    run_local_uvicorn(**arguments)
                else:
                    with self.assertRaisesRegex(RuntimeError, "did not settle"):
                        run_local_uvicorn(**arguments)


_PACKAGE = """from branespace.plugin_api.infrastructure.core_storage_v1 import CoreStorageServices
from branespace.plugin_api.infrastructure.managed_storage_v1 import ManagedCoreStorageServices
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

class Owner:
    closed = False
    def close(self):
        self.closed = True
    def require_open(self):
        if self.closed:
            raise CoreStorageUnavailable("closed selected owner")

def personal(context):
    owner = Owner()
    return CoreStorageServices(bootstrap=owner, conversations=owner, configuration=owner,
        statistics=owner, browser_bindings=owner, probe_initialization=owner.require_open,
        require_revision=owner.require_open, migration_digest=owner.require_open,
        require_maintenance_target=owner.require_open, maintain=owner.require_open,
        location="synthetic", close=owner.close)

def managed(context):
    owner = Owner()
    return ManagedCoreStorageServices(bootstrap=owner, runtime=owner, operator=owner,
        namespace=owner, maintenance=owner, restoration=owner,
        probe_initialization=owner.require_open, location="synthetic", close=owner.close)
"""


class PackagedStorageLifecycleTests(unittest.TestCase):
    def test_personal_and_managed_packages_use_the_public_lifecycle(self):
        for managed_profile in (False, True):
            with self.subTest(managed=managed_profile), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                home = ensure_home(root / "home")
                source = root / "source"
                source.mkdir()
                (source / "fixture.py").write_text(_PACKAGE)
                profile = "managed-core.model-only.v1" if managed_profile else "personal-core.v1"
                manifest = dict(
                    schema="branespace.core-storage-package.v1",
                    provider_id="fixture.lifecycle",
                    engine="synthetic",
                    profile=profile,
                    contract_id=CORE_STORAGE_CONTRACT,
                    factory="fixture:" + ("managed" if managed_profile else "personal"),
                    api_digest=storage_api_digest(),
                    destination_kind="coordinates",
                    destination="config/core-storage.destination.json",
                    artifacts=["fixture.py"],
                    dependencies={},
                )
                (source / "storage-provider.json").write_text(json.dumps(manifest))
                _, digest = inspect_storage_package(source)
                admit_storage_package(home, source, digest)
                with (
                    patch(
                        "branespace.app.runtime.storage.packages.runtime_entrypoint_target"
                    ) as imported,
                    patch(
                        "branespace.app.runtime.storage.package_manifest.storage_api_digest",
                        return_value="0" * 64,
                    ),
                    self.assertRaisesRegex(CoreStorageUnavailable, "API artifact"),
                ):
                    admitted_package(home, "fixture.lifecycle", fresh=True)
                imported.assert_not_called()
                _, factory = admitted_package(home, "fixture.lifecycle")
                identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
                revision = CoreStorageRevision(identity, 1, "b" * 64, "a" * 64)
                credentials = Mock(read_secret=Mock(side_effect=AssertionError("credential read")))
                context_type = ManagedCoreStorageContext if managed_profile else CoreStorageContext
                services = factory(context_type(revision, b"{}", credentials))
                services.probe_initialization()
                services.close()
                services.close()
                with self.assertRaises(CoreStorageUnavailable):
                    services.probe_initialization()
                credentials.read_secret.assert_not_called()


class RuntimeStorageOwnershipTests(unittest.TestCase):
    def setUp(self):
        from branespace.app.services.extensions.runtime.loading import runtime_loading
        from branespace.app.services.extensions.runtime.loading.queries import (
            PluginRuntimeLoadingResult,
        )
        from branespace.app.services.extensions.runtime.mounted import mount

        self.loading, self.mount = runtime_loading, mount
        self.empty = PluginRuntimeLoadingResult.empty()
        self.home = Path("/synthetic/runtime-storage-lifetime")
        self.selected = Mock()

    def load(self, **options):
        return self.loading.load_plugin_runtime_providers(
            home=self.home,
            plugin_source_roots=(),
            **options,
        )


class SetupStorageOwnershipTests(unittest.TestCase):
    def test_managed_namespace_facet_cannot_outlive_its_inspection_scope(self):
        from branespace.app.runtime.storage import managed_maintenance

        home = Path("/synthetic/managed")
        services = _services(managed_profile=True, close=Mock())
        selected = managed.SelectedManagedCoreStorage(home, Mock(), Mock(), lambda _: services)
        with (
            patch.object(managed_maintenance, "resolve_home", return_value=home),
            patch.object(managed_maintenance, "read_bindings", return_value=(None, Mock())),
            patch.object(managed_maintenance, "_managed_selection"),
            patch.object(managed_maintenance, "read_maintenance", return_value=None),
            patch.object(managed_maintenance, "_compose", return_value=selected),
        ):
            with managed_maintenance.inspect_managed_core_namespace(home, vault=Mock()) as ns:
                self.assertIs(ns, services.namespace)
                services.close.assert_not_called()
                ns.inspect()
            services.close.assert_called_once_with()

    def test_managed_maintenance_closes_both_proof_owners_before_publication(self):
        from contextlib import nullcontext

        from branespace.app.runtime.storage import managed_maintenance
        from branespace.bootstrap.storage.binding import CoreStorageBinding

        binding = CoreStorageBinding(
            provider_id="fixture.lifecycle",
            profile=selection.MANAGED_MODEL_PROFILE,
            contract_id=CORE_STORAGE_CONTRACT,
            artifact_digest="a" * 64,
            initial_artifact_digest="a" * 64,
            destination="config/core-storage.destination.json",
            destination_digest="c" * 64,
            store_id=str(uuid4()),
            history_id=str(uuid4()),
            initialization_id=str(uuid4()),
        )
        for fail in (False, True):
            with self.subTest(failed_close=fail):
                events, owners = [], []
                for name in ("before", "after"):

                    def close(name=name, events=events, fail=fail):
                        events.append(name)
                        if fail and name == "after":
                            raise CoreStorageUnavailable("cleanup failed")

                    services = _services(managed_profile=True, close=close)
                    services.maintenance.migration_digest.return_value = "d" * 64
                    services.namespace.inspect.return_value = (Mock(), "draining")
                    services.runtime.session.side_effect = lambda **_: nullcontext()
                    owners.append(
                        managed.SelectedManagedCoreStorage(
                            Path("/synthetic/managed"), binding, Mock(), lambda _, s=services: s
                        )
                    )
                target = replace(binding, artifact_digest="b" * 64, selection_revision=2)
                with (
                    patch.object(
                        managed_maintenance, "read_bindings", return_value=(None, binding)
                    ),
                    patch.object(
                        managed_maintenance,
                        "_managed_selection",
                        return_value=(SimpleNamespace(artifact_digest="b" * 64), Mock()),
                    ),
                    patch.object(managed_maintenance, "_compose", side_effect=owners),
                    patch.object(managed_maintenance, "read_maintenance", return_value=None),
                    patch.object(managed_maintenance, "stage_maintenance"),
                    patch.object(
                        managed_maintenance, "capture_settled_binding", return_value=target
                    ),
                    patch.object(
                        managed_maintenance,
                        "publish_maintained_binding",
                        side_effect=lambda *_, events=events: events.append("published"),
                    ) as publish,
                    patch.object(managed_maintenance, "select_managed_core_storage") as fresh,
                ):
                    if fail:
                        with self.assertRaises(CoreStorageUnavailable):
                            managed_maintenance._maintain(Path("/synthetic/managed"), Mock())
                        publish.assert_not_called()
                        fresh.assert_not_called()
                        self.assertEqual(events, ["after", "before"])
                    else:
                        self.assertIs(
                            managed_maintenance._maintain(Path("/synthetic/managed"), Mock()),
                            fresh.return_value,
                        )
                        self.assertEqual(events, ["after", "before", "published"])


class ManagedIdentityStorageOwnershipTests(unittest.IsolatedAsyncioTestCase):
    async def test_retained_identity_owners_close_after_consumers_and_borrow_injected_storage(self):
        from branespace.app.server.features.governance.local_access.contexts import (
            AppManagedContextEndpoint,
        )
        from branespace.app.server.features.governance.local_access.conversations import (
            AppManagedConversationEndpoint,
        )
        from branespace.app.services.governance.identity import storage
        from branespace.app.services.governance.identity.context_join import ManagedContextJoin
        from branespace.app.services.governance.identity.human_sessions import ManagedHumanSessions

        home = Path("/synthetic/identity")
        factories = (
            lambda **options: ManagedContextJoin(home=home, **options),
            lambda **options: ManagedHumanSessions(home=home, **options),
            lambda **options: AppManagedContextEndpoint(home=home, shell_origin=None, **options),
            lambda **options: AppManagedConversationEndpoint(
                home=home,
                shell_origin=None,
                sessions=Mock(),
                mounted_runtime=Mock(),
                plugin_source_roots=(),
                vault=Mock(),
                **options,
            ),
        )
        for factory in factories:
            with self.subTest(factory=factory):
                selected = Mock()
                with patch.object(storage, "select_core_storage", return_value=selected) as choose:
                    owner = factory()
                    selected.close.assert_not_called()
                    await owner.close()
                    selected.close.assert_called_once_with()
                    choose.assert_called_once_with(home)
                    borrowed = factory(storage_provider=selected.conversation_storage())
                    await borrowed.close()
                    selected.close.assert_called_once_with()
                    selected.conversation_storage().close.assert_not_called()


class PermissionStorageOutcomeTests(unittest.TestCase):
    def setUp(self):
        from branespace.app.services.governance.permissions.storage import permission_storage_scope

        self.scope = permission_storage_scope
        self.home = Path("/synthetic/permission-owner")
        self.close = Mock(side_effect=RuntimeError("private native cleanup detail"))
        self.services = _services(close=self.close)
        self.selected = selection.SelectedCoreStorage(
            self.home, None, self.services.bootstrap, self.services, "fixture"
        )
        self.enterContext(
            patch.object(selection, "select_core_storage", return_value=self.selected)
        )

    def test_unknown_body_outcome_preserves_original_and_never_evaluates_proof(self):
        from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

        failure = TransactionOutcomeUnknownError("synthetic unknown outcome")
        proof = Mock(return_value=True)
        with (
            self.assertRaises(TransactionOutcomeUnknownError) as caught,
            self.scope(self.home, preserve_result=proof),
        ):
            raise failure
        self.assertIs(caught.exception, failure)
        self.assertEqual(failure.__notes__, ["Selected storage cleanup could not be confirmed."])
        proof.assert_not_called()
        self.close.assert_called_once_with()


class RuntimeResultOwnershipTests(unittest.TestCase):
    def test_injected_runtime_is_never_closed(self):
        from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_scope

        runtime, proof = Mock(), Mock(return_value=True)
        with runtime_result_scope(runtime, owned=False, preserve_result=proof):
            pass
        runtime.close.assert_not_called()
        proof.assert_not_called()

    def test_unknown_outcome_preserves_exact_error_without_proof(self):
        from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_scope
        from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

        runtime, proof = Mock(), Mock(return_value=True)
        runtime.close.side_effect = RuntimeError("synthetic private native close")
        error = TransactionOutcomeUnknownError("synthetic unknown")
        with (
            self.assertRaises(TransactionOutcomeUnknownError) as caught,
            runtime_result_scope(runtime, owned=True, preserve_result=proof),
        ):
            raise error
        self.assertIs(caught.exception, error)
        self.assertEqual(error.__notes__, ["Selected storage cleanup could not be confirmed."])
        proof.assert_not_called()


class ManagedOperatorStorageOwnershipTests(unittest.TestCase):
    pass
