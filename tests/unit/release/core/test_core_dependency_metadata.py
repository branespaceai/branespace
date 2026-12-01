"""Package declaration coherence remains separate from dependency qualification."""

from __future__ import annotations

import subprocess
import sys
import unittest
from email.parser import BytesParser
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tools.release_legal.model import ReleaseLegalError
from tools.release_legal.python_artifacts import _core_dependency_metadata
from tools.release_support import inputs
from tools.release_support.archives import _validate_distribution_metadata
from tools.release_support.identity import (
    CORE_LEGAL_SOURCE_FILES,
    CORE_OPTIONAL_REQUIREMENTS,
    CORE_VERSION,
    EXPECTED_WHEEL_REQUIREMENTS,
    ReleaseValidationError,
)


def _metadata() -> bytes:
    return (
        f"Metadata-Version: 2.4\nName: branespace\nVersion: {CORE_VERSION}\n"
        "Requires-Python: >=3.14,<3.15\n"
        "License-Expression: AGPL-3.0-only\n"
        + "".join(f"License-File: {name}\n" for name in CORE_LEGAL_SOURCE_FILES)
        + "".join(f"Provides-Extra: {extra}\n" for extra in CORE_OPTIONAL_REQUIREMENTS)
        + "".join(f"Requires-Dist: {value}\n" for value in sorted(EXPECTED_WHEEL_REQUIREMENTS))
        + "\n"
    ).encode()


class CoreDependencyMetadataTests(unittest.TestCase):
    def test_archive_verifier_accepts_all_declared_optional_extras(self) -> None:
        raw = _metadata()
        _validate_distribution_metadata(raw, context="fixture")
        message = BytesParser().parsebytes(raw)
        extras = tuple(sorted(message.get_all("Provides-Extra")))
        requirements = message.get_all("Requires-Dist")
        self.assertEqual(
            extras,
            ("dev", "identity", "mysql", "oracle", "postgres", "registry", "server", "sqlserver"),
        )
        self.assertEqual(len(requirements), 38)
        self.assertIn('psycopg[binary]==3.3.6; extra == "postgres"', requirements)

    def test_archive_verifier_rejects_extra_and_requirement_tampering(self) -> None:
        raw = _metadata()
        version = f"\nVersion: {CORE_VERSION}\n".encode()
        with self.assertRaisesRegex(ReleaseValidationError, "distribution version"):
            _validate_distribution_metadata(
                raw.replace(version, f"\nVersion: {CORE_VERSION}.post1\n".encode()),
                context="fixture",
            )
        variants = {
            "unknown-extra": raw.replace(b"\n\n", b"\nProvides-Extra: unreviewed\n\n"),
            "duplicate-extra": raw.replace(b"\n\n", b"\nProvides-Extra: dev\n\n"),
            "missing-extra": raw.replace(b"Provides-Extra: sqlserver\n", b""),
            "broadened-bound": raw.replace(b"Pillow<13,>=12.3", b"Pillow>=1"),
            "changed-driver": raw.replace(b"psycopg[binary]==3.3.6", b"psycopg[binary]==3.3.5"),
            "missing-notice": raw.replace(b"License-File: docs/legal/NOTICE\n", b""),
            "changed-license": raw.replace(
                b"License-Expression: AGPL-3.0-only", b"License-Expression: MIT"
            ),
            "unconditional-dependency": raw.replace(b"\n\n", b"\nRequires-Dist: requests==2.0\n\n"),
            "duplicate-requirement": raw.replace(
                b"\n\n", b'\nRequires-Dist: pyodbc==5.3.0; extra == "sqlserver"\n\n'
            ),
        }
        for name, changed in variants.items():
            with (
                self.subTest(name=name, verifier="archive"),
                self.assertRaises(ReleaseValidationError),
            ):
                _validate_distribution_metadata(changed, context="fixture")

    def test_current_declarations_do_not_relax_the_legacy_legal_profile(self) -> None:
        with self.assertRaisesRegex(ReleaseLegalError, "dependency metadata is not exact"):
            _core_dependency_metadata(BytesParser().parsebytes(_metadata()))

    def test_source_validation_covers_driver_extras_and_rejects_unknown_groups(self) -> None:
        source = (inputs.REPOSITORY_ROOT / "pyproject.toml").read_text()
        variants = (
            source.replace("psycopg[binary]==3.3.6", "psycopg[binary]>=3"),
            source.replace('    "pyodbc==5.3.0",\n', ""),
            source.replace(
                "[project.optional-dependencies]", "[project.optional-dependencies]\nunknown = []"
            ),
        )
        with TemporaryDirectory() as raw:
            root = Path(raw)
            for index, changed in enumerate(variants):
                self.assertNotEqual(changed, source)
                (root / "pyproject.toml").write_text(changed)
                with (
                    self.subTest(index=index),
                    patch.object(inputs, "REPOSITORY_ROOT", root),
                    self.assertRaisesRegex(ReleaseValidationError, "optional-dependency metadata"),
                ):
                    inputs.validate_project_metadata()

    def test_qualification_requires_every_selected_dependency_and_matching_version(self) -> None:
        declarations = {"server": ("FastAPI>=1,<2",), "dev": ("FastAPI>=1,<2", "build==1.5.0")}
        scenarios = (
            ({"fastapi": "1.1"}, {"fastapi": "1.1", "build": "1.5.0"}, None),
            ({"fastapi": "1.0.0"}, {"fastapi": "1.0", "build": "1.5"}, None),
            ({"fastapi": "2.0.0"}, {"fastapi": "1.1", "build": "1.5.0"}, "server"),
            ({"fastapi": "1.1rc1"}, {"fastapi": "1.1", "build": "1.5.0"}, "server"),
            ({}, {"fastapi": "1.1", "build": "1.5.0"}, "server.*fastapi"),
            ({"fastapi": "2.0"}, {"fastapi": "1.1", "build": "1.5.0"}, "server.*fastapi"),
            ({"fastapi": "1.1"}, {"fastapi": "1.1"}, "dev.*build"),
            ({"fastapi": "1.1"}, {"fastapi": "1.1", "build": "1.5.1"}, "dev.*build"),
        )
        for server, dev, rejection in scenarios:
            with (
                self.subTest(rejection=rejection),
                patch.object(inputs, "CORE_OPTIONAL_REQUIREMENTS", declarations),
                patch.object(inputs, "SERVER_LOCKED_VERSIONS", server),
                patch.object(inputs, "DEV_LOCKED_VERSIONS", dev),
            ):
                if rejection is None:
                    inputs.validate_qualified_dependency_coverage()
                else:
                    with self.assertRaisesRegex(ReleaseValidationError, rejection):
                        inputs.validate_qualified_dependency_coverage()

        # Verify the same cold-start boundary used by the release CLI.
        child = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-c",
                "import sys; sys.path.insert(0, sys.argv[1]); "
                "from tools.release_support import inputs; "
                "inputs.CORE_OPTIONAL_REQUIREMENTS = {'server': ('Demo>=1,<2',), 'dev': ()}; "
                "inputs.SERVER_LOCKED_VERSIONS = {'demo': '1.0'}; "
                "inputs.validate_qualified_dependency_coverage()",
                str(inputs.REPOSITORY_ROOT),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(child.returncode, 0, child.stderr)


if __name__ == "__main__":
    unittest.main()
