"""Retain declared third-party license collections without changing license policy."""

from __future__ import annotations

import hashlib
import io
import unittest
import zipfile

from tools.release_legal.licenses import is_conventional_legal_path
from tools.release_legal.model import LockCoordinate, ReleaseLegalError, WheelComponent
from tools.release_legal.python_artifacts import inspect_locked_wheel

_COLLECTION = "THIRD_PARTY_LICENSES.txt"
_TERMS = b"Fixture third-party licenses\nCopyright Fixture Authors\n"


class PythonLegalFileTests(unittest.TestCase):
    def test_declared_collection_retains_exact_text_and_digest(self) -> None:
        component = _inspect({_COLLECTION: _TERMS})
        collection = next(t for t in component.legal_texts if t.source_path.endswith(_COLLECTION))
        self.assertEqual(collection.contents, _TERMS)
        self.assertEqual(collection.sha256, hashlib.sha256(_TERMS).hexdigest())
        self.assertEqual(collection.kinds, ("license",))
        self.assertEqual(len(component.legal_texts), 2)

    def test_conventional_collection_is_retained_without_repeated_declaration(self) -> None:
        component = _inspect({_COLLECTION: _TERMS}, declared=())
        self.assertEqual(len(component.legal_texts), 2)

    def test_missing_declared_collection_fails(self) -> None:
        with self.assertRaisesRegex(ReleaseLegalError, "legal file is missing"):
            _inspect({})

    def test_collection_does_not_change_dependency_license_policy(self) -> None:
        with self.assertRaisesRegex(ReleaseLegalError, "mandatory GPL-family"):
            _inspect({_COLLECTION: _TERMS}, expression="LGPL-3.0-only")

    def test_empty_binary_or_non_utf8_collection_fails(self) -> None:
        for contents in (b"", b"terms\0binary", b"terms\xff"):
            with self.subTest(contents=contents), self.assertRaises(ReleaseLegalError):
                _inspect({_COLLECTION: contents})

    def test_other_unrecognized_declared_documents_still_fail(self) -> None:
        name = "vendor-terms.json"
        with self.assertRaisesRegex(ReleaseLegalError, "unrecognized legal file"):
            _inspect({name: _TERMS}, declared=(name,))

    def test_collection_name_is_exact_and_case_insensitive(self) -> None:
        self.assertTrue(is_conventional_legal_path("licenses/third_party_licenses.txt"))
        self.assertFalse(is_conventional_legal_path("THIRD_PARTY_LICENSES.txt.bak"))
        self.assertFalse(is_conventional_legal_path("THIRD_PARTY_LICENSES.txt/source.py"))


def _inspect(
    legal_files: dict[str, bytes],
    *,
    declared: tuple[str, ...] = (_COLLECTION,),
    expression: str = "MIT",
) -> WheelComponent:
    dist_info = "example-1.0.dist-info"
    metadata = (
        "Metadata-Version: 2.4\nName: example\nVersion: 1.0\n"
        f"License-Expression: {expression}\nLicense-File: LICENSE\n"
        + "".join(f"License-File: {name}\n" for name in declared)
        + "\n"
    ).encode()
    payloads = {
        f"{dist_info}/METADATA": metadata,
        f"{dist_info}/WHEEL": b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n\n",
        f"{dist_info}/licenses/LICENSE": b"Fixture MIT license\nCopyright Fixture Authors\n",
        **{f"{dist_info}/licenses/{path}": value for path, value in legal_files.items()},
    }
    output = io.BytesIO()
    with zipfile.ZipFile(output, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path, value in sorted(payloads.items()):
            archive.writestr(path, value)
    contents = output.getvalue()
    coordinate = LockCoordinate(
        "example", "1.0", "example-1.0-py3-none-any.whl", hashlib.sha256(contents).hexdigest(), None
    )
    return inspect_locked_wheel(coordinate, contents, scope="runtime")
