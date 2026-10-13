"""TUF verification in an operation-private cache seeded from canonical facts."""

from contextlib import AbstractContextManager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from tuf.api.metadata import Metadata, Root, Targets
from tuf.ngclient import Updater
from tuf.ngclient.config import UpdaterConfig

from .profile import (
    MAX_PACKAGE,
    MAX_RELEASE,
    METADATA_LIMITS,
    AcquisitionRejected,
    decode,
    digest,
    release_document,
    token,
)
from .transport import RegistryFetcher

ROLE_DAYS = {"root": 366, "timestamp": 1, "snapshot": 7, "targets": 90}


def metadata(raw, role):
    decode(raw, METADATA_LIMITS[role])
    try:
        value = Metadata.from_bytes(raw)
        if value.signed.type != role or value.signed.version < 1:
            raise ValueError
        now = datetime.now(UTC)
        if value.signed.expires > now + timedelta(days=ROLE_DAYS[role], seconds=60):
            raise ValueError
        if role == "root":
            root = value.signed
            if (
                not isinstance(root, Root)
                or not root.consistent_snapshot
                or set(root.roles) != set(ROLE_DAYS)
            ):
                raise ValueError
            role_keys = [keyid for item in root.roles.values() for keyid in item.keyids]
            if (
                len(set(role_keys)) != len(role_keys)
                or any(item.threshold != 1 or len(item.keyids) != 1 for item in root.roles.values())
                or set(root.keys) != set(role_keys)
                or any(
                    key.keytype != "ed25519" or key.scheme != "ed25519"
                    for key in root.keys.values()
                )
            ):
                raise ValueError
        if role == "targets":
            targets = value.signed
            if (
                not isinstance(targets, Targets)
                or targets.delegations
                or len(targets.targets) > 10000
            ):
                raise ValueError
        return value
    except ValueError, TypeError, KeyError, AttributeError:
        raise AcquisitionRejected(
            "Signed metadata does not match the admitted repository profile."
        ) from None


def verify_bootstrap(raw: bytes, expected_sha256: str):
    if digest(raw) != expected_sha256:
        raise AcquisitionRejected(
            "Bootstrap root differs from the explicitly confirmed fingerprint."
        )
    root = metadata(raw, "root")
    try:
        root.signed.verify_delegate("root", root.signed_bytes, root.signatures)
        if root.signed.version != 1 or root.signed.is_expired():
            raise ValueError
    except Exception:
        raise AcquisitionRejected("Bootstrap root signature or freshness is invalid.") from None


def observations(blobs: dict[str, bytes]):
    return {
        role: {"sha256": digest(raw), "version": metadata(raw, role).signed.version}
        for role, raw in blobs.items()
    }


def require_monotonic(previous: dict, current: dict):
    for role, old in previous.items():
        new = current.get(role)
        if (
            new is None
            or new["version"] < old["version"]
            or (new["version"] == old["version"] and new["sha256"] != old["sha256"])
        ):
            raise AcquisitionRejected("Signed metadata conflicts with previously accepted history.")


class VerifiedRepository(AbstractContextManager):
    """No shared Updater cache and no trusting cache names as rollback history."""

    def __init__(
        self,
        *,
        bootstrap: bytes,
        retained: dict[str, bytes],
        high_water: dict,
        fetcher: RegistryFetcher,
    ):
        if set(retained) != set(high_water):
            raise AcquisitionRejected(
                "Verified metadata custody is missing; reconcile acquisition history."
            )
        for role, raw in retained.items():
            if observations({role: raw})[role] != high_water[role]:
                raise AcquisitionRejected(
                    "Verified metadata custody differs from canonical history."
                )
        self._temporary = TemporaryDirectory(prefix="branespace-tuf-")
        self._directory = Path(self._temporary.name)
        self._fetcher = fetcher
        self._high_water = high_water
        self.blobs = dict(retained)
        self.high_water = dict(high_water)
        self._updater = None
        try:
            for role, raw in retained.items():
                (self._directory / f"{role}.json").write_bytes(raw)
            self._updater = Updater(
                str(self._directory),
                fetcher.metadata_url,
                target_base_url=fetcher.targets_url,
                fetcher=fetcher,
                bootstrap=retained.get("root", bootstrap),
                config=UpdaterConfig(
                    max_root_rotations=32,
                    max_delegations=1,
                    root_max_length=METADATA_LIMITS["root"],
                    timestamp_max_length=METADATA_LIMITS["timestamp"],
                    snapshot_max_length=METADATA_LIMITS["snapshot"],
                    targets_max_length=METADATA_LIMITS["targets"],
                ),
            )
        except Exception:
            self._temporary.cleanup()
            raise AcquisitionRejected(
                "Cannot construct the authenticated repository view."
            ) from None

    def __exit__(self, *args):
        self._temporary.cleanup()

    def refresh(self):
        error = None
        try:
            self._updater.refresh()
        except Exception:
            error = AcquisitionRejected(
                "Registry signatures, freshness or availability could not be verified."
            )
        # Updater persists authenticated metadata even when a subsequent role
        # fails. Preserve those high-water marks before reporting that failure.
        candidate = {}
        for role in ROLE_DAYS:
            file = self._directory / f"{role}.json"
            if file.exists():
                candidate[role] = file.read_bytes()
        try:
            high_water = observations(candidate)
            require_monotonic(self._high_water, high_water)
        except AcquisitionRejected:
            # Never expose a downgraded candidate as something the caller can commit.
            raise AcquisitionRejected(
                "Registry metadata disagrees with accepted history or profile."
            ) from None
        self.blobs, self.high_water = candidate, high_water
        if error:
            raise error
        if set(candidate) != set(ROLE_DAYS):
            raise AcquisitionRejected("Registry metadata is incomplete.")

    def target(self, logical_path: str, maximum: int):
        try:
            target = self._updater.get_targetinfo(logical_path)
            if (
                target is None
                or set(target.hashes) != {"sha256"}
                or not 0 < target.length <= maximum
            ):
                raise ValueError
            url = (
                self._fetcher.targets_url
                + logical_path.rsplit("/", 1)[0]
                + "/"
                + target.hashes["sha256"]
                + "."
                + logical_path.rsplit("/", 1)[1]
            )
            raw = self._fetcher.download_bytes(url, target.length)
            target.verify_length_and_hashes(raw)
            return raw
        except Exception:
            raise AcquisitionRejected(
                "Registry target is missing or failed signed digest verification."
            ) from None

    def release(self, *, registry_id, plugin_id, version):
        raw = self.target(f"releases/{token(plugin_id)}/{token(version)}.json", MAX_RELEASE)
        return raw, release_document(
            raw, registry_id=registry_id, plugin_id=plugin_id, version=version
        )

    def package(self, release):
        return self.target(release["package"]["target"], MAX_PACKAGE)
