"""Exact float32 archive custody and rejection before native replacement."""

import importlib.util
import struct
import unittest
from array import array

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleArchiveVectorTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.oracle.database.catalog import vector_dimensions
        from branespace.data_layer.oracle.database.snapshot import _value
        from branespace.data_layer.oracle.runtime.archive import _decode, _encode

        self.dimensions, self.fingerprint = vector_dimensions, _value
        self.decode, self.encode = _decode, _encode
        self.column = {"data_type": "VECTOR", "vector_info": "VECTOR(*,FLOAT32,DENSE)"}

    def test_exact_float32_bits_including_negative_zero_and_subnormal(self):
        bits = (0x00000000, 0x80000000, 0x00000001, 0x00800000, 0x7F7FFFFF, 0xBF000001)
        raw = struct.pack("<6I", *bits)
        native = array("f", struct.unpack("<6f", raw))
        encoded = self.encode(native)
        self.assertEqual(encoded, ["V", raw.hex()])
        restored = self.decode(encoded, self.column)
        self.assertEqual(restored.typecode, "f")
        self.assertEqual(struct.pack("<6f", *restored), raw)
        self.assertEqual(self.fingerprint(native), self.fingerprint(restored))
        self.assertNotEqual(self.encode(array("f", [0.0])), self.encode(array("f", [-0.0])))

    def test_native_dimension_bounds_and_fixed_width(self):
        for width in (1, 768, 1536, 8192):
            with self.subTest(width=width):
                native = array("f", [0.5] * width)
                encoded = self.encode(native)
                fixed = {"data_type": "VECTOR", "vector_info": f"VECTOR({width},FLOAT32,DENSE)"}
                self.assertEqual(self.decode(encoded, fixed), native)
                self.assertEqual(self.decode(encoded, self.column), native)
        with self.assertRaises(CoreStorageUnavailable):
            self.decode(self.encode(array("f", [1.0])), fixed)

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
                self.encode(native)

    def test_reject_noncanonical_malformed_nonfinite_and_oversized_archive_values(self):
        cases = (
            "",
            "00",
            "0" * 9,
            "xyz00000",
            "0000803F",
            "0000803f ",
            "0000 803f",
            "0000807f",
            "0100807f",
            "000080ff",
            "0" * 65_544,
        )
        for index, text in enumerate(cases):
            with self.subTest(index=index), self.assertRaises(CoreStorageUnavailable):
                self.decode(["V", text], self.column)
        for value in (["V"], ["V", 1], {"V": "0000803f"}, ["X", "0000803f"]):
            with self.subTest(value=value), self.assertRaises(CoreStorageUnavailable):
                self.decode(value, self.column)

    def test_vector_tag_cannot_be_reinterpreted_as_another_native_type(self):
        for kind in ("RAW", "CLOB", "NUMBER", "BINARY_DOUBLE", "VARCHAR2"):
            with self.subTest(kind=kind), self.assertRaises(CoreStorageUnavailable):
                self.decode(["V", "0000803f"], {"data_type": kind})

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

    def test_existing_scalar_tags_retain_exact_values(self):
        from decimal import Decimal

        for value, kind in (
            (None, "CLOB"),
            ("🧠", "CLOB"),
            (17, "NUMBER"),
            (Decimal("1.125"), "NUMBER"),
            (b"\0\xff", "RAW"),
            (-0.0, "BINARY_DOUBLE"),
        ):
            with self.subTest(kind=kind):
                encoded = self.encode(value)
                self.assertEqual(self.encode(self.decode(encoded, {"data_type": kind})), encoded)


if __name__ == "__main__":
    unittest.main()
