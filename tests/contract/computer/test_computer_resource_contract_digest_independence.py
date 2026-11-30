from __future__ import annotations

import hashlib
import json
import unittest
from typing import Any

from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

MANIFEST_PATH = PROJECT_ROOT / "plugins" / "core.computer_resources" / "plugin.json"

_CANONICAL_JSON_PROTOCOL = "branespace.canonical_json.v1"
_SIGNED_64_MIN = -(1 << 63)
_SIGNED_64_MAX = (1 << 63) - 1

EXPECTED_DIGESTS = {
    "computer.execute.trusted_host.posix_argv.v1": {
        "semantic": "sha256:220bd9894b463504aee3f1c1ac9d1dfcf9d76ce7318cadc1921156bfa5c4c457",
        "request": "sha256:d5a8f87863469cc40047d51c43f1e825213f9dee05199ac5a26d88c4ff1f3214",
        "response": "sha256:86243725169c7596633a212ce8bfb16c8e2d24862f0734bcf50b77b52bea4f2b",
        "package": "sha256:5f3e7cc852e6b57e0b670d3bb3b52aaac0d50364a1ef3c06c7618f07617c267c",
    },
    "computer.execute.trusted_host.windows_create_process.v1": {
        "semantic": "sha256:05d87eb127300cf8baa1f75ccf274ec3d6b647aa1034e660d84fbb18647d15c7",
        "request": "sha256:d5a8f87863469cc40047d51c43f1e825213f9dee05199ac5a26d88c4ff1f3214",
        "response": "sha256:86243725169c7596633a212ce8bfb16c8e2d24862f0734bcf50b77b52bea4f2b",
        "package": "sha256:fe203dd7519ca4a26a861f6bfbe87d69a69d6a602e5afee5e232d135290d531b",
    },
    "computer.artifact.acquire.v1": {
        "semantic": "sha256:ada910170c363592c434d49a161874f4025dc4b0ec478e864cff054b7dfdecc2",
        "request": "sha256:5ecb8bf72cf1c70a5b434ad46b953a8aaba6a3b0636a24066c5a3fba1ac1c5dc",
        "response": "sha256:d6d76ed967b38ff52582fd59a39929f846c5a807536e5d3b846106b12495bfdd",
        "package": "sha256:20ae5c0036089d3d222c8380468b17f77458b2d6e8dd5014b965200ab5438a82",
    },
}


def _quote_canonical_string(value: str) -> str:
    if type(value) is not str:
        raise TypeError("canonical string required")
    output = ['"']
    for character in value:
        code_point = ord(character)
        if 0xD800 <= code_point <= 0xDFFF:
            raise ValueError("lone surrogate")
        if character == '"':
            output.append('\\"')
        elif character == "\\":
            output.append("\\\\")
        elif code_point <= 0x1F:
            output.append(f"\\u00{code_point:02x}")
        else:
            output.append(character)
    return "".join(output) + '"'


def _canonical_text(value: Any, seen: frozenset[int] = frozenset()) -> str:
    if value is None:
        return "null"
    if type(value) is bool:
        return "true" if value else "false"
    if type(value) is int:
        if not _SIGNED_64_MIN <= value <= _SIGNED_64_MAX:
            raise ValueError("integer is outside signed int64")
        return str(value)
    if type(value) is str:
        return _quote_canonical_string(value)
    if type(value) is list:
        if id(value) in seen:
            raise ValueError("cyclic array")
        nested_seen = seen | {id(value)}
        return "[" + ",".join(_canonical_text(item, nested_seen) for item in value) + "]"
    if type(value) is dict:
        if id(value) in seen:
            raise ValueError("cyclic object")
        if any(type(key) is not str for key in value):
            raise TypeError("canonical object keys must be strings")
        nested_seen = seen | {id(value)}
        return (
            "{"
            + ",".join(
                _quote_canonical_string(key) + ":" + _canonical_text(value[key], nested_seen)
                for key in sorted(value)
            )
            + "}"
        )
    raise TypeError(f"unsupported canonical value: {type(value).__name__}")


def _canonical_bytes(value: Any) -> bytes:
    return _canonical_text(value).encode("utf-8")


def _normalize_schema(value: Any, parent_key: str | None = None) -> Any:
    if type(value) is dict:
        return {key: _normalize_schema(item, key) for key, item in value.items()}
    if type(value) is list:
        items = [_normalize_schema(item) for item in value]
        return sorted(items) if parent_key in {"required", "enum"} else items
    return value


def _digest(envelope: dict[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(_canonical_bytes(envelope)).hexdigest()


def _contract_digests(steward_plugin_id: str, contract: dict[str, Any]) -> dict[str, str]:
    capability_name = contract["capability_name"]
    profile = contract["semantic_profile"]
    request = contract["request_schema"]
    response = contract["response_schema"]

    semantic_digest = _digest(
        {
            "canonical_json_protocol": _CANONICAL_JSON_PROTOCOL,
            "digest_protocol": "branespace.capability_semantic_profile_digest.v1",
            "steward_plugin_id": steward_plugin_id,
            "capability_name": capability_name,
            "profile_id": profile["profile_id"],
            "media_type": profile["media_type"],
            "document": profile["document"],
        }
    )

    def schema_digest(schema: dict[str, Any], role: str) -> str:
        return _digest(
            {
                "canonical_json_protocol": _CANONICAL_JSON_PROTOCOL,
                "digest_protocol": "branespace.capability_contract_schema_digest.v1",
                "steward_plugin_id": steward_plugin_id,
                "capability_name": capability_name,
                "schema_role": role,
                "schema_id": schema["schema_id"],
                "schema_language": schema["schema_language"],
                "schema": _normalize_schema(schema["schema"]),
            }
        )

    request_digest = schema_digest(request, "request")
    response_digest = schema_digest(response, "response")
    package_digest = _digest(
        {
            "canonical_json_protocol": _CANONICAL_JSON_PROTOCOL,
            "digest_protocol": "branespace.capability_contract_digest.v1",
            "steward_plugin_id": steward_plugin_id,
            "contract_id": contract["contract_id"],
            "capability_name": capability_name,
            "semantic_profile": {
                "profile_id": profile["profile_id"],
                "media_type": profile["media_type"],
                "semantic_profile_digest": semantic_digest,
            },
            "request_schema": {
                "schema_id": request["schema_id"],
                "schema_language": request["schema_language"],
                "schema_digest": request_digest,
            },
            "response_schema": {
                "schema_id": response["schema_id"],
                "schema_language": response["schema_language"],
                "schema_digest": response_digest,
            },
        }
    )
    return {
        "semantic": semantic_digest,
        "request": request_digest,
        "response": response_digest,
        "package": package_digest,
    }


def _json_object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


class IndependentComputerResourceContractDigestTests(unittest.TestCase):
    def test_stdlib_only_adr117_digest_vectors(self) -> None:
        canonical_vector = {
            "z": -2,
            "a": 'quote=" slash=\\ line=\n e=é',
            "array": [True, False, None, 0],
        }
        self.assertEqual(
            _canonical_bytes(canonical_vector).hex(),
            "7b2261223a2271756f74653d5c2220736c6173683d5c5c206c696e653d5c753030306120"
            "653dc3a9222c226172726179223a5b747275652c66616c73652c6e756c6c2c305d2c227a"
            "223a2d327d",
        )

        manifest = json.loads(
            MANIFEST_PATH.read_text(encoding="utf-8"),
            object_pairs_hook=_json_object_without_duplicate_keys,
        )
        actual = {
            contract["contract_id"]: _contract_digests(manifest["id"], contract)
            for contract in manifest["capabilities"]["contracts"]
        }

        self.assertEqual(actual, EXPECTED_DIGESTS)


if __name__ == "__main__":
    unittest.main()
