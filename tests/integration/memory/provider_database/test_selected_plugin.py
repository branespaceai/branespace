"""Actual plugin retention/recall with real selected databases and synthetic models.

Set BRANESPACE_MEMORY_PLUGIN_SOURCE to the Memory plugin source directory.
No installed runtime, account, grant or development home is changed.
"""

import base64
import importlib.util
import json
import os
import struct
import sys
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.memory.provider_databases.corpus_controller import (
    SelectedMemoryCorpusController,
)
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner, MemoryObservationIdentity
from tests.integration.relevance.storage.fixture import (
    MySQLVectorFixture,
    OracleVectorFixture,
    PostgreSQLVectorFixture,
    SQLiteVectorFixture,
    SQLServerVectorFixture,
)
from tests.integration.relevance.storage.test_message_vectors import vector_space
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED


@contextmanager
def plugin_source():
    configured = os.environ.get("BRANESPACE_MEMORY_PLUGIN_SOURCE")
    if not configured:
        raise unittest.SkipTest("Memory plugin source not configured")
    path = Path(configured) / "memory_runtime"
    name = "selected_memory_fixture_" + uuid4().hex
    spec = importlib.util.spec_from_file_location(
        name, path / "__init__.py", submodule_search_locations=[str(path)]
    )
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {name: module}):
        spec.loader.exec_module(module)
        yield importlib.import_module(name + ".selected_corpus")


class GenerationAccess:
    def __init__(self, test, operation, generation, space):
        self.test, self.generation, self.space = test, generation, space
        self.operation = operation
        self.prepared = None
        self.state = "empty" if generation is None else "active"
        self.desired_embedding_settings_revision = "settings-1" if generation is None else None
        self.confirmations = 0
        self.confirmed_in_transaction = False

    def _confirm_once(self):
        self.test.assertFalse(self.confirmed_in_transaction)
        self.confirmed_in_transaction = True
        self.confirmations += 1

    def confirm_current(self, **values):
        self._confirm_once()
        if self.generation is None:
            self.test.assertEqual(set(values.values()), {None})
        else:
            self.test.assertEqual(
                values,
                {
                    "generation_pin": self.generation.generation_pin,
                    "embedding_provider_id": self.space.payload["provider_id"],
                    "embedding_model_id": self.space.model_id,
                    "vector_space_schema_id": self.space.payload["schema_id"],
                    "vector_space_digest": self.space.digest,
                },
            )

    def prepare_initial(self, *, generation):
        self.operation.require_outside_transaction()
        self.test.assertIsNone(self.generation)
        self.test.assertIsNone(self.prepared)
        self.test.assertEqual(generation.vector_space, self.space)
        self.test.assertEqual(generation.desired_settings_revision, "settings-1")
        self.prepared = generation

    def confirm_established(self, **values):
        self._confirm_once()
        self.test.assertIsNone(self.generation)
        self.test.assertIsNotNone(self.prepared)
        self.test.assertEqual(values["generation_pin"], self.prepared.generation_pin)
        self.test.assertEqual(values["vector_space_digest"], self.space.digest)
        self.test.assertEqual(values["desired_embedding_settings_revision"], "settings-1")


class SelectedPluginContract:
    def facts(self):
        return (
            MemoryCorpusOwner("ai.branespace.memory.local_vector", str(uuid4())),
            MemoryObservationIdentity(str(uuid4()), "sha256:" + "a" * 64, str(uuid4())),
        )

    def generation(self, owner):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session.memory_corpus.snapshot(owner=owner).generation

    def operation(self, owner, observation, *, purpose, generation, exclusion=None):
        return SelectedMemoryCorpusController(
            storage_provider=self.provider,
            owner=owner,
            purpose=purpose,
            generation_pin=None if generation is None else generation.generation_pin,
            causal_exclusion_id=exclusion or observation.causal_exclusion_id,
            observation=observation if purpose == "observe" else None,
            require_authority=lambda: None,
        )

    def context(
        self,
        operation,
        owner,
        observation,
        generation,
        *,
        decision="retain",
        space=None,
        vector=None,
        proposition="Synthetic durable fact",
    ):
        space = space or vector_space(3)
        calls = []

        def embedding(*, text_inputs=("Synthetic query",)):
            operation.require_outside_transaction()
            calls.append("embed")
            raw = vector or struct.pack("<3f", 1.0, 0.0, 0.0)
            return SimpleNamespace(
                vector_space=space,
                payload={
                    "vectors": [{"data": base64.b64encode(raw).decode()} for _ in text_inputs]
                },
            )

        def inference(**_kwargs):
            operation.require_outside_transaction()
            calls.append("infer")
            value = {
                "decision": decision,
                "propositions": [proposition] if decision == "retain" else [],
            }
            return SimpleNamespace(
                outcome="complete", payload={"value_canonical_json": json.dumps(value)}
            )

        access = GenerationAccess(
            self, operation, generation, generation.vector_space if generation else space
        )

        def transaction(work):
            access.confirmed_in_transaction = False
            return operation.provider_context.with_transaction(work)

        return SimpleNamespace(
            memory_scope_id=owner.memory_scope_id,
            observation_id=observation.observation_id,
            operation_binding_digest=observation.operation_binding_digest,
            causal_exclusion_id=observation.causal_exclusion_id,
            embedding_generation=access,
            provider_database=SimpleNamespace(with_transaction=transaction),
            infer_retention_structured=inference,
            embed_documents=embedding,
            embed_query=embedding,
            calls=calls,
        )

    def retain(self, plugin, owner, observation, **kwargs):
        generation = self.generation(owner)
        with self.operation(
            owner, observation, purpose="observe", generation=generation
        ) as operation:
            context = self.context(operation, owner, observation, generation, **kwargs)
            result = plugin.observe_structured(
                SimpleNamespace(text_inputs=("Synthetic source",)), context
            )
        return result, context.calls

    def test_retention_replay_pin_recall_and_causal_exclusion(self):
        owner, observation = self.facts()
        with plugin_source() as plugin:
            result, calls = self.retain(plugin, owner, observation)
            self.assertEqual(result["disposition"], "retained")
            self.assertEqual(calls, ["infer", "embed"])
            # Replay deliberately confirms the model space, but never re-extracts.
            result, calls = self.retain(plugin, owner, observation)
            self.assertEqual(calls, ["embed"])
            generation = self.generation(owner)
            with self.operation(owner, observation, purpose="pin", generation=None) as operation:
                pin = operation.provider_context.with_transaction(
                    lambda view: plugin.resolve_active_generation(
                        SimpleNamespace(memory_scope_id=owner.memory_scope_id),
                        SimpleNamespace(provider_database=view),
                    )
                )
                self.assertEqual(pin["generation_pin"], generation.generation_pin)
            for exclusion, expected in (
                ("other", [{"text": "Synthetic durable fact"}]),
                (observation.causal_exclusion_id, []),
            ):
                with self.operation(
                    owner, observation, purpose="recall", generation=generation, exclusion=exclusion
                ) as operation:
                    context = self.context(operation, owner, observation, generation)
                    result = plugin.recall(None, context)
                self.assertEqual(result["items"], expected)
                self.assertEqual(context.calls, ["embed"])
        self.assertFalse((self.home / "data" / "plugins").exists())

    def test_decline_replay_performs_no_embedding(self):
        owner, observation = self.facts()
        with plugin_source() as plugin:
            result, calls = self.retain(plugin, owner, observation, decision="decline")
            self.assertEqual(result["disposition"], "declined")
            self.assertEqual(calls, ["infer"])
            result, calls = self.retain(plugin, owner, observation)
            self.assertEqual(result["disposition"], "declined")
            self.assertEqual(calls, [])
        self.assertIsNone(self.generation(owner))

    def test_mismatched_model_space_fails_without_second_retention(self):
        owner, observation = self.facts()
        with plugin_source() as plugin:
            self.retain(plugin, owner, observation)
            different = replace(observation, observation_id=str(uuid4()))
            with self.assertRaises(plugin.values.LocalVectorMemoryError):
                self.retain(
                    plugin,
                    owner,
                    different,
                    space=vector_space(2),
                    vector=struct.pack("<2f", 1.0, 0.0),
                )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            receipt = session.memory_corpus.read_receipt(
                owner=owner, observation_id=different.observation_id
            )
            self.assertEqual(receipt.disposition, "reserved")
            self.assertFalse(receipt.items)

    def test_scope_isolation_same_observation_ids(self):
        owner, observation = self.facts()
        with plugin_source() as plugin:
            self.retain(plugin, owner, observation)
            other = replace(owner, memory_scope_id=str(uuid4()))
            result, calls = self.retain(plugin, other, observation, decision="decline")
            self.assertEqual(result["disposition"], "declined")
            self.assertEqual(calls, ["infer"])
        self.assertIsNotNone(self.generation(owner))
        self.assertIsNone(self.generation(other))

    def test_recall_keeps_high_water_when_retention_commits_during_embedding(self):
        owner, observation = self.facts()
        with plugin_source() as plugin:
            self.retain(plugin, owner, observation)
            generation = self.generation(owner)
            with self.operation(
                owner, observation, purpose="recall", generation=generation, exclusion="other"
            ) as operation:
                context = self.context(operation, owner, observation, generation)
                embed = context.embed_query

                def concurrent_retention():
                    operation.require_outside_transaction()
                    newer = replace(observation, observation_id=str(uuid4()))
                    self.retain(plugin, owner, newer, proposition="Inserted after recall snapshot")
                    return embed()

                context.embed_query = concurrent_retention
                result = plugin.recall(None, context)
            self.assertEqual(result["items"], [{"text": "Synthetic durable fact"}])
            # The next operation can see the newly committed proposition.
            with self.operation(
                owner, observation, purpose="recall", generation=generation, exclusion="other"
            ) as operation:
                result = plugin.recall(
                    None, self.context(operation, owner, observation, generation)
                )
            self.assertEqual(
                {item["text"] for item in result["items"]},
                {"Synthetic durable fact", "Inserted after recall snapshot"},
            )


class SQLiteSelectedPluginTests(SelectedPluginContract, SQLiteVectorFixture, unittest.TestCase):
    pass


class PostgreSQLSelectedPluginTests(
    SelectedPluginContract, PostgreSQLVectorFixture, unittest.TestCase
):
    pass


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleSelectedPluginTests(SelectedPluginContract, OracleVectorFixture, unittest.TestCase):
    pass


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLSelectedPluginTests(SelectedPluginContract, MySQLVectorFixture, unittest.TestCase):
    pass


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerSelectedPluginTests(
    SelectedPluginContract, SQLServerVectorFixture, unittest.TestCase
):
    pass
