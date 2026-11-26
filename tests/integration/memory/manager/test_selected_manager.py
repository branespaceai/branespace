"""Actual first-party manager through mounted runtime and selected DB custody."""

import asyncio
import json
import os
import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.memory.management.service import (
    MemoryManagerService,
    _operation_binding_digest,
)
from branespace.app.services.memory.provider_databases.commands import (
    _open_memory_provider_database,
)
from branespace.app.services.memory.provider_databases.manager_binding import manager_corpus_binding
from branespace.app.services.memory.provider_databases.queries import (
    _prepare_memory_provider_database,
)
from branespace.kernel.domain.memory.memory_management import (
    MemoryItemForgetRequest,
    MemoryItemsQueryRequest,
)
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner, MemoryForgetAction
from tests.integration.memory.provider_database.test_selected_corpus import MemoryCorpusContract
from tests.support.memory.providers import plugin as pins


class SelectedManagerTests(unittest.TestCase):
    facts = MemoryCorpusContract.facts
    publish = MemoryCorpusContract.publish

    def setUp(self):
        configured = os.environ.get("BRANESPACE_MEMORY_PLUGIN_SOURCE")
        if not configured:
            self.skipTest("Memory plugin source not configured")
        plugin = Path(configured)
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        original = pins._write_memory_provider
        manifest = json.loads((plugin / "plugin.json").read_text())
        capabilities = [
            item
            for item in manifest["capabilities"]["provides"]
            if item["name"] in {"memory.items.query", "memory.item.forget"}
        ]
        self.assertEqual(len(capabilities), 2)

        def writer(source_root, **kwargs):
            original(source_root, **kwargs)
            directory = source_root / "memory_pin_materialization"
            target = directory / "plugin.json"
            data = json.loads(target.read_text())
            data["capabilities"]["provides"].extend(capabilities)
            data["runtime_artifacts"].append("manager_runtime.py")
            target.write_text(json.dumps(data))
            shutil.copy2(plugin / "memory_runtime/management.py", directory / "manager_runtime.py")
            runtime = directory / "runtime.py"
            source = runtime.read_text().replace(
                "def register(context):", "def register_original(context):"
            )
            source += (
                "\nfrom manager_runtime import query_items, forget_item\n"
                "\ndef register(context):\n    register_original(context)\n"
            )
            for item in capabilities:
                is_query = item["name"] == "memory.items.query"
                handler = "query_items" if is_query else "forget_item"
                suffix = "query" if is_query else "forget"
                reference = item["contract_references"][0]
                arguments = {
                    "provider_id": pins.MEMORY_PLUGIN_ID + "." + suffix,
                    "capability_name": item["name"],
                    "risk_class": item["risk_class"],
                }
                source += "    context.provide_capability(\n"
                source += "".join(f"        {key}={value!r},\n" for key, value in arguments.items())
                source += f"        handler={handler},\n    )\n"
                source += "    context.declare_provider_contract(\n"
                contract_arguments = {"provider_id": arguments["provider_id"], **reference}
                source += "".join(
                    f"        {key}={value!r},\n" for key, value in contract_arguments.items()
                )
                source += "    )\n"
            runtime.write_text(source)

        with patch.object(pins, "_write_memory_provider", side_effect=writer):
            self.fixture = pins._build_fixture(root)
        self.addCleanup(lambda: asyncio.run(self.fixture.mounted_runtime.stop()))
        storage = self.enterContext(select_core_storage(self.fixture.app_home))
        self.provider = storage.conversation_storage()
        self.owner = MemoryCorpusOwner(pins.MEMORY_PLUGIN_ID, "manager.scope")
        self.private = (
            self.fixture.app_home / "data" / "plugins" / pins.MEMORY_PLUGIN_ID / "plugin.sqlite3"
        )
        self.assertFalse(self.private.exists())
        self.manager = MemoryManagerService(
            app_home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.source_root,),
            mounted_runtime=self.fixture.mounted_runtime,
            provider_plugin_id=pins.MEMORY_PLUGIN_ID,
        )

    def query(self, **kwargs):
        return self.manager.query(
            MemoryItemsQueryRequest.from_payload({"schema_version": 1, "limit": 25, **kwargs})
        ).payload

    def request(self, item):
        return MemoryItemForgetRequest.from_payload(
            {
                "schema_version": 1,
                "action_id": str(uuid4()),
                "memory_id": item.memory_id,
                "memory_scope_id": self.owner.memory_scope_id,
                "expected_revision": item.revision,
            }
        )

    def test_actual_manager_lists_forgets_and_replays_without_private_database(self):
        facts = self.facts(owner=self.owner, count=2)
        self.publish(facts)
        self.assertEqual(len(self.query()["items"]), 2)
        self.assertEqual(len(self.query(search="SYNTHETIC MEMORY 1")["items"]), 1)
        request = self.request(facts[3][0])
        self.assertEqual(self.manager.forget(request).payload["outcome"], "forgotten")
        self.assertEqual(self.manager.forget(request).payload["outcome"], "forgotten")
        self.assertEqual(
            [item["memory_id"] for item in self.query()["items"]], [facts[3][1].memory_id]
        )
        self.assertFalse(self.private.exists())

    def test_actual_manager_defers_forget_during_rebuild_without_stable_receipt(self):
        facts = self.facts(owner=self.owner, count=1)
        self.publish(facts)
        request = self.request(facts[3][0])
        with self.provider.session() as session, session.transaction() as scope:
            job = session.runtime.create_job(job_type="memory.revectorize.v1", payload={})
            session.memory_corpus.set_write_fence(
                owner=self.owner, job_id=job.id, phase="building", scope=scope
            )
        self.assertEqual(
            self.manager.forget(request).payload["outcome"], "revectorization_in_progress"
        )
        self.assertEqual(len(self.query()["items"]), 1)
        with self.provider.session() as session, session.transaction() as scope:
            state = session.memory_corpus.forget_state(
                owner=self.owner,
                action=MemoryForgetAction(request.action_id, facts[3][0].memory_id, 1),
                scope=scope,
            )
            self.assertIsNone(state.replayed_outcome)
            session.memory_corpus.clear_write_fence(owner=self.owner, job_id=job.id, scope=scope)
        self.assertEqual(self.manager.forget(request).payload["outcome"], "forgotten")
        self.assertEqual(self.query()["items"], ())
        self.assertFalse(self.private.exists())

    def prepare(self, request):
        query = type(request) is MemoryItemsQueryRequest
        capability = "memory.items.query" if query else "memory.item.forget"
        prepared = _prepare_memory_provider_database(
            home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.source_root,),
            mounted_runtime=self.fixture.mounted_runtime,
            provider_id=pins.MEMORY_PLUGIN_ID + (".query" if query else ".forget"),
            capability_name=capability,
            operation_binding_digest=_operation_binding_digest(
                capability_name=capability,
                operation_nonce=str(uuid4()) if query else request.action_id,
            ),
        )
        return prepared, manager_corpus_binding(prepared, request)

    def test_manager_views_reject_wrong_purpose_and_substituted_plugin(self):
        facts = self.facts(owner=self.owner, count=1)
        self.publish(facts)
        query = MemoryItemsQueryRequest.from_payload({"schema_version": 1, "limit": 25})
        request = self.request(facts[3][0])
        for item in (query, request):
            prepared, binding = self.prepare(item)
            with _open_memory_provider_database(prepared, corpus_binding=binding) as operation:

                def wrong_purpose(view, is_query=item is query):
                    self.assertFalse(hasattr(view, "execute"))
                    self.assertFalse(hasattr(view, "owner"))
                    return view.forget_state() if is_query else view.query_items()

                with self.assertRaises(RuntimeError):
                    operation.provider_context.with_transaction(wrong_purpose)
            with (
                self.assertRaises(RuntimeError),
                _open_memory_provider_database(
                    prepared, corpus_binding=replace(binding, plugin_id="other-plugin")
                ),
            ):
                self.fail("Substituted plugin must not acquire storage")
        self.assertEqual(len(self.query()["items"]), 1)
        self.assertFalse(self.private.exists())
