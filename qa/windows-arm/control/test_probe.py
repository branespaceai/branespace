import ctypes as C
import importlib.util
import io
from copy import deepcopy
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location(
    "measured_control", Path(__file__).with_name("probe.py")
)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


def valid_emulated():
    return {
        "architecture": {
            "ok": True,
            "value": {
                "native": 0xAA64,
                "reportedProcess": 0,
                "exe": 0x8664,
                "abi": "win-amd64",
                "bits": 64,
                "version": [3, 14, 8],
                "osBuild": 26200,
                "productType": 1,
            },
        },
        "stdlib": {"ok": True, "value": {"PE": {"_sqlite3": 0x8664, "_ssl": 0x8664}}},
        "runtime": {"ok": True},
        "emulation": {"ok": True, "value": {"hresult": 0, "userModeEnabled": True}},
        "userContext": {"ok": False},
        "originalObserver": {"ok": False},
    }


class ControlTests(unittest.TestCase):
    def test_legacy_observer_failure_retains_the_exact_original_source_line(self):
        result = probe.measure(lambda: probe.original.image_machine(io.BytesIO(b"not a PE")))
        self.assertFalse(result["ok"])
        self.assertEqual(result["errorType"], "ValueError")
        self.assertEqual(
            [x["function"] for x in result["where"][-2:]], ["image_machine", "require"]
        )
        self.assertEqual(result["where"][-2]["file"], "original.py")
        self.assertIn(
            "require(stream.read(2)",
            (Path(__file__).with_name("original.py"))
            .read_text()
            .splitlines()[result["where"][-2]["line"] - 1],
        )

    def test_native_four_byte_token_uses_an_ordinary_non_null_output(self):
        calls = []

        def native(_, kind, out, size, read):
            self.assertEqual(kind, 18)
            self.assertEqual(size, 4)
            calls.append(kind)
            C.cast(out, C.POINTER(C.c_uint32)).contents.value = 2
            C.cast(read, C.POINTER(C.c_uint32)).contents.value = 4
            return 1

        self.assertEqual(probe.token_dword(native, 0, 18, lambda: OSError(5)), 2)
        self.assertEqual(calls, [18])

    def test_native_token_refusal_and_malformed_dword_never_report_success(self):
        with self.assertRaises(PermissionError):
            probe.token_dword(lambda *a: 0, 0, 18, lambda: PermissionError(5))
        with self.assertRaises(ValueError):
            probe.token_dword(lambda *a: 1, 0, 18, lambda: PermissionError(5))

    def test_native_attribute_and_emulated_amd64_are_independent_of_uac(self):
        row = valid_emulated()
        self.assertTrue(probe.accepted("amd64", row))
        for field, bad in [
            ("exe", 0xAA64),
            ("native", 0x8664),
            ("bits", 32),
            ("productType", 3),
            ("osBuild", 22000),
            ("abi", "win-arm64"),
        ]:
            case = deepcopy(row)
            case["architecture"]["value"][field] = bad
            self.assertFalse(probe.accepted("amd64", case))
        for value in (False, None):
            case = deepcopy(row)
            case["emulation"]["value"]["userModeEnabled"] = value
            self.assertFalse(probe.accepted("amd64", case))
        for stage in ("runtime", "emulation", "architecture", "stdlib"):
            case = deepcopy(row)
            case[stage]["ok"] = False
            self.assertFalse(probe.accepted("amd64", case))

    def test_native_arm_requires_native_binary_and_extensions(self):
        row = valid_emulated()
        row["architecture"]["value"].update(exe=0xAA64, abi="win-arm64")
        row["stdlib"]["value"]["PE"] = {"_sqlite3": 0xAA64, "_ssl": 0xAA64}
        row["emulation"] = {"ok": False}
        self.assertTrue(probe.accepted("arm64", row))
        row["stdlib"]["value"]["PE"]["_ssl"] = 0x8664
        self.assertFalse(probe.accepted("arm64", row))


if __name__ == "__main__":
    unittest.main()
