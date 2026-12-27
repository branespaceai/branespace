"""Real signed metadata served by an isolated loopback HTTP repository."""

import json
import threading
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from securesystemslib.signer import CryptoSigner
from tuf.api.metadata import Metadata, MetaFile, Root, Snapshot, TargetFile, Targets, Timestamp

from branespace.app.runtime.registry_acquisition.archive import package_bytes
from branespace.app.runtime.registry_acquisition.profile import PROFILE, digest, encode
from branespace.release_identity import __version__

PLUGIN = "ai.branespace.test.registry_skill"
VERSION = "0.1.0"
REGISTRY = "ai.branespace.test.registry"
METADATA = "/api/registry/v1/tuf/metadata/"
TARGETS = "/api/registry/v1/tuf/targets/"


def example_package(version=VERSION):
    manifest = {
        "id": PLUGIN,
        "name": "Registry test skill",
        "version": version,
        "type": "skill",
        "entrypoints": {},
        "capabilities": {},
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
        "skills": [
            {
                "name": "example",
                "description": "An inert test skill.",
                "path": "skills/example/SKILL.md",
            }
        ],
        "runtime_artifacts": ["skills/example/SKILL.md"],
    }
    contents = {
        "plugin.json": encode(manifest),
        "LICENSE": b"AGPL-3.0-only test fixture\n",
        "skills/example/SKILL.md": b"---\nname: example\ndescription: An inert test skill.\n---\n\nTest.\n",
    }
    return fixture_package(contents)


def fixture_package(contents):
    manifest = json.loads(contents["plugin.json"])
    raw = package_bytes(contents)
    release = {
        "schemaVersion": 1,
        "profile": PROFILE,
        "registryId": REGISTRY,
        "pluginId": manifest["id"],
        "version": manifest["version"],
        "name": manifest["name"],
        "manifestSha256": digest(contents["plugin.json"]),
        "package": {
            "target": f"packages/{digest(raw)}.bspkg",
            "sha256": digest(raw),
            "sizeBytes": len(raw),
        },
        "source": {
            "repository": "https://github.com/branespaceai/branespace_plugins",
            "commit": "a" * 40,
            "subpath": "registry_skill",
        },
        "license": "AGPL-3.0-only",
        "compatibility": {
            "python": "3.14",
            "coreVersion": __version__,
            "platforms": ["darwin", "linux", "win32"],
            "architectures": ["arm64", "x86_64"],
        },
        "files": [
            {"path": name, "sha256": digest(data), "sizeBytes": len(data)}
            for name, data in sorted(contents.items())
        ],
    }
    return raw, release, contents


class SignedRepository:
    def __init__(self, package=None):
        self.keys = {
            role: CryptoSigner.generate_ed25519()
            for role in ("root", "targets", "snapshot", "timestamp")
        }
        self.files = {}
        self.requests = []
        self.package, self.release, self.contents = (
            example_package() if package is None else package
        )
        self.root = Root(expires=datetime.now(UTC) + timedelta(days=365))
        for role, signer in self.keys.items():
            self.root.add_key(signer.public_key, role)
        self.bootstrap = self.sign(self.root, "root")
        self.files[METADATA + "1.root.json"] = self.bootstrap
        self.publish()

    def sign(self, signed, role):
        metadata = Metadata(signed)
        metadata.sign(self.keys[role])
        return metadata.to_bytes()

    def publish(self, version=1, *, expired=False):
        now = datetime.now(UTC)
        targets = Targets(version=version, expires=now + timedelta(days=30))
        for logical, raw in (
            (self.release["package"]["target"], self.package),
            (
                f"releases/{self.release['pluginId']}/{self.release['version']}.json",
                encode(self.release),
            ),
        ):
            target = TargetFile.from_data(logical, raw, ["sha256"])
            targets.targets[logical] = target
            parent, name = logical.rsplit("/", 1)
            self.files[TARGETS + parent + "/" + digest(raw) + "." + name] = raw
        targets_raw = self.sign(targets, "targets")
        snapshot = Snapshot(
            version=version,
            expires=now + timedelta(days=3),
            meta={"targets.json": MetaFile.from_data(version, targets_raw, ["sha256"])},
        )
        snapshot_raw = self.sign(snapshot, "snapshot")
        timestamp = Timestamp(
            version=version,
            expires=now + timedelta(hours=-1 if expired else 12),
            snapshot_meta=MetaFile.from_data(version, snapshot_raw, ["sha256"]),
        )
        self.files[METADATA + f"{version}.targets.json"] = targets_raw
        self.files[METADATA + f"{version}.snapshot.json"] = snapshot_raw
        self.files[METADATA + "timestamp.json"] = self.sign(timestamp, "timestamp")

    @contextmanager
    def serve(self):
        repository = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                repository.requests.append(self.path)
                body = repository.files.get(self.path)
                self.send_response(404 if body is None else 200)
                if body is not None:
                    self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if body is not None:
                    self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
