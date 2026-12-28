"""Archive geometry and role facts cannot choose arbitrary native objects."""

import unittest
from copy import deepcopy
from hashlib import sha256
from uuid import uuid4

from branespace.data_layer.oracle.database.catalog import validate_native_manifest
from branespace.data_layer.oracle.database.connection import _SUBSTRATE_TABLES
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.relevance.storage.test_message_vectors import vector_space


class OracleVectorManifestTests(unittest.TestCase):
    def objects(self):
        identity = str(uuid4())
        return [
            dict(
                family="message",
                identity=identity,
                table="BNV_" + sha256(identity.encode()).hexdigest()[:24].upper(),
                vector_space=dict(vector_space(768).payload),
                runtime_user="BRANE_RUNTIME",
                present=True,
                granted=True,
                indexed=True,
                partitions=None,
                scope_digest="sha256:" + "2" * 64,
                slot=0,
                request_digest="sha256:" + "1" * 64,
                scope_key=None,
                generation_pin=None,
            )
        ]

    def test_manifest_requires_exact_object_geometry_and_runtime(self):
        objects = self.objects()
        tables = list(_SUBSTRATE_TABLES) + [objects[0]["table"]]
        self.assertEqual(
            validate_native_manifest(objects, table_names=tables, runtime_user="BRANE_RUNTIME"),
            objects,
        )
        for changes in (
            {"table": "EVENTS"},
            {"table": "BNV_" + "a" * 24},
            {"identity": "x';DROP TABLE events;--"},
            {"family": "other"},
            {"runtime_user": "BRANE_RUNTIME;"},
            {"partitions": 8},
            {"partitions": 9},
            {"scope_digest": "foreign"},
            {"slot": 2},
            {"slot": False},
            {"partitions": True},
            {"indexed": 1},
            {"present": False},
            {"granted": False},
            {"extra": "grant all"},
            {"scope_key": "foreign"},
        ):
            with self.subTest(changes=changes), self.assertRaises(CoreStorageUnavailable):
                validate_native_manifest([{**objects[0], **changes}])
        with self.assertRaises(CoreStorageUnavailable):
            validate_native_manifest(objects, runtime_user="OTHER_RUNTIME")

    def test_duplicate_or_unaccounted_table_cannot_enter_manifest(self):
        objects = self.objects()
        for value, tables in (
            (objects * 2, list(_SUBSTRATE_TABLES) + [objects[0]["table"]]),
            (objects, list(_SUBSTRATE_TABLES)),
            ([], list(_SUBSTRATE_TABLES) + ["VECTOR$UNOWNED"]),
        ):
            with self.subTest(tables=tables[-1:]), self.assertRaises(CoreStorageUnavailable):
                validate_native_manifest(value, table_names=tables)

    def test_space_identity_and_dimensions_are_validated_before_ddl(self):
        original = self.objects()
        for change in (
            {"dimensions": 8193},
            {"dimensions": True},
            {"distance_metric": "euclidean"},
            {"schema_id": "unknown"},
        ):
            value = deepcopy(original)
            value[0]["vector_space"].update(change)
            with self.subTest(change=change), self.assertRaises(CoreStorageUnavailable):
                validate_native_manifest(value)

    def test_absent_native_effect_has_no_inferred_grant_or_index(self):
        value = self.objects()
        value[0].update(present=False, granted=False, indexed=False, partitions=None)
        self.assertEqual(
            validate_native_manifest(value, table_names=list(_SUBSTRATE_TABLES)), value
        )
        for change in (
            {"granted": True},
            {"indexed": True},
            {"indexed": True, "partitions": 8},
            {"partitions": 1},
        ):
            with self.subTest(change=change), self.assertRaises(CoreStorageUnavailable):
                validate_native_manifest([{**value[0], **change}])
