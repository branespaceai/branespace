"""Shared transport and persistence checks for capability policy HTTP endpoints."""

import asyncio
import json
from contextlib import closing, contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError


class CapabilityPolicyHttpContract:
    """Concrete cases supply their own policy values, endpoint, client and storage."""

    def put(self, values, revision=None):
        return self.client.put(
            self.path, headers=self.headers, json={"expected_revision": revision, "policy": values}
        )

    def events(self):
        with closing(connect_readonly_database(database_path(self.home))) as db:
            return tuple(
                db.execute(
                    "SELECT event_type, payload_json FROM events "
                    "WHERE event_type = 'kernel.setting.set' ORDER BY sequence"
                )
            )

    def assert_unknown(self, response):
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], self.unknown_detail)

    def assert_committed_unknown(self, response):
        self.assert_unknown(response)
        self.assertEqual(len(self.events()), 1)
        self.assertEqual(
            self.client.get(self.path, headers=self.headers).json()["policy"], self.custom
        )

    def assert_save_and_replace(self, inspect_fresh, *, scope_id, key):
        self.assertEqual(self.events(), ())
        saved = self.put(self.custom)
        self.assertEqual(saved.status_code, 200, saved.text)
        revision = saved.json()["revision"]
        self.assertGreater(revision, 0)
        recovered = inspect_fresh()
        self.assertEqual((recovered.revision, recovered.policy), (revision, self.custom))
        self.assertEqual(self.put(self.baseline).status_code, 409)
        self.assertEqual(self.put(self.custom, revision).json(), saved.json())
        self.assertEqual(len(self.events()), 1)
        replaced = self.put(self.baseline, revision)
        self.assertEqual(replaced.status_code, 200)
        self.assertGreater(replaced.json()["revision"], revision)
        self.assertEqual([row[0] for row in self.events()], ["kernel.setting.set"] * 2)
        payload = json.loads(self.events()[-1][1])
        self.assertEqual(
            payload,
            {
                "scope_type": "capability_policy",
                "scope_id": scope_id,
                "key": key,
                "value": self.baseline,
            },
        )

    def put_with_lost_commit_acknowledgement(self):
        real_transaction = SQLiteUnitOfWork.transaction

        @contextmanager
        def uncertain(unit, *, defer_unstarted: bool = False):
            with real_transaction(unit, defer_unstarted=defer_unstarted) as scope:
                yield scope
            raise TransactionCommitOutcomeUnknownError("synthetic acknowledgement lost")

        with patch.object(SQLiteUnitOfWork, "transaction", uncertain):
            response = self.put(self.custom)
        self.assert_unknown(response)
        self.assertEqual(len(self.events()), 1)

    def assert_lost_projection(self, target, operation):
        def lost_projection(**arguments):
            result = operation(**arguments)
            return SimpleNamespace(revision=result.revision, policy=None)

        with patch(target, side_effect=lost_projection):
            response = self.put(self.custom)
        self.assert_unknown(response)
        self.assertEqual(
            self.client.get(self.path, headers=self.headers).json()["policy"], self.custom
        )
        self.assertEqual(len(self.events()), 1)

    def assert_policy_schema(self, schema_for, from_value, *, max_integer, field):
        response = self.client.get(self.path, headers=self.headers)
        schema = response.json()["policy_schema"]
        self.assertEqual(schema, schema_for())
        self.assertEqual(schema["type"], "object")
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(set(schema["required"]), set(self.baseline))
        self.assertEqual(set(schema["properties"]), set(self.baseline))
        for name, definition in schema["properties"].items():
            self.assertEqual(set(definition), {"type", "title", "description", "minimum"})
            self.assertEqual(definition["type"], "integer")
            self.assertTrue(definition["title"])
            self.assertTrue(definition["description"])
            for value in (definition["minimum"], self.custom[name], max_integer):
                values = self.baseline | {name: value}
                self.assertEqual(from_value(values).value(), values)
            for value in (
                definition["minimum"] - 1,
                max_integer + 1,
                True,
                float(definition["minimum"]),
            ):
                values = self.baseline | {name: value}
                with self.subTest(name=name, value=value):
                    with self.assertRaises(ValueError):
                        from_value(values)
                    self.assertEqual(self.put(values).status_code, 422)

        modified = schema_for()
        modified["properties"][field]["maximum"] = 100_000
        self.assertEqual(schema_for(), schema)
        self.assertEqual(
            self.client.get(self.path, headers=self.headers).json()["policy_schema"], schema
        )
        self.assertEqual(
            self.client.put(
                self.path,
                headers=self.headers,
                json={
                    "expected_revision": None,
                    "policy": self.baseline,
                    "policy_schema": modified,
                },
            ).status_code,
            422,
        )
        self.assertEqual(self.put(self.baseline | {"policy_schema": modified}).status_code, 422)
        self.assertEqual(self.events(), ())
        self.assertEqual(self.put(self.custom).json()["policy_schema"], schema)

    def test_authority_precedes_body_and_nonclosed_transport_is_rejected(self):
        with patch.object(
            self.endpoint, "replace", side_effect=AssertionError("untrusted dispatch")
        ):
            self.assertEqual(self.client.put(self.path, content="x" * 20_000).status_code, 401)
        self.assertEqual(
            self.client.get(self.path + "?scope_id=other", headers=self.headers).status_code, 422
        )
        self.assertEqual(
            self.client.request("GET", self.path, headers=self.headers, content="{}").status_code,
            422,
        )
        response = self.client.put(
            self.path,
            headers=self.headers | {"Idempotency-Key": "unaccepted"},
            json={"expected_revision": None, "policy": self.baseline},
        )
        self.assertEqual(response.status_code, 422)
        raw = json.dumps({"expected_revision": None, "policy": self.baseline})
        duplicate = raw.replace(
            '"expected_revision": null', '"expected_revision": null, "expected_revision": 1'
        )
        self.assertEqual(
            self.client.put(self.path, headers=self.headers, content=duplicate).status_code, 400
        )
        self.assertEqual(
            self.client.put(self.path, headers=self.headers, content="x" * 20_000).status_code, 413
        )
        self.assertEqual(self.events(), ())

    def test_invalid_write_acknowledgement_stays_unknown(self):
        saved = self.put(self.baseline).json()
        self.assertIsInstance(saved["revision"], int)
        with patch.object(
            self.endpoint,
            "replace",
            return_value=SimpleNamespace(revision=None, policy=self.baseline),
        ):
            response = self.put(self.baseline, saved["revision"])
        self.assert_unknown(response)
        self.assertEqual(len(self.events()), 1)

    def test_cancelled_write_acknowledgement_stays_unknown(self):
        operation = self.endpoint.replace

        def cancelled_after_commit(**arguments):
            operation(**arguments)
            raise asyncio.CancelledError

        with patch.object(self.endpoint, "replace", side_effect=cancelled_after_commit):
            response = self.put(self.custom)
        self.assert_committed_unknown(response)
