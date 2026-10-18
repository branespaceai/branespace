"""Exact native vector fingerprints used to verify Oracle Data Pump restoration."""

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


if __name__ == "__main__":
    unittest.main()
