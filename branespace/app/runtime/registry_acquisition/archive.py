"""Bounded canonical ZIP verification. No general archive extraction is used."""

import io
import json
from zipfile import ZIP_STORED, BadZipFile, ZipFile, ZipInfo

from branespace.kernel.domain.extensions.plugins import ManifestValidationPhase
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from branespace.kernel.services.extensions.plugins.manifest_loader import validate_plugin_manifest

from .profile import MAX_FILE, MAX_FILES, MAX_PACKAGE, AcquisitionRejected, digest, path


def package_bytes(contents: dict[str, bytes]) -> bytes:
    """One canonical representation also excludes ZIP ambiguity on verification."""
    output = io.BytesIO()
    with ZipFile(output, "w", compression=ZIP_STORED, allowZip64=False) as archive:
        for name, data in sorted(contents.items()):
            member = ZipInfo(path(name), date_time=(1980, 1, 1, 0, 0, 0))
            member.create_system = 3
            member.external_attr = 0o100644 << 16
            archive.writestr(member, data)
    return output.getvalue()


def verify_archive(raw: bytes, release: dict) -> dict[str, bytes]:
    package = release["package"]
    if (
        not 0 < len(raw) <= MAX_PACKAGE
        or len(raw) != package["sizeBytes"]
        or digest(raw) != package["sha256"]
    ):
        raise AcquisitionRejected("Package digest or size disagrees with the signed release.")
    inventory = {item["path"]: item for item in release["files"]}
    contents = {}
    try:
        with ZipFile(io.BytesIO(raw)) as archive:
            members = archive.infolist()
            if len(members) != len(inventory) or len(members) > MAX_FILES:
                raise AcquisitionRejected("Archive disagrees with its signed inventory.")
            for member in members:
                name = path(member.filename)
                expected = inventory.get(name)
                if (
                    expected is None
                    or name in contents
                    or member.compress_type != ZIP_STORED
                    or not 0 <= member.file_size <= MAX_FILE
                    or member.file_size != expected["sizeBytes"]
                    or member.compress_size != member.file_size
                    or member.flag_bits & ~0x800
                    or member.extra
                    or member.comment
                    or member.external_attr != 0o100644 << 16
                    or member.create_system != 3
                ):
                    raise AcquisitionRejected("Archive contains an unsupported member.")
                data = archive.read(member)
                if digest(data) != expected["sha256"]:
                    raise AcquisitionRejected("Archive member digest disagrees with its inventory.")
                contents[name] = data
        # Re-encoding catches preambles, trailers, directory records, extra fields,
        # overlapping records, ZIP64 and local/central disagreements, without a
        # second handwritten ZIP parser. Reads above are bounded and uncompressed.
        if package_bytes(contents) != raw:
            raise AcquisitionRejected("Archive is not the canonical package representation.")
        manifest_bytes = contents["plugin.json"]
        if len(manifest_bytes) > 262144 or digest(manifest_bytes) != release["manifestSha256"]:
            raise AcquisitionRejected("Manifest digest or size disagrees with the release.")
        manifest = validate_plugin_manifest(
            json.loads(manifest_bytes, object_pairs_hook=json_object_without_duplicate_keys),
            phase=ManifestValidationPhase.ACTIVATION,
        )
        if (manifest.id, manifest.version, manifest.name) != (
            release["pluginId"],
            release["version"],
            release["name"],
        ):
            raise AcquisitionRejected("Manifest identity disagrees with the release.")
        for artifact in (*manifest.runtime_artifacts, *manifest.migrations):
            if not any(name == artifact or name.startswith(artifact + "/") for name in contents):
                raise AcquisitionRejected("Package omits a declared runtime resource.")
        if not contents["LICENSE"].strip():
            raise AcquisitionRejected("Package license text is empty.")
    except BadZipFile, ValueError, KeyError, NotImplementedError, UnicodeError, RecursionError:
        raise AcquisitionRejected("Package archive or manifest failed verification.") from None
    return contents
