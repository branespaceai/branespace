"""Wheel filename and expanded metadata compatibility must describe the same set."""

from __future__ import annotations

import hashlib
import io
import unittest
import zipfile

from tools.release_legal.model import LockCoordinate, ReleaseLegalError, WheelComponent
from tools.release_legal.python_artifacts import inspect_locked_wheel


class PythonWheelTagTests(unittest.TestCase):
    def test_compressed_python_tags_match_expanded_metadata(self) -> None:
        result = _inspect("py2.py3-none-any", ("py3-none-any", "py2-none-any"))
        self.assertEqual(result.tags, ("py2-none-any", "py3-none-any"))

    def test_compressed_platform_tags_match_expanded_metadata(self) -> None:
        tags = ("cp314-cp314-manylinux_2_28_x86_64", "cp314-cp314-manylinux_2_17_x86_64")
        result = _inspect("cp314-cp314-manylinux_2_17_x86_64.manylinux_2_28_x86_64", tags)
        self.assertEqual(result.tags, tuple(sorted(tags)))

    def test_compression_in_multiple_parts_requires_the_full_product(self) -> None:
        tags = (
            "cp313-abi3-linux_x86_64",
            "cp313-none-linux_x86_64",
            "cp314-abi3-linux_x86_64",
            "cp314-none-linux_x86_64",
        )
        self.assertEqual(_inspect("cp313.cp314-abi3.none-linux_x86_64", tags).tags, tags)

    def test_single_tag_and_build_tag_remain_supported(self) -> None:
        for build in ("", "1build-"):
            with self.subTest(build=build):
                result = _inspect("py3-none-any", ("py3-none-any",), build=build)
                self.assertEqual(result.tags, ("py3-none-any",))

    def test_missing_expanded_tag_is_rejected(self) -> None:
        with self.assertRaisesRegex(ReleaseLegalError, "filename tags do not match"):
            _inspect("py2.py3-none-any", ("py3-none-any",))

    def test_extra_metadata_tag_is_rejected(self) -> None:
        with self.assertRaisesRegex(ReleaseLegalError, "filename tags do not match"):
            _inspect("py3-none-any", ("py3-none-any", "py2-none-any"))

    def test_same_count_with_a_different_tag_is_rejected(self) -> None:
        for replacement in ("py4-none-any", "py2-abi3-any", "py2-none-linux_x86_64"):
            with (
                self.subTest(replacement=replacement),
                self.assertRaisesRegex(ReleaseLegalError, "filename tags do not match"),
            ):
                _inspect("py2.py3-none-any", ("py3-none-any", replacement))

    def test_metadata_tags_must_be_expanded_and_well_formed(self) -> None:
        for tags in (
            (),
            ("py2.py3-none-any",),
            ("py2-none-any", "py3-none-any-extra"),
            ("py2-none-any", "py3-none-../any"),
        ):
            with (
                self.subTest(tags=tags),
                self.assertRaisesRegex(ReleaseLegalError, "filename tags do not match"),
            ):
                _inspect("py2.py3-none-any", tags)

    def test_missing_product_is_rejected_without_expanding_it(self) -> None:
        python = ".".join(f"py{number}" for number in range(500))
        abi = ".".join(f"abi{number}" for number in range(500))
        platform = ".".join(f"platform{number}" for number in range(500))
        with self.assertRaisesRegex(ReleaseLegalError, "filename tags do not match"):
            _inspect(f"{python}-{abi}-{platform}", ("py0-abi0-platform0",))


def _inspect(filename_tags: str, tags: tuple[str, ...], *, build: str = "") -> WheelComponent:
    filename = f"example-1.0-{build}{filename_tags}.whl"
    dist_info = "example-1.0.dist-info"
    payloads = {
        f"{dist_info}/METADATA": (
            "Metadata-Version: 2.4\nName: example\nVersion: 1.0\n"
            "License-Expression: MIT\nLicense-File: LICENSE\n\n"
        ),
        f"{dist_info}/WHEEL": (
            "Wheel-Version: 1.0\nRoot-Is-Purelib: true\n"
            + "".join(f"Tag: {tag}\n" for tag in tags)
            + "\n"
        ),
        f"{dist_info}/licenses/LICENSE": "Fixture MIT license text\nCopyright Fixture Authors\n",
    }
    output = io.BytesIO()
    with zipfile.ZipFile(output, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path, value in sorted(payloads.items()):
            archive.writestr(path, value)
    contents = output.getvalue()
    coordinate = LockCoordinate(
        "example", "1.0", filename, hashlib.sha256(contents).hexdigest(), None
    )
    return inspect_locked_wheel(coordinate, contents, scope="runtime")
