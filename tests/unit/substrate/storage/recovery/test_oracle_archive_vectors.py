"""Exact native vector fingerprints used to verify Oracle Data Pump restoration."""

import importlib.util
import struct
import unittest
from array import array
from copy import deepcopy
from hashlib import sha256
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleArchiveVectorTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.oracle.database.catalog import vector_dimensions
        from branespace.data_layer.oracle.database.snapshot import _value

        self.dimensions, self.fingerprint = vector_dimensions, _value
        self.column = {"data_type": "VECTOR", "vector_info": "VECTOR(*,FLOAT32,DENSE)"}

    def test_exact_float32_bits_including_negative_zero_and_subnormal(self):
        bits = (0x00000000, 0x80000000, 0x00000001, 0x00800000, 0x7F7FFFFF, 0xBF000001)
        raw = struct.pack("<6I", *bits)
        native = array("f", struct.unpack("<6f", raw))
        self.assertEqual(self.fingerprint(native), b"V" + raw.hex().encode("ascii"))
        self.assertNotEqual(
            self.fingerprint(array("f", [0.0])), self.fingerprint(array("f", [-0.0]))
        )

    def test_native_dimension_bounds_and_fixed_width(self):
        for width in (1, 768, 1536, 8192):
            with self.subTest(width=width):
                native = array("f", [0.5] * width)
                self.assertEqual(len(self.fingerprint(native)), 1 + width * 8)
                fixed = {"data_type": "VECTOR", "vector_info": f"VECTOR({width},FLOAT32,DENSE)"}
                self.assertEqual(self.dimensions(fixed), width)

    def test_reject_nonfinite_wrong_precision_and_unbounded_native_values(self):
        cases = (
            array("f"),
            array("f", [0.0] * 8193),
            array("d", [0.5]),
            array("b", [1]),
            array("f", [float("nan")]),
            array("f", [float("inf")]),
            array("f", [-float("inf")]),
            [1.0],
            (1.0,),
        )
        for index, native in enumerate(cases):
            with self.subTest(index=index), self.assertRaises(CoreStorageUnavailable):
                self.fingerprint(native)

    def test_vector_catalog_requires_exact_dense_float32_metadata(self):
        self.assertIsNone(self.dimensions(self.column))
        for info in (
            None,
            "VECTOR(0,FLOAT32,DENSE)",
            "VECTOR(8193,FLOAT32,DENSE)",
            "VECTOR(*,FLOAT64,DENSE)",
            "VECTOR(*,FLOAT32,SPARSE)",
            "VECTOR(*,*,DENSE)",
            "VECTOR(03,FLOAT32,DENSE)",
            "VECTOR(*,FLOAT32,DENSE) trailing",
        ):
            with self.subTest(info=info), self.assertRaises(CoreStorageUnavailable):
                self.dimensions({"data_type": "VECTOR", "vector_info": info})

    def test_scalar_fingerprints_distinguish_native_types(self):
        from decimal import Decimal

        values = (None, "🧠", 17, Decimal("17"), b"17", -0.0, 0.0)
        self.assertEqual(len({self.fingerprint(value) for value in values}), len(values))


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleNativeSlotCatalogTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.oracle.database import catalog
        from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace

        self.catalog = catalog
        self.origin, self.current = str(uuid4()), str(uuid4())
        self.scope = "sha256:" + "a" * 64
        self.space = ModelEmbeddingVectorSpace.from_parts(
            provider_id="test.embedding",
            provider_plugin_id="test.model",
            provider_artifact_digest="sha256:" + "b" * 64,
            model_id="synthetic",
            revision_kind="immutable",
            revision_id="1",
            dimensions=3,
            query_preprocessing_id="q1",
            document_preprocessing_id="d1",
            normalization="unit_l2",
        )
        self.origins = [dict(scope_digest=self.scope, slot=0, origin_job_id=self.origin)]
        self.states = [
            dict(
                scope_digest=self.scope,
                slot=0,
                current_job_id=self.current,
                serving_revision=2,
                ready=1,
                lineage_id=self.origin,
                applied_epoch=3,
            )
        ]
        self.bindings = [
            dict(
                job_id=self.current,
                scope_digest=self.scope,
                slot=0,
                serving_revision=2,
                generation_scope=self.scope,
                lineage_id=self.origin,
                base_epoch=2,
                published_epoch=3,
            )
        ]
        self.manifest = dict(
            family="message",
            identity=self.origin,
            table="BNV_" + sha256(self.origin.encode("ascii")).hexdigest()[:24].upper(),
            vector_space=dict(self.space.payload),
            runtime_user="SYNTHETIC_RUNTIME",
            present=True,
            granted=True,
            indexed=True,
            partitions=None,
            request_digest="sha256:" + "c" * 64,
            scope_key=None,
            generation_pin=None,
            scope_digest=self.scope,
            slot=0,
        )

    def read(self, *, origins=None, states=None, bindings=None):
        values = (
            self.origins if origins is None else origins,
            self.states if states is None else states,
            self.bindings if bindings is None else bindings,
            [],
        )
        with patch.object(self.catalog, "rows", side_effect=values):
            return self.catalog._message_origins(object())

    def test_shared_origin_and_historical_bindings_are_not_extra_physical_layouts(self):
        older = dict(self.bindings[0], job_id=self.origin, serving_revision=1)
        self.assertEqual(
            self.read(bindings=[older, *self.bindings]), {self.origin: (self.scope, 0)}
        )
        self.catalog.validate_native_manifest([self.manifest])
        definition = self.catalog.native_definition(self.manifest)
        self.assertEqual(definition["key_columns"], ("SCOPE_DIGEST", "MESSAGE_ID"))
        self.assertEqual(len(definition["columns"]), 4)
        self.assertEqual(definition["foreign_keys"]["F"][0], "RELEVANCE_VECTOR_PAYLOADS")
        self.assertEqual(definition["foreign_keys"]["G"][0], "RELEVANCE_VECTOR_ARTIFACTS")

    def test_duplicate_physical_slot_and_ivf_metadata_cannot_enter_message_manifest(self):
        other = deepcopy(self.manifest)
        other["identity"] = str(uuid4())
        other["table"] = "BNV_" + sha256(other["identity"].encode("ascii")).hexdigest()[:24].upper()
        with self.assertRaises(CoreStorageUnavailable):
            self.catalog.validate_native_manifest(
                sorted([self.manifest, other], key=lambda v: v["table"])
            )
        for changes in (
            {"slot": 2},
            {"slot": True},
            {"partitions": 8},
            {"scope_digest": "unbound"},
        ):
            with self.subTest(changes=changes), self.assertRaises(CoreStorageUnavailable):
                self.catalog.validate_native_manifest([dict(self.manifest, **changes)])

    def test_memory_manifest_retains_its_existing_ivf_fields(self):
        memory = {
            key: value
            for key, value in self.manifest.items()
            if key not in {"scope_digest", "slot"}
        }
        memory.update(
            family="memory-rebuild", scope_key="a" * 64, generation_pin="generation1", partitions=8
        )
        memory["table"] = (
            "BMV_" + sha256(memory["identity"].encode("ascii")).hexdigest()[:24].upper()
        )
        self.assertEqual(self.catalog.validate_native_manifest([memory]), [memory])
        self.assertNotIn(
            "ARTIFACT_DIGEST",
            {item[0] for item in self.catalog.native_definition(memory)["columns"]},
        )

    def test_missing_foreign_and_future_bindings_fail_closed(self):
        for changes in (
            {"generation_scope": "sha256:" + "d" * 64},
            {"serving_revision": 3},
            {"scope_digest": "sha256:" + "d" * 64},
        ):
            with self.subTest(changes=changes), self.assertRaises(CoreStorageUnavailable):
                self.read(bindings=[dict(self.bindings[0], **changes)])
        with self.assertRaises(CoreStorageUnavailable):
            self.read(bindings=[])
        with self.assertRaises(CoreStorageUnavailable):
            self.read(states=[])
        with self.assertRaises(CoreStorageUnavailable):
            self.read(bindings=[*self.bindings, dict(self.bindings[0], job_id=self.origin)])

    def test_ready_frontier_is_exact_but_unready_catchup_may_retain_previous_frontier(self):
        for changes in ({"lineage_id": str(uuid4())}, {"applied_epoch": 2}, {"applied_epoch": 4}):
            with self.subTest(changes=changes), self.assertRaises(CoreStorageUnavailable):
                self.read(states=[dict(self.states[0], **changes)])
        pending = dict(self.states[0], ready=0, lineage_id=self.current, applied_epoch=0)
        self.assertEqual(self.read(states=[pending]), {self.origin: (self.scope, 0)})


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleHnswAuxiliaryCatalogTests(unittest.TestCase):
    def setUp(self):
        import json
        from pathlib import Path

        from branespace.data_layer.oracle.models import native_vector_indexes
        from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace

        self.module = native_vector_indexes
        self.native = json.loads(Path(__file__).with_name("oracle_hnsw_catalog.json").read_text())[
            "catalog"
        ]
        self.obj = dict(
            table=self.native["table"],
            vector_space=ModelEmbeddingVectorSpace.from_parts(
                provider_id="test.embedding",
                provider_plugin_id="test.model",
                provider_artifact_digest="sha256:" + "b" * 64,
                model_id="synthetic",
                revision_kind="immutable",
                revision_id="1",
                dimensions=768,
                query_preprocessing_id="q1",
                document_preprocessing_id="d1",
                normalization="unit_l2",
            ).payload,
        )

    def query(self, connection, sql, parameters=None):
        parameters = parameters or {}
        if "DBMS_METADATA.GET_XML" in sql:
            return dict(definition=self.native["get_xml"])
        if "SELECT USER " in sql:
            return dict(name=self.native["owner"])
        if "INSTR(table_name,:object_ids)>0" in sql:
            return tuple(
                dict(table_name=v["table_name"])
                for v in self.native["tables"]
                if v["table_name"].startswith("VECTOR$")
                and parameters["object_ids"] in v["table_name"]
            )[:4]
        if "FROM user_objects" in sql:
            values = [
                v
                for v in self.native["objects"]
                if v["object_name"] == parameters["name"] and v["object_type"] == parameters["kind"]
            ]
            return None if not values else dict(object_id=values[0]["object_id"])
        if "FROM all_constraints" in sql:
            return tuple(
                dict(
                    table_name=v["referenced_table"],
                    column_name=v["referenced_column"],
                    position=v["position"],
                )
                for v in self.native["references"]
            )
        source = {
            "user_part_tables": "partition_tables",
            "user_part_indexes": "partition_indexes",
            "user_part_key_columns": "partition_keys",
            "user_subpart_key_columns": "subpartition_keys",
            "user_tab_subpartitions": "subpartitions",
            "user_tables": "tables",
            "user_tab_cols": "columns",
            "user_triggers": "triggers",
            "user_tab_privs": "grants",
            "user_col_privs_made": "column_grants",
            "user_lobs": "lobs",
            "user_indexes": "indexes",
            "user_ind_columns": "index_columns",
            "user_constraints": "constraints",
            "user_cons_columns": "constraint_columns",
        }
        matched = next((v for k, v in source.items() if "FROM " + k + " " in sql), None)
        if matched is None:
            raise AssertionError("Unexpected catalog query")
        if matched == "partition_indexes":
            selected = self.native[matched]
        elif matched in ("partition_keys", "subpartition_keys"):
            selected = [v for v in self.native[matched] if v["name"] in parameters.values()]
        else:
            selected = [
                v for v in self.native.get(matched, ()) if v["table_name"] == parameters["name"]
            ]
        fields = sql.split("SELECT ", 1)[1].split(" FROM ", 1)[0].split(",")
        if fields == ["1"]:
            return tuple(selected)
        values = tuple({key: value[key] for key in fields} for value in selected)
        if matched == "constraint_columns":
            values = tuple(sorted(values, key=lambda v: (v["constraint_name"], v["position"] or 0)))
        return (
            (values[0] if values else None) if matched in ("tables", "partition_tables") else values
        )

    def inspect(self):
        with (
            patch.object(self.module, "row", side_effect=self.query),
            patch.object(self.module, "rows", side_effect=self.query),
        ):
            return self.module.hnsw_auxiliaries(object(), self.obj)

    def test_native_catalog_binds_only_three_exact_index_auxiliaries(self):
        self.assertEqual(self.inspect(), {v["table_name"] for v in self.native["tables"]})

    def test_rotated_row_map_retains_exact_shape_and_index_binding(self):
        import json

        for generation in (1, 9, 10):
            with self.subTest(generation=generation):
                original = deepcopy(self.native)
                self.native = json.loads(
                    json.dumps(original).replace(
                        "_0$HNSW_ROWID_VID", f"_{generation}$HNSW_ROWID_VID"
                    )
                )
                self.assertEqual(self.inspect(), {v["table_name"] for v in self.native["tables"]})
                self.native = original

    def test_missing_ambiguous_foreign_or_malformed_map_is_rejected(self):
        pristine = deepcopy(self.native)
        for kind in ("missing", "ambiguous", "foreign", "leading_zero", "overflow", "suffix"):
            self.native = deepcopy(pristine)
            table = next(
                v for v in self.native["tables"] if v["table_name"].endswith("ROWID_VID_MAP")
            )
            if kind == "missing":
                self.native["tables"].remove(table)
            elif kind == "ambiguous":
                self.native["tables"].append(
                    dict(table, table_name=table["table_name"].replace("_0$", "_9$"))
                )
            else:
                table["table_name"] = table["table_name"].replace(
                    "_0$",
                    {
                        "foreign": "_1_0$",
                        "leading_zero": "_09$",
                        "overflow": "_9223372036854775808$",
                        "suffix": "_9x$",
                    }[kind],
                )
            with self.subTest(kind=kind), self.assertRaises(CoreStorageUnavailable):
                self.inspect()

    def test_xml_cannot_rebind_native_object_ids_or_add_entities(self):
        original = self.native["get_xml"]
        base_id = next(
            v["object_id"]
            for v in self.native["objects"]
            if v["object_name"] == self.obj["table"] and v["object_type"] == "TABLE"
        )
        for text in (
            original.replace(
                f"<BASE_OBJ_NUM>{base_id}</BASE_OBJ_NUM>", "<BASE_OBJ_NUM>1</BASE_OBJ_NUM>"
            ),
            original.replace("<TYPE>HNSW</TYPE>", "<TYPE>IVF_FLAT</TYPE>"),
            "<!DOCTYPE hostile>" + original,
        ):
            with self.subTest(text=text[:20]), self.assertRaises(CoreStorageUnavailable):
                self.native["get_xml"] = text
                self.inspect()
        self.native["get_xml"] = original

    def test_changed_columns_constraints_or_reference_fail_closed(self):
        pristine = deepcopy(self.native)
        for kind in ("column", "missing_check", "reference", "foreign_owner"):
            self.native = deepcopy(pristine)
            if kind == "column":
                self.native["columns"][0]["data_type"] = "VARCHAR2"
            elif kind == "missing_check":
                self.native["constraints"].pop(0)
            elif kind == "reference":
                self.native["references"][0]["referenced_table"] = "UNRELATED"
            else:
                next(v for v in self.native["constraints"] if v["constraint_type"] == "R")[
                    "r_owner"
                ] = self.native["owner"]
            with self.subTest(kind=kind), self.assertRaises(CoreStorageUnavailable):
                self.inspect()

    def test_changed_partition_scheme_or_keys_fail_closed(self):
        pristine = deepcopy(self.native)
        for kind in ("type", "key", "index", "subpartition"):
            self.native = deepcopy(pristine)
            if kind == "type":
                self.native["partition_tables"][0]["partitioning_type"] = "HASH"
            elif kind == "key":
                self.native["partition_keys"][0]["column_name"] = "XCN"
            elif kind == "index":
                self.native["partition_indexes"][0]["locality"] = "GLOBAL"
            else:
                self.native["subpartitions"].append(
                    dict(table_name=self.native["partition_tables"][0]["table_name"])
                )
            with self.subTest(kind=kind), self.assertRaises(CoreStorageUnavailable):
                self.inspect()

    def test_added_indexes_triggers_or_grants_fail_closed(self):
        pristine = deepcopy(self.native)
        for kind in ("index", "trigger", "grant", "column_grant"):
            self.native = deepcopy(pristine)
            if kind == "index":
                self.native["indexes"].append(
                    dict(self.native["indexes"][0], index_name="UNEXPECTED")
                )
            else:
                key = {"trigger": "triggers", "grant": "grants", "column_grant": "column_grants"}[
                    kind
                ]
                self.native.setdefault(key, []).append(
                    dict(table_name=self.native["tables"][0]["table_name"])
                )
            with self.subTest(kind=kind), self.assertRaises(CoreStorageUnavailable):
                self.inspect()


if __name__ == "__main__":
    unittest.main()
