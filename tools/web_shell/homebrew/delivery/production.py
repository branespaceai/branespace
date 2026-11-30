"""Bind the public tap recipe to one sealed Homebrew application and stapled image."""

import hashlib
import json
import re
from dataclasses import asdict
from uuid import UUID

from branespace.app.runtime.desktop import inputs
from branespace.app.runtime.desktop.files import DesktopServiceError
from tools.web_shell.delivery.macos_release import DeliveryError


def _image_facts(value):
    return (
        isinstance(value, dict)
        and set(value) == {"sha256", "size"}
        and re.fullmatch(r"[0-9a-f]{64}", value["sha256"]) is not None
        and type(value["size"]) is int
        and 0 < value["size"] <= 2 * 1024**3
    )


def require_production_inputs(
    release, image_url, team_id, bootstrap, *, package, notary, distribution
):
    if not all((package, notary, distribution)):
        raise DeliveryError(
            "The production cask requires the package, notarization and distribution records."
        )

    try:
        supplied = inputs.read_bytes(distribution)
        receipt = inputs.read_json(package)
        accepted = inputs.read_json(notary)
        pins = dict(
            re.findall(
                r"^ +readonly (IMAGE_SHA256|IMAGE_SIZE|HELPER_SHA256|HELPER_SIZE)=([a-f0-9]+)$",
                bootstrap,
                re.MULTILINE,
            )
        )
        expected = {
            "schema": "branespace.application_distribution.v1",
            "origin": "https://branespace.ai",
            "channel": "production",
            "track": "stable",
            "platform": "macos",
            "architecture": release.architecture,
            "version": release.version,
            "revision": release.bundle_build,
            "installation_owner": "homebrew",
            "compatibility_sha256": release.compatibility_sha256,
        }
        helper = receipt["package_helper"]
        valid = (
            image_url
            == f"https://branespace.ai/downloads/{release.version}/macos-{release.os_version}/"
            f"{release.architecture}/{release.bundle_build}/homebrew/Branespace.dmg"
            and re.fullmatch(
                r"(?:0|[1-9][0-9]{0,3})(?:\.(?:0|[1-9][0-9]{0,3})){2}", release.version
            )
            is not None
            and json.loads(supplied) == expected
            and receipt["schema"] == "branespace.macos_package_preparation.v1"
            and receipt["installation_owner"] == "homebrew"
            and receipt["distribution_sha256"] == hashlib.sha256(supplied).hexdigest()
            and receipt["release"] == asdict(release)
            and receipt["notarization"] == "not_submitted"
            and receipt["signing"]["team_id"] == accepted["team_id"] == team_id
            and helper["sha256"] == pins["HELPER_SHA256"]
            and helper["size"] == int(pins["HELPER_SIZE"])
            and type(helper["mode"]) is int
            and helper["mode"] & 0o100
            and not helper["mode"] & 0o022
            and accepted["state"] == "stapled_verified"
            and accepted["status"] == "Accepted"
            and str(UUID(accepted["id"])) == accepted["id"]
            and type(accepted["issue_count"]) is int
            and accepted["issue_count"] >= 0
            and _image_facts(accepted["submitted_image"])
            and accepted["submitted_image"]
            == {"sha256": receipt["image_sha256"], "size": receipt["image_size"]}
            and accepted["submitted_image_sha256"] == receipt["image_sha256"]
            and accepted["image"]
            == {"sha256": pins["IMAGE_SHA256"], "size": int(pins["IMAGE_SIZE"])}
            and all(
                row[key] is False
                for row in (receipt, accepted)
                for key in ("release_qualified", "publication_eligible")
            )
        )
    except OSError, DesktopServiceError, TypeError, ValueError, KeyError, AttributeError:
        valid = False
    if not valid:
        raise DeliveryError("The signed Homebrew owner, helper, Apple receipt or image differs.")
