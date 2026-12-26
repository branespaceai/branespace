"""Shared expectations for selected catalog continuity on every storage backend."""

import json
from importlib import import_module
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.tools.remote.catalog import (
    McpCatalogReadResponse,
)
from branespace.kernel.domain.tools.remote.operations import (
    CATALOG_EVENTS,
    CatalogOperationRecord,
    catalog_observed_fact,
)
from branespace.kernel.ports.tools.catalog_operations import (
    CatalogObservationChanged,
    CatalogPersistenceUnavailable,
)
from tests.support.extensions.catalog_graph import write_graph_fixture


def definition(identity, description="Selected definition"):
    schema = AgentToolArgumentsSchema(
        {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        }
    )
    return {
        "remote_tool_id": identity,
        "public_name": "Example",
        "public_description": description,
        "arguments_schema_canonical_json": schema.canonical_json,
        "arguments_schema_digest": schema.digest,
    }


def selected(definitions):
    response = McpCatalogReadResponse.from_definitions(definitions)
    return tuple(
        (item["remote_tool_id"], item["definition_digest"])
        for item in json.loads(response.payload["catalog_canonical_json"])
    )


class SelectedCatalogEquivalenceContract:
    def test_selected_catalog_ignores_unselected_add_remove_and_change(self):
        self.prepare()
        chosen, other = definition("chosen"), definition("other")
        original, revision = self.observe(definitions=(chosen, other))
        for definitions in (
            (chosen,),
            (chosen, definition("other", "Changed unselected")),
            (chosen, other, definition("new")),
        ):
            self.fresh_record()
            refreshed, latest = self.observe(definitions=definitions)
            self.assertEqual(
                self.read(
                    "saved_observation_with_readiness",
                    revision,
                    selected_definitions=selected([chosen]),
                ),
                (original, latest, refreshed),
            )
        # Whole-catalog consumers retain their earlier stricter contract.
        with self.assertRaises(CatalogObservationChanged):
            self.read("require_observation_current", original)
        # The contract's largest set is one acquisition, including native
        # drivers whose ordinary short string binds stop at 4 KiB.
        full = [definition(f"tool_{index:03}") for index in range(128)]
        self.fresh_record()
        wide, wide_revision = self.observe(definitions=full)
        self.fresh_record()
        refreshed, latest = self.observe(definitions=full)
        self.assertEqual(
            self.read(
                "saved_observation_with_readiness",
                wide_revision,
                selected_definitions=selected(full),
            ),
            (wide, latest, refreshed),
        )

    def test_selected_catalog_change_and_removal_survive_change_back(self):
        self.prepare()
        chosen = definition("chosen")
        original, revision = self.observe(definitions=(chosen,))
        self.fresh_record()
        self.observe(definitions=(definition("chosen", "Changed permission-relevant description"),))
        self.fresh_record()
        self.observe(definitions=(chosen,))
        with self.assertRaises(CatalogObservationChanged):
            self.read(
                "saved_observation_with_readiness",
                revision,
                selected_definitions=selected([chosen]),
            )
        # A new reviewed selection may start a new lineage; removal then also
        # permanently invalidates that newly selected lineage.
        reviewed_revision = self.events()[-1].sequence
        self.fresh_record()
        self.observe()
        self.fresh_record()
        self.observe(definitions=(chosen,))
        with self.assertRaises(CatalogObservationChanged):
            self.read(
                "saved_observation_with_readiness",
                reviewed_revision,
                selected_definitions=selected([chosen]),
            )
        self.assertEqual(self.read("historical_observation_at", revision), original)

    def test_selected_catalog_rejects_legacy_mismatch(self):
        self.prepare()
        chosen = definition("chosen")
        original, revision = self.observe(definitions=(chosen,))
        with self.reopen().session(readonly=True) as storage:
            module = import_module(type(storage.catalog_operations).observe.__module__)
        create = module.catalog_observed_fact

        def legacy(*args, **kwargs):
            fact = create(*args, **kwargs)
            return {
                key: (1 if key == "schema_version" else value)
                for key, value in fact.items()
                if key not in {"tool_definition_digests", "tool_inventory_digest"}
            }

        self.fresh_record()
        with patch.object(module, "catalog_observed_fact", side_effect=legacy):
            self.observe(definitions=(chosen, definition("unselected")))
        self.fresh_record()
        self.observe(definitions=(chosen,))
        with self.assertRaises(CatalogObservationChanged):
            self.read(
                "saved_observation_with_readiness",
                revision,
                selected_definitions=selected([chosen]),
            )
        self.assertEqual(self.read("historical_observation_at", revision), original)

    def _corrupt_catalog_between_valid_observations(
        self, revision, definitions, change, *, append_valid=True
    ):
        class RollbackFixture(Exception):
            pass

        with (
            self.assertRaises(RollbackFixture),
            self.reopen().session() as storage,
            storage.transaction() as scope,
        ):
            store = storage.catalog_operations
            original = store.historical_observation_at(revision)
            head = storage.events.head_sequence()

            def dispatched():
                record = CatalogOperationRecord(
                    dict(self.record.payload)
                    | {
                        "operation_id": str(uuid4()),
                        "nonce": str(uuid4()),
                    }
                )
                return store.mark_dispatch_started(
                    scope=scope,
                    expected=store.reserve(scope=scope, record=record),
                    dispatched_at_epoch_ms=1_000_001,
                )

            response = McpCatalogReadResponse.from_definitions(definitions)
            fact = catalog_observed_fact(
                dispatched(),
                response=response,
                observed_at_epoch_ms=1_000_002,
                response_admission_digest=None,
            )
            fact.update(change(fact))
            later = (
                catalog_observed_fact(
                    dispatched(),
                    response=response,
                    observed_at_epoch_ms=1_000_002,
                    response_admission_digest=None,
                )
                if append_valid
                else None
            )
            # Adversarial storage fixture bypasses the closed catalog writer;
            # a later valid observation must not hide this malformed fact.
            for value in (fact, later) if later is not None else (fact,):
                statement = (
                    "INSERT INTO events(id,event_type,actor_id,source,payload_json,created_at) "
                    "SELECT ?,?,actor_id,source,?,created_at FROM events WHERE sequence=?"
                )
                values = (
                    str(uuid4()),
                    CATALOG_EVENTS[2],
                    json.dumps(value, separators=(",", ":")),
                    storage.events.head_sequence(),
                )
                if type(storage.transactions).__module__.split(".")[2] == "postgresql" and any(
                    type(item) is str and "\0" in item for item in value["tool_definition_digests"]
                ):
                    from psycopg.errors import UntranslatableCharacter

                    # The canonical event's generated JSONB columns reject NUL
                    # at insertion, before this corrupted state can exist.
                    with self.assertRaises(UntranslatableCharacter):
                        write_graph_fixture(storage, statement, values)
                    raise RollbackFixture
                write_graph_fixture(storage, statement, values)
            with patch.object(store, "get", wraps=store.get) as get:
                with self.assertRaises(CatalogPersistenceUnavailable):
                    store.saved_observation_with_readiness(
                        revision, selected_definitions=selected([definitions[0]])
                    )
                # Require this malformed intermediate to be the first rejected
                # journal, rather than merely failing the later fixture graph.
                if type(fact["schema_version"]) is float:
                    # The bounded JSON decoder rejects this primitive before
                    # it can obtain a conflicting operation locator.
                    self.assertEqual(get.call_count, 1)
                else:
                    self.assertEqual(get.call_args.args, (fact["operation_id"],))
            raise RollbackFixture
        self.assertEqual(self.events()[-1].sequence, head)
        self.assertEqual(self.read("historical_observation_at", revision), original)

    def test_selected_catalog_rejects_malformed_intermediate_inventory(self):
        self.prepare()
        definitions = [definition("chosen"), definition("other")]
        _, revision = self.observe(definitions=definitions)
        chosen_hash = selected([definitions[0]])[0][1]
        changes = (
            lambda fact: {
                "tool_definition_digests": list(reversed(fact["tool_definition_digests"]))
            },
            lambda fact: {"tool_definition_digests": [chosen_hash] * 2},
            lambda fact: {"tool_definition_digests": [7, chosen_hash]},
            lambda fact: {
                "tool_definition_digests": ["sha256:" + "1" * 31 + "\0" + "1" * 32, chosen_hash]
            },
            lambda fact: {"accepted_count": "2"},
            lambda fact: {"schema_version": 2.0},
        )
        for change in changes:
            with self.subTest(change=changes.index(change)):
                self._corrupt_catalog_between_valid_observations(revision, definitions, change)

    def test_selected_catalog_rejects_latest_inventory_checksum(self):
        self.prepare()
        chosen = definition("chosen")
        _, revision = self.observe(definitions=(chosen,))
        self._corrupt_catalog_between_valid_observations(
            revision,
            [chosen],
            lambda fact: {"tool_inventory_digest": "sha256:" + "0" * 64},
            append_valid=False,
        )
