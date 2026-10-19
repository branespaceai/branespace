"""Portable native-page parsing; this does not establish Windows conformance."""

import unittest

from branespace.bootstrap.windows.files import directory_page_names


def entry(name, *, following=False):
    raw = name.encode("utf-16-le")
    size = (88 + len(raw) + 7) // 8 * 8
    result = bytearray(size)
    result[:4] = (size if following else 0).to_bytes(4, "little")
    result[60:64] = len(raw).to_bytes(4, "little")
    result[88 : 88 + len(raw)] = raw
    return result


class DirectoryPageTests(unittest.TestCase):
    def test_unicode_and_multiple_entries(self):
        self.assertEqual(
            directory_page_names(entry("first", following=True) + entry("資料.json")),
            ("first", "資料.json"),
        )

    def test_bad_offsets_lengths_and_encoding_are_rejected(self):
        malformed = [b"", bytes(87), bytes(100)]
        for offset in (1, 80, 89, 1000):
            page = entry("fixture")
            page[:4] = offset.to_bytes(4, "little")
            malformed.append(page)
        for length in (0, 1, 512, 1000):
            page = entry("fixture")
            page[60:64] = length.to_bytes(4, "little")
            malformed.append(page)
        page = entry("x")
        page[88:90] = b"\x00\xd8"
        malformed.append(page)
        for page in malformed:
            with self.subTest(page=bytes(page)), self.assertRaises(OSError):
                directory_page_names(bytes(page))
