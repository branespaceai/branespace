from __future__ import annotations

import asyncio
import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.models.inference import (
    grant_model_inference_authority,
    invoke_local_model_inference,
)
from branespace.app.services.models.runtime_setup import values
from branespace.app.services.models.runtime_setup.service import RuntimeSetupService
from branespace.app.services.onboarding import provider_catalog
from branespace.app.services.onboarding.storage import select_onboarding_storage
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CONTRACT_DIGEST
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
)
from tests.support.plugins.catalog import CONFORMANCE_PLUGIN_SOURCE_ROOT, PLUGIN_SOURCE_ROOTS
from tests.support.plugins.lifecycle import LOCAL_MODEL_CALLER_PLUGIN_ID
from tests.support.substrate.home import initialized_home

OPENAI_PLUGIN_ID = "ai.branespace.provider.openai"
OPENAI_INFERENCE_PROVIDER_ID = "ai.branespace.provider.openai.default"
OPENAI_EMBEDDING_PROVIDER_ID = "ai.branespace.provider.openai.embedding"
OPENAI_CONNECTION_TYPE_ID = "ai.branespace.provider.openai.connection.account"

OLLAMA_PLUGIN_ID = "ai.branespace.provider.ollama"
OLLAMA_INFERENCE_PROVIDER_ID = "ai.branespace.provider.ollama.local"
OLLAMA_EMBEDDING_PROVIDER_ID = "ai.branespace.provider.ollama.embedding"
OLLAMA_CONNECTION_TYPE_ID = "ai.branespace.provider.ollama.connection.runtime"


class FirstPartyProviderSnapshotInteroperabilityTests(unittest.TestCase):
    def test_openai_snapshot_mounts_through_public_lifecycle_contracts(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            installed = _install_enable_activate(
                app_home=app_home,
                plugin_id=OPENAI_PLUGIN_ID,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            )
            runtime = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            )

        _assert_public_provider_mount(
            self,
            installed=installed,
            runtime=runtime,
            plugin_id=OPENAI_PLUGIN_ID,
            inference_provider_id=OPENAI_INFERENCE_PROVIDER_ID,
            embedding_provider_id=OPENAI_EMBEDDING_PROVIDER_ID,
            connection_type_id=OPENAI_CONNECTION_TYPE_ID,
            provider_class="cloud_api",
            data_egress_class="external_provider",
            additional_capabilities={
                "image.generate": (f"{OPENAI_PLUGIN_ID}.image_generation", "high"),
                "web.search": (f"{OPENAI_PLUGIN_ID}.web_search", "high"),
            },
            account_catalog_provider_ids=(OPENAI_INFERENCE_PROVIDER_ID,),
        )

    def test_ollama_snapshot_mounts_through_public_lifecycle_contracts(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            installed = _install_enable_activate(
                app_home=app_home,
                plugin_id=OLLAMA_PLUGIN_ID,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            )
            runtime = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            )

        _assert_public_provider_mount(
            self,
            installed=installed,
            runtime=runtime,
            plugin_id=OLLAMA_PLUGIN_ID,
            inference_provider_id=OLLAMA_INFERENCE_PROVIDER_ID,
            embedding_provider_id=OLLAMA_EMBEDDING_PROVIDER_ID,
            connection_type_id=OLLAMA_CONNECTION_TYPE_ID,
            provider_class="local_runtime",
            data_egress_class="local_process",
            additional_capabilities={
                "ollama.runtime.inspect": (f"{OLLAMA_PLUGIN_ID}.inspect", "low"),
                "ollama.runtime.setup": (f"{OLLAMA_PLUGIN_ID}.setup", "high"),
            },
            account_catalog_provider_ids=(),
        )

    def test_runtime_setup_rechecks_the_mounted_release_before_review_and_approval(self):
        home = initialized_home(Path(self.enterContext(tempfile.TemporaryDirectory())))
        installed = _install_enable_activate(
            app_home=home, plugin_id=OLLAMA_PLUGIN_ID, plugin_source_roots=PLUGIN_SOURCE_ROOTS
        )
        runtime = load_plugin_runtime_providers(home=home, plugin_source_roots=PLUGIN_SOURCE_ROOTS)
        mounted = mount_plugin_runtime(
            home=home, source_roots=PLUGIN_SOURCE_ROOTS, loading_result=runtime
        )
        self.addCleanup(lambda: asyncio.run(mounted.stop()))
        setup = RuntimeSetupService(
            home=home,
            source_roots=PLUGIN_SOURCE_ROOTS,
            mounted_runtime=mounted,
            storage_provider=self.enterContext(select_onboarding_storage(home)).provider,
        )
        policy = provider_catalog.onboarding_provider_policy()
        (identity,) = runtime.activated_manifest_digests
        release = replace(
            policy.by_plugin_id[OLLAMA_PLUGIN_ID],
            version=installed.version,
            manifest_contract_digest=identity.manifest_digest,
            runtime_artifact_revision=identity.runtime_artifact_revision,
        )
        models = dict(inference_model="local", embedding_model="embed")
        plan = (
            dict.fromkeys(values.PLAN_STRINGS, "local")
            | dict.fromkeys(values.PLAN_NUMBERS, 0)
            | dict.fromkeys(values.PLAN_BOOLEANS, False)
        )
        plan.update(platform="macos", runtime_state="installed")
        policy_read = self.enterContext(
            patch.object(provider_catalog, "onboarding_provider_policy")
        )
        policy_read.return_value = replace(policy, by_plugin_id={OLLAMA_PLUGIN_ID: release})
        with patch.object(setup, "_invoke", return_value={"plan": plan}):
            review = setup.plan(**models)
        self.assertEqual(review["state"], "review")

        # A new host policy invalidates an otherwise current mounted release and its pending review.
        for reason, candidate in (
            ("runtime", replace(release, runtime_artifact_revision="sha256:" + "a" * 64)),
            ("manifest", replace(release, manifest_contract_digest="sha256:" + "b" * 64)),
            ("missing", None),
        ):
            releases = {OLLAMA_PLUGIN_ID: candidate} if candidate else {}
            policy_read.return_value = replace(policy, by_plugin_id=releases)
            with patch.object(
                setup, "_transition", side_effect=AssertionError("setup job started")
            ):
                with (
                    self.subTest(reason, step="plan"),
                    self.assertRaises(values.RuntimeSetupUnavailable),
                ):
                    setup.plan(**models)
                with (
                    self.subTest(reason, step="approve"),
                    self.assertRaises(values.RuntimeSetupUnavailable),
                ):
                    setup.approve(
                        operation_id=review["operation_id"],
                        plan_digest=review["plan_digest"],
                        approve=True,
                    )
            with self.subTest(reason, step="status"):
                self.assertEqual(setup.status()["state"], "review_expired")
        self.assertEqual(setup.cancel(operation_id=review["operation_id"])["state"], "cancelled")

    def test_openai_public_invocation_fails_closed_without_a_connection(self) -> None:
        self._assert_public_inference_requires_connection(
            plugin_id=OPENAI_PLUGIN_ID,
            provider_id=OPENAI_INFERENCE_PROVIDER_ID,
            model_id="gpt-5.6",
            provider_class="cloud_api",
            data_egress_class="external_provider",
            connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        )

    def test_ollama_public_invocation_fails_closed_without_a_connection(self) -> None:
        self._assert_public_inference_requires_connection(
            plugin_id=OLLAMA_PLUGIN_ID,
            provider_id=OLLAMA_INFERENCE_PROVIDER_ID,
            model_id="qwen3:0.6b",
            provider_class="local_runtime",
            data_egress_class="local_process",
            connection_type_id=OLLAMA_CONNECTION_TYPE_ID,
        )

    def _assert_public_inference_requires_connection(
        self,
        *,
        plugin_id: str,
        provider_id: str,
        model_id: str,
        provider_class: str,
        data_egress_class: str,
        connection_type_id: str,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            for active_plugin_id in (plugin_id, LOCAL_MODEL_CALLER_PLUGIN_ID):
                _install_enable_activate(
                    app_home=app_home,
                    plugin_id=active_plugin_id,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                )
            grant = grant_model_inference_authority(
                storage_provider=select_core_storage(app_home).conversation_storage(),
                home=app_home,
                caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                provider_id=provider_id,
                model_id=model_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                actor_id="black-box-interoperability",
            )
            vault = _RejectingVault()
            result = invoke_local_model_inference(
                home=app_home,
                caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                provider_id=provider_id,
                model_id=model_id,
                input_text="must remain inside the public invocation boundary",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                vault=vault,
            )

        self.assertEqual(grant.status, "active")
        self.assertEqual(grant.provider_class, provider_class)
        self.assertEqual(grant.data_egress_class, data_egress_class)
        self.assertEqual(grant.connection_type_id, connection_type_id)
        self.assertEqual(result.invocation_state, "provider_failed")
        self.assertEqual(result.invocation_reason, "provider handler raised an exception.")
        self.assertEqual(result.provider_error_type, "ProviderError")
        self.assertEqual(result.provider_error_reason, "provider_failed")
        self.assertEqual(result.trace_state, "recorded")
        self.assertEqual(result.text_outputs, ())
        self.assertEqual(vault.reads, [])


class _RejectingVault:
    def __init__(self) -> None:
        self.reads: list[str] = []

    def read(self, ref: str):
        self.reads.append(ref)
        raise AssertionError("a missing connection must fail before secret access")


def _install_enable_activate(
    *,
    app_home: Path,
    plugin_id: str,
    plugin_source_roots: tuple[Path, ...],
):
    installed = install_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=plugin_source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id="black-box-interoperability",
    )
    enable_plugin(
        home=app_home,
        plugin_id=plugin_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id="black-box-interoperability",
    )
    activated = activate_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=plugin_source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id="black-box-interoperability",
    )
    if not activated.activated:
        raise AssertionError(f"plugin activation failed: {activated.failure_detail}")
    return installed


def _assert_public_provider_mount(
    testcase: unittest.TestCase,
    *,
    installed,
    runtime,
    plugin_id: str,
    inference_provider_id: str,
    embedding_provider_id: str,
    connection_type_id: str,
    provider_class: str,
    data_egress_class: str,
    additional_capabilities: dict[str, tuple[str, str]],
    account_catalog_provider_ids: tuple[str, ...],
) -> None:
    snapshot = plugin_id.removeprefix("ai.branespace.")
    provenance = CONFORMANCE_PLUGIN_SOURCE_ROOT.parent / "plugin_catalog_provenance"
    receipt = json.loads((provenance / f"{snapshot}.json").read_bytes())
    fixture = receipt["fixture"]
    testcase.assertEqual(receipt["origin"]["plugin_root"], snapshot)
    testcase.assertEqual(fixture["plugin_id"], plugin_id)
    (expected_manifest,) = (file for file in fixture["files"] if file["path"] == "plugin.json")
    manifest = (CONFORMANCE_PLUGIN_SOURCE_ROOT / snapshot / "plugin.json").read_bytes()
    testcase.assertEqual(
        "sha256:" + hashlib.sha256(manifest).hexdigest(), expected_manifest["sha256"]
    )
    snapshot_manifest = json.loads(manifest)
    testcase.assertEqual(installed.version, snapshot_manifest["version"])
    expected_provider_facets = {
        (inference_provider_id, plugin_id, "model.infer"),
        (embedding_provider_id, plugin_id, MODEL_EMBED_CAPABILITY_NAME),
    }
    capability_providers = {
        "model.infer": (inference_provider_id, "high"),
        MODEL_EMBED_CAPABILITY_NAME: (embedding_provider_id, "high"),
        **additional_capabilities,
    }
    testcase.assertEqual(
        {
            (
                descriptor.provider_id,
                descriptor.provider_plugin_id,
                descriptor.capability_name,
                descriptor.risk_class.value,
            )
            for descriptor in runtime.active_capabilities.descriptors()
            if descriptor.provider_plugin_id == plugin_id
        },
        {
            (provider, plugin_id, name, risk)
            for name, (provider, risk) in capability_providers.items()
        },
    )
    testcase.assertEqual(
        {
            (
                handler.provider_id,
                handler.provider_plugin_id,
                handler.capability_name,
                handler.accepts_context,
            )
            for handler in runtime.provider_handlers
            if handler.provider_plugin_id == plugin_id
        },
        {(provider, plugin_id, name, True) for name, (provider, _) in capability_providers.items()},
    )
    testcase.assertEqual(
        {
            (
                authority.provider_id,
                authority.provider_plugin_id,
                authority.provider_class,
                authority.data_egress_class,
                authority.connection_type_id,
            )
            for authority in runtime.model_inference_authorities
            if authority.provider_plugin_id == plugin_id
        },
        {
            (
                inference_provider_id,
                plugin_id,
                provider_class,
                data_egress_class,
                connection_type_id,
            )
        },
    )
    testcase.assertEqual(
        {
            (
                authority.provider_id,
                authority.provider_plugin_id,
                authority.provider_class,
                authority.data_egress_class,
                authority.connection_type_id,
            )
            for authority in runtime.model_embedding_authorities
            if authority.provider_plugin_id == plugin_id
        },
        {
            (
                embedding_provider_id,
                plugin_id,
                provider_class,
                data_egress_class,
                connection_type_id,
            )
        },
    )
    testcase.assertEqual(
        {
            (resolver.provider_id, resolver.provider_plugin_id, resolver.capability_name)
            for resolver in runtime.model_provider_option_resolvers
            if resolver.provider_plugin_id == plugin_id
        },
        expected_provider_facets,
    )
    testcase.assertEqual(
        tuple(
            resolver.provider_id
            for resolver in runtime.model_provider_account_catalog_resolvers
            if resolver.provider_plugin_id == plugin_id
        ),
        account_catalog_provider_ids,
    )
    identity = _only_item(
        runtime.activated_manifest_digests,
        plugin_id=plugin_id,
    )
    testcase.assertEqual(identity.runtime_artifact_revision, fixture["runtime_artifact_revision"])
    required_model_sidecars = {
        (inference_provider_id, "model.infer", "model.infer.v1", MODEL_INFER_CONTRACT_DIGEST),
        (
            inference_provider_id,
            "model.infer",
            "model.infer.contextual.v1",
            MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
        ),
        (
            embedding_provider_id,
            MODEL_EMBED_CAPABILITY_NAME,
            "model.embed.v1",
            MODEL_EMBED_CONTRACT_DIGEST,
        ),
    }
    sidecars = tuple(
        sidecar
        for sidecar in runtime.provider_contract_sidecars
        if sidecar.provider_plugin_id == plugin_id
    )
    expected_sidecars = {
        (
            capability_providers[capability["name"]][0],
            capability["name"],
            reference["contract_id"],
            reference["contract_digest"],
        )
        for capability in snapshot_manifest["capabilities"]["provides"]
        for reference in capability["contract_references"]
    }
    testcase.assertLessEqual(required_model_sidecars, expected_sidecars)
    testcase.assertEqual(
        {
            (
                sidecar.provider_id,
                sidecar.capability_name,
                sidecar.contract_id,
                sidecar.contract_digest,
            )
            for sidecar in sidecars
        },
        expected_sidecars,
    )
    for sidecar in sidecars:
        testcase.assertEqual(sidecar.activated_manifest_digest, identity.manifest_digest)
        testcase.assertEqual(
            sidecar.runtime_artifact_revision,
            identity.runtime_artifact_revision,
        )


def _only_item(items, *, plugin_id: str):
    matches = tuple(item for item in items if item.plugin_id == plugin_id)
    if len(matches) != 1:
        raise AssertionError(f"expected one runtime identity for {plugin_id}, got {len(matches)}")
    return matches[0]


if __name__ == "__main__":
    unittest.main()
