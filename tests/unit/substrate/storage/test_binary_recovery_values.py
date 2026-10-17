"""Binary vector bytes are opaque recovery facts, never text or decoded floats."""

import struct
import unittest

from branespace.data_layer.mysql.runtime.archive import _decode, _encode
from branespace.data_layer.postgresql.database.catalog import supported_value_type
from branespace.data_layer.postgresql.database.snapshot import _value
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


class BinaryRecoveryValueTests(unittest.TestCase):
    def test_postgresql_fingerprint_separates_binary_text_null_and_numeric_values(self):
        values = (None, b"", "", 0, b"0", "0", b"\x00", b"\xff")
        self.assertEqual(len({_value(value) for value in values}), len(values))
        for dimensions in (3, 1536, 8192):
            raw = struct.pack("<" + str(dimensions) + "f", 1.0, -0.0, *([0.0] * (dimensions - 2)))
            self.assertEqual(_value(raw), b"X" + raw.hex().encode("ascii"))
            self.assertNotEqual(_value(raw), _value(raw.replace(b"\x80", b"\x00", 1)))
        with self.assertRaises(CoreStorageUnavailable):
            _value(bytearray(b"not an admitted driver value"))

    def test_mysql_blob_round_trip_is_byte_exact_for_all_octets_and_vector_widths(self):
        values = [b"", bytes(range(256))]
        values += [
            struct.pack("<" + str(size) + "f", 1.0, -0.0, *([0.0] * (size - 2)))
            for size in (3, 1536, 8192)
        ]
        for raw in values:
            for kind in ("blob", "longblob"):
                self.assertEqual(_decode(_encode(raw), {"data_type": kind}), raw)
        for value in (
            ["X", "Ff"],
            ["X", "00 01"],
            ["X", "0"],
            ["S", "00"],
            ["X", "gg"],
            ["X", 0],
            ["X", "00", "extra"],
        ):
            with self.subTest(value=value), self.assertRaises(CoreStorageUnavailable):
                _decode(value, {"data_type": "blob"})
        with self.assertRaises(CoreStorageUnavailable):
            _decode(["X", "00"], {"data_type": "mediumblob"})

    def test_postgresql_native_text_typmods_are_recognized_without_domain_or_type_aliases(self):
        for name in ("text", "bytea", "character varying(36)", "character varying(2048)"):
            self.assertTrue(supported_value_type(name))
        for name in (
            "character varying(0)",
            "character varying(-1)",
            "character varying(01)",
            "character varying(36)[]",
            '"character varying(36)"',
            "custom.domain",
            "jsonb",
        ):
            self.assertFalse(supported_value_type(name))
