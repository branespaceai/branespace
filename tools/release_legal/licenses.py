"""Small fail-closed SPDX-expression and legal-text policy."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from email.message import Message
from pathlib import PurePosixPath

from tools.release_legal.model import LegalText, ReleaseLegalError

_KNOWN_LICENSES = frozenset(
    {
        "Apache-2.0",
        "BSD-2-Clause",
        "BSD-3-Clause",
        "GPL-2.0-only",
        "GPL-2.0-or-later",
        "GPL-3.0-only",
        "GPL-3.0-or-later",
        "AGPL-3.0-only",
        "AGPL-3.0-or-later",
        "LGPL-2.0-only",
        "LGPL-2.0-or-later",
        "LGPL-2.1-only",
        "LGPL-2.1-or-later",
        "LGPL-3.0-only",
        "LGPL-3.0-or-later",
        "ISC",
        "MIT",
        "MPL-2.0",
        "PSF-2.0",
        "Unicode-3.0",
        "Unicode-DFS-2016",
        "Unlicense",
        "Zlib",
    }
)
_PERMISSIVE = (
    _KNOWN_LICENSES
    - {item for item in _KNOWN_LICENSES if item.startswith(("GPL-", "AGPL-", "LGPL-"))}
    - {"MPL-2.0"}
)
_GPL_FAMILY = frozenset(
    item for item in _KNOWN_LICENSES if item.startswith(("GPL-", "AGPL-", "LGPL-"))
)
_KNOWN_EXCEPTIONS = frozenset({"LLVM-exception", "Classpath-exception-2.0"})
_PREFERENCE = {
    "MIT": 0,
    "Apache-2.0": 1,
    "BSD-2-Clause": 2,
    "BSD-3-Clause": 3,
    "ISC": 4,
    "PSF-2.0": 5,
    "Zlib": 6,
    "Unicode-3.0": 7,
    "Unicode-DFS-2016": 8,
    "Unlicense": 9,
    "MPL-2.0": 20,
}
_CLASSIFIERS = {
    "License :: OSI Approved :: BSD License": "BSD-3-Clause",
    "License :: OSI Approved :: MIT License": "MIT",
    "License :: OSI Approved :: Mozilla Public License 2.0 (MPL 2.0)": "MPL-2.0",
    "License :: OSI Approved :: Python Software Foundation License": "PSF-2.0",
}
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+-]*|\(|\)")
_MAX_LEGAL_TEXT_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class _Leaf:
    value: str


@dataclass(frozen=True, slots=True)
class _With:
    license: _Leaf
    exception: str


@dataclass(frozen=True, slots=True)
class _And:
    left: object
    right: object


@dataclass(frozen=True, slots=True)
class _Or:
    left: object
    right: object


@dataclass(frozen=True, slots=True)
class _Selection:
    node: object
    licenses: frozenset[str]


class _MandatoryGpl(ValueError):
    pass


def declared_license(metadata: Message) -> str:
    """Resolve one exact SPDX expression from modern or bounded legacy metadata."""

    if not isinstance(metadata, Message):
        raise ReleaseLegalError("wheel metadata object is invalid")
    expressions = metadata.get_all("License-Expression", [])
    legacy = metadata.get_all("License", [])
    classifiers = metadata.get_all("Classifier", [])
    candidates: list[str] = []
    if expressions:
        if len(expressions) != 1:
            raise ReleaseLegalError("package has multiple license expressions")
        candidates.append(_canonical_declared(expressions[0]))
    for value in legacy:
        if value and value.strip() and value.strip().upper() != "UNKNOWN":
            candidates.append(_canonical_declared(value.strip()))
    mapped = {
        _CLASSIFIERS[item]
        for item in classifiers
        if item.startswith("License ::") and item in _CLASSIFIERS
    }
    unknown_classifiers = {
        item for item in classifiers if item.startswith("License ::") and item not in _CLASSIFIERS
    }
    if unknown_classifiers:
        raise ReleaseLegalError("package has an unknown or custom license classifier")
    candidates.extend(sorted(mapped))
    if not candidates or len(set(candidates)) != 1:
        raise ReleaseLegalError("package license metadata is missing or inconsistent")
    return candidates[0]


def select_license(expression: str) -> str:
    """Resolve every OR branch to one explicit permissive alternative."""

    node = _parse(expression)
    try:
        return _render(_select(node).node)
    except _MandatoryGpl as exc:
        raise ReleaseLegalError("package has mandatory GPL-family license terms") from exc


def canonical_project_license(expression: str) -> str:
    """Canonicalize one exact project license without dependency-compatibility policy."""

    node = _parse(expression)
    if _contains_or(node):
        raise ReleaseLegalError("project license expression contains an unresolved alternative")
    return _render(node)


def selected_license_ids(expression: str) -> frozenset[str]:
    """Return exact leaf identifiers in an already selected expression."""

    node = _parse(expression)
    if _contains_or(node):
        raise ReleaseLegalError("selected license expression still contains an alternative")
    return _license_ids(node)


def legal_text(
    contents: bytes,
    *,
    source_path: str,
    declared_kind: str | None = None,
    declared_kinds: tuple[str, ...] | None = None,
) -> LegalText:
    """Validate and identify one exact embedded legal text without normalizing it."""

    if (
        type(contents) is not bytes
        or not contents
        or len(contents) > _MAX_LEGAL_TEXT_BYTES
        or b"\0" in contents
    ):
        raise ReleaseLegalError("embedded legal text is empty, binary, or oversized")
    try:
        contents.decode("utf-8")
    except UnicodeError as exc:
        raise ReleaseLegalError("embedded legal text is not UTF-8") from exc
    if declared_kind is not None and declared_kinds is not None:
        raise ReleaseLegalError("embedded legal text has conflicting kind declarations")
    kinds = declared_kinds or ((declared_kind or legal_path_kind(source_path)),)
    if (
        not kinds
        or len(kinds) != len(set(kinds))
        or any(kind not in {"license", "notice", "copyright"} for kind in kinds)
    ):
        raise ReleaseLegalError("embedded legal text kind is invalid")
    return LegalText(
        contents=contents,
        sha256=hashlib.sha256(contents).hexdigest(),
        kinds=tuple(sorted(kinds)),
        source_path=source_path,
    )


def legal_path_kind(value: str) -> str:
    """Classify only conventional legal-document basenames."""

    name = PurePosixPath(value).name.casefold()
    if name.startswith(("license", "licence", "licensing", "copying")) or name == (
        "third_party_licenses.txt"
    ):
        return "license"
    if name.startswith("notice"):
        return "notice"
    if name.startswith(("copyright", "authors")):
        return "copyright"
    raise ReleaseLegalError("package legal-file path is not a recognized legal document")


def is_conventional_legal_path(value: str) -> bool:
    try:
        legal_path_kind(value)
    except ReleaseLegalError:
        return False
    return True


def requires_notice(expression: str) -> bool:
    """Require a project NOTICE for an Apache-licensed redistributed Core artifact."""

    return "Apache-2.0" in selected_license_ids(expression)


def _canonical_declared(value: str) -> str:
    return _render(_parse(value))


def _parse(value: str) -> object:
    if type(value) is not str or not value or value != value.strip() or len(value) > 512:
        raise ReleaseLegalError("license expression is missing or invalid")
    tokens = _TOKEN.findall(value)
    if " ".join(tokens) != re.sub(r"\s+", " ", _space_parentheses(value)).strip():
        raise ReleaseLegalError("license expression contains unknown or custom syntax")
    parser = _Parser(tokens)
    node = parser.expression()
    if parser.index != len(tokens):
        raise ReleaseLegalError("license expression is malformed")
    _validate_node(node)
    return node


def _space_parentheses(value: str) -> str:
    return value.replace("(", " ( ").replace(")", " ) ")


class _Parser:
    def __init__(self, tokens: list[str]) -> None:
        self.tokens = tokens
        self.index = 0

    def expression(self) -> object:
        node = self.term()
        while self._accept("OR"):
            node = _Or(node, self.term())
        return node

    def term(self) -> object:
        node = self.factor()
        while self._accept("AND"):
            node = _And(node, self.factor())
        return node

    def factor(self) -> object:
        if self._accept("("):
            node = self.expression()
            if not self._accept(")"):
                raise ReleaseLegalError("license expression has unbalanced parentheses")
            return node
        if self.index >= len(self.tokens):
            raise ReleaseLegalError("license expression is incomplete")
        value = self.tokens[self.index]
        self.index += 1
        if value in {"AND", "OR", "WITH", ")"}:
            raise ReleaseLegalError("license expression is malformed")
        leaf = _Leaf(value)
        if self._accept("WITH"):
            if self.index >= len(self.tokens):
                raise ReleaseLegalError("license exception is missing")
            exception = self.tokens[self.index]
            self.index += 1
            return _With(leaf, exception)
        return leaf

    def _accept(self, value: str) -> bool:
        if self.index < len(self.tokens) and self.tokens[self.index] == value:
            self.index += 1
            return True
        return False


def _validate_node(node: object) -> None:
    if isinstance(node, _Leaf):
        if node.value not in _KNOWN_LICENSES:
            raise ReleaseLegalError("license expression contains an unknown or custom license")
        return
    if isinstance(node, _With):
        _validate_node(node.license)
        if node.exception not in _KNOWN_EXCEPTIONS:
            raise ReleaseLegalError("license expression contains an unknown exception")
        return
    if isinstance(node, (_And, _Or)):
        _validate_node(node.left)
        _validate_node(node.right)
        return
    raise ReleaseLegalError("license expression node is invalid")


def _select(node: object) -> _Selection:
    if isinstance(node, _Leaf):
        if node.value in _GPL_FAMILY:
            raise _MandatoryGpl(node.value)
        return _Selection(node, frozenset({node.value}))
    if isinstance(node, _With):
        selected = _select(node.license)
        return _Selection(_With(selected.node, node.exception), selected.licenses)
    if isinstance(node, _And):
        left = _select(node.left)
        right = _select(node.right)
        return _Selection(_And(left.node, right.node), left.licenses | right.licenses)
    if isinstance(node, _Or):
        candidates: list[_Selection] = []
        for branch in (node.left, node.right):
            try:
                selected = _select(branch)
            except _MandatoryGpl:
                continue
            if selected.licenses <= _PERMISSIVE:
                candidates.append(selected)
        if not candidates:
            raise ReleaseLegalError("license alternatives contain no explicit permissive choice")
        return min(candidates, key=_selection_rank)
    raise ReleaseLegalError("license expression node is invalid")


def _selection_rank(value: _Selection) -> tuple[int, int, str]:
    return (
        sum(_PREFERENCE[item] for item in value.licenses),
        len(value.licenses),
        _render(value.node),
    )


def _contains_or(node: object) -> bool:
    if isinstance(node, _Or):
        return True
    if isinstance(node, (_And,)):
        return _contains_or(node.left) or _contains_or(node.right)
    return False


def _license_ids(node: object) -> frozenset[str]:
    if isinstance(node, _Leaf):
        return frozenset({node.value})
    if isinstance(node, _With):
        return frozenset({node.license.value})
    if isinstance(node, _And):
        return _license_ids(node.left) | _license_ids(node.right)
    raise ReleaseLegalError("selected license expression is invalid")


def _render(node: object, parent: str | None = None) -> str:
    if isinstance(node, _Leaf):
        return node.value
    if isinstance(node, _With):
        return f"{node.license.value} WITH {node.exception}"
    if isinstance(node, _And):
        value = f"{_render(node.left, 'AND')} AND {_render(node.right, 'AND')}"
        return f"({value})" if parent == "OR" else value
    if isinstance(node, _Or):
        value = f"{_render(node.left, 'OR')} OR {_render(node.right, 'OR')}"
        return f"({value})" if parent == "AND" else value
    raise ReleaseLegalError("license expression node is invalid")


__all__ = (
    "canonical_project_license",
    "declared_license",
    "is_conventional_legal_path",
    "legal_path_kind",
    "legal_text",
    "requires_notice",
    "select_license",
    "selected_license_ids",
)
