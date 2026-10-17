"""Untrusted archive metadata remains inert, bounded and exact before native entry."""

import io
import json
import time
import unittest
from hashlib import sha256

from branespace.data_layer.postgresql.database.archive_envelope import (
    MAGIC,
    MAX_MANIFEST,
    pack,
    unpack,
)
from branespace.data_layer.postgresql.database.native_catalog import validate_manifest
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


class NativeArchiveManifestTests(unittest.TestCase):
    def objects(self):
        return [
            dict(
                family="message",
                identity="synthetic-job",
                table="bnv_" + sha256(b"synthetic-job").hexdigest()[:24],
                dimensions=768,
                extension_schema="vector_extension",
                extension_version="0.8.7",
                runtime_user="core_runtime",
                present=True,
                granted=True,
                indexed=True,
                request_digest="sha256:" + "1" * 64,
            )
        ]

    def test_exact_manifest_and_native_bytes_roundtrip(self):
        envelope, native = io.BytesIO(), io.BytesIO()
        payload = b"PGDMP\x00\x01synthetic native bytes"
        pack(io.BytesIO(payload), envelope, self.objects(), time.monotonic() + 5)
        self.assertEqual(
            unpack(envelope, native, time.monotonic() + 5),
            {"native_vectors": self.objects(), "record_fields": []},
        )
        self.assertEqual(native.read(), payload)

    def test_metadata_cannot_choose_sql_identifiers_or_expand_runtime_access(self):
        for changes in (
            {"table": "events"},
            {"table": "bnv_" + "a" * 24},
            {"runtime_user": "role; DROP TABLE events"},
            {"extension_schema": "public;"},
            {"dimensions": 2001},
            {"dimensions": True},
            {"indexed": 1},
            {"present": False},
            {"extra": "grant all"},
            {"extension_version": "unqualified"},
        ):
            with self.subTest(changes=changes), self.assertRaises(CoreStorageUnavailable):
                validate_manifest([{**self.objects()[0], **changes}])
        with self.assertRaises(CoreStorageUnavailable):
            validate_manifest(self.objects(), runtime_user="different_runtime")

    def test_manifest_is_bound_to_the_fingerprint_object_set(self):
        obj = self.objects()[0]
        validate_manifest([obj], table_names=["events", obj["table"]], runtime_user="core_runtime")
        for objects, tables in (
            ([obj], ["events"]),
            ([], [obj["table"]]),
            ([obj, obj], [obj["table"]]),
        ):
            with self.subTest(objects=objects), self.assertRaises(CoreStorageUnavailable):
                validate_manifest(objects, table_names=tables)

    def test_unsupported_truncated_and_oversized_envelopes_refuse_before_copy(self):
        for value in (
            b"PGDMP",
            MAGIC,
            MAGIC + (MAX_MANIFEST + 1).to_bytes(4, "big"),
            MAGIC + (100).to_bytes(4, "big") + b"[]",
            MAGIC + (4).to_bytes(4, "big") + b"null",
        ):
            target = io.BytesIO()
            with self.subTest(value=value[:40]), self.assertRaises(CoreStorageUnavailable):
                unpack(io.BytesIO(value), target, time.monotonic() + 5)
            self.assertEqual(target.getvalue(), b"")

    def test_ambiguous_json_and_noncanonical_metadata_refuse_before_copy(self):
        raw = json.dumps({"native_vectors": self.objects(), "record_fields": []}).encode()
        duplicate = raw.replace(b'"family": "message"', b'"family": "message", "family": "message"')
        for value in (raw, duplicate):
            target = io.BytesIO()
            with self.assertRaises(CoreStorageUnavailable):
                unpack(
                    io.BytesIO(MAGIC + len(value).to_bytes(4, "big") + value),
                    target,
                    time.monotonic() + 5,
                )
            self.assertEqual(target.getvalue(), b"")

    def test_copy_does_not_outlive_its_deadline(self):
        with self.assertRaises(CoreStorageUnavailable):
            pack(io.BytesIO(b"PGDMP"), io.BytesIO(), [], time.monotonic() - 1)


class NativeRecordArchiveManifestTests(unittest.TestCase):
    def records(self):
        table = "dr_" + "a" * 52
        return [
            {
                "layout_digest": "sha256:" + "a" * 64,
                "catalog_digest": "sha256:" + "b" * 64,
                "runtime_user": "core_runtime",
                "tables": [table],
                "functions": [table + "_mf"],
                "triggers": [[table, table + "_m"]],
                "constraints": [["p", table, table + "_pkey"]],
                "indexes": [table + "_pkey"],
            }
        ]

    def test_record_manifest_and_native_payload_round_trip(self):
        envelope, native = io.BytesIO(), io.BytesIO()
        pack(
            io.BytesIO(b"PGDMP-synthetic"),
            envelope,
            [],
            time.monotonic() + 5,
            records=self.records(),
        )
        self.assertEqual(
            unpack(envelope, native, time.monotonic() + 5),
            {"native_vectors": [], "record_fields": self.records()},
        )
        self.assertEqual(native.read(), b"PGDMP-synthetic")

    def test_record_archive_cannot_retarget_core_tables_functions_or_runtime_role(self):
        from branespace.data_layer.postgresql.extensions.record_recovery import (
            validate_manifest as validate_records,
        )

        for changes in (
            {"tables": ["events"]},
            {"functions": ["unsafe"]},
            {"runtime_user": "role;DROP"},
            {"tables": [["nested"]]},
            {"triggers": [["events", "trigger"]]},
            {"extra": "CREATE TABLE"},
        ):
            with self.subTest(changes=changes), self.assertRaises(CoreStorageUnavailable):
                validate_records([{**self.records()[0], **changes}])
        with self.assertRaises(CoreStorageUnavailable):
            validate_records(self.records(), runtime_user="another_role")
        with self.assertRaises(CoreStorageUnavailable):
            validate_records(self.records(), table_names=["events"])
