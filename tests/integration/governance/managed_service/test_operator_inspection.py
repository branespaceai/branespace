"""Real captain CLI inspection and ID-authenticated private reads on native TLS.

Operator authority is independently provisioned on the service host. The third
person's ordinary ID session does not inherit that authority or anyone's data.
The enrolled node below has a synthetic public verifier; no executor is run.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
import signal
import subprocess
import unittest
from dataclasses import fields
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx2

from branespace.app.cli.commands.common.managed_contexts import read_managed_configuration
from branespace.app.runtime.managed.client import ManagedClientError, ManagedMetadataClient
from branespace.app.runtime.managed_service.composition import open_managed_operator
from branespace.app.services.governance.identity.contexts import service_configuration
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.surfaces.http.features.governance.managed_access.contracts import (
    MANAGED_CONVERSATION_CONTRACT,
)
from tests.integration.governance.managed_service.native_rehearsal import _browser
from tests.integration.governance.managed_service.selected_fixture import SelectedManagedFixture

_REQUIRED = (
    "BRANESPACE_TEST_POSTGRES_TLS_ROOT",
    "BRANESPACE_TEST_POSTGRES_TLS_PORT",
    "BRANESPACE_ID_SOURCE_ROOT",
    "BRANESPACE_TEST_ENGINE_ROOT",
)


@unittest.skipUnless(
    all(os.environ.get(name) for name in _REQUIRED),
    "requires disposable TLS PostgreSQL and actual ID/Engine sources",
)
class ManagedOperatorInspectionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = SelectedManagedFixture().start()
        self.addCleanup(self.fixture.close)
        self.addCleanup(self.retain)
        self.stages = []
        self.outputs = []
        self.private_markers = ["private-audit-canary-" + uuid4().hex for _ in range(3)]
        self.credential_values = [
            self.fixture.env["BRANESPACE_BOOT_OPERATOR"],
            self.fixture.env["BRANESPACE_BOOT_RUNTIME"],
            *(account["password"] for account in self.fixture.identity["accounts"]),
        ]

    def redact(self, text):
        for value in self.credential_values:
            text = text.replace(value, "<redacted>")
        return text

    def retain(self):
        target = os.environ.get("BRANESPACE_MANAGED_JOURNEY_EVIDENCE")
        if target is None:
            return
        directory = Path(target)
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        for source in self.fixture.root.glob("*.log"):
            output = directory / source.name
            output.write_text(self.redact(source.read_text()))
            output.chmod(0o600)
        (directory / "operator-stages.json").write_text(json.dumps(self.stages) + "\n")
        (directory / "operator-inspection.json").write_text(json.dumps(self.outputs) + "\n")

    def stage(self, value):
        self.stages.append(value)
        print("Managed operator inspection: " + value, flush=True)

    def captain(self, arguments, *, expected=0):
        result = subprocess.run(
            self.fixture._arguments(arguments),
            cwd=self.fixture.source,
            env=self.fixture.env,
            capture_output=True,
            text=True,
            timeout=45,
        )
        encoded = result.stdout + result.stderr
        self.assertFalse(
            any(value in encoded for value in (*self.private_markers, *self.credential_values)),
            "Captain output disclosed private material.",
        )
        self.assertEqual(result.returncode, expected, self.redact(result.stderr))
        if expected:
            self.assertEqual(result.stdout, "")
            self.assertNotEqual(result.stderr, "")
            return None
        self.assertEqual(result.stderr, "")
        value = json.loads(result.stdout)
        self.outputs.append({"command": list(map(str, arguments[:2])), "result": value})
        return value

    async def login(self, index):
        client = ManagedMetadataClient(
            service_configuration(read_managed_configuration(self.fixture.context_files[index]))
        )
        self.addCleanup(client.sign_out)
        await asyncio.to_thread(
            client.authenticate,
            opener=_browser(client.configuration, self.fixture.identity["accounts"][index]),
        )
        return client

    async def denied(self, operation, code="not_found"):
        with self.assertRaises(ManagedClientError) as error:
            await operation
        self.assertEqual(error.exception.code, code)

    def canonical_fingerprint(self):
        with (
            patch.dict(os.environ, self.fixture.env),
            open_managed_operator(
                home=self.fixture.home, configuration_file=self.fixture.service_file
            ) as selected,
            selected.storage.session(readonly=True) as session,
            selected.namespace.admission(session),
            session.read_snapshot(),
        ):
            events = tuple(
                to_json_compatible(
                    {field.name: getattr(event, field.name) for field in fields(event)}
                )
                for event in session.events.list_events()
            )
        encoded = json.dumps(events, sort_keys=True).encode()
        return len(events), hashlib.sha256(encoded).hexdigest()

    def enroll_inspectable_node(self):
        fixture = self.fixture
        member = fixture.memberships[2]
        manifest = {
            "schema_version": 1,
            "service_origin": fixture.service_origin,
            "authority_scope": {
                "store_id": fixture.deployment["store_id"],
                "history_id": fixture.deployment["history_id"],
                "context_id": read_managed_configuration(fixture.context_files[2]).context_id,
                "principal_id": member["principal_id"],
                "private_space_id": member["private_space_id"],
            },
            "purpose": "new_work",
            "credential_id": str(uuid4()),
            "verifier_digest": hashlib.sha256(secrets.token_bytes(32)).hexdigest(),
        }
        path = fixture.root / "public-inspection-node.json"
        path.write_text(json.dumps(manifest))
        return self.captain(["node", "enroll", "--manifest", path])

    def test_captain_metadata_never_becomes_private_content_authority(self):
        asyncio.run(self.scenario())

    async def scenario(self):
        fixture = self.fixture
        clients = [await self.login(index) for index in range(3)]
        conversations, artifacts = [], []
        for index, client in enumerate(clients):
            conversation = await client.create_conversation(idempotency_key=str(uuid4()))
            identity = conversation.conversation.conversation_id
            await client.rename_conversation(
                identity, title=self.private_markers[index], idempotency_key=str(uuid4())
            )
            artifact = await client.import_artifact(
                operation_id=str(uuid4()),
                content=self.private_markers[index].encode(),
                display_name=self.private_markers[index] + ".txt",
                media_type="text/plain",
            )
            conversations.append(identity)
            artifacts.append(artifact.artifact)
            self.assertEqual(
                await client.artifact_content(
                    artifact_id=artifact.artifact.artifact_id,
                    version_id=artifact.artifact.version_id,
                ),
                self.private_markers[index].encode(),
            )
        node = self.enroll_inspectable_node()
        self.stage("three private conversations and artifacts created through actual ID and HTTPS")
        before = self.canonical_fingerprint()
        namespace = self.captain(["inspect"])
        self.assertEqual(set(namespace), {"store_id", "history_id", "generation", "phase"})
        for account, expected in zip(
            fixture.identity["accounts"], fixture.memberships, strict=True
        ):
            member = self.captain(["identity", "inspect", "--subject", account["subject"]])
            self.assertEqual(set(member), {"principal_id", "private_space_id", "state", "revision"})
            self.assertEqual(member, expected)
        for selector, value in (
            ("--node-id", node["node_id"]),
            ("--credential-id", node["credential_id"]),
        ):
            inspected = self.captain(["node", "inspect", selector, value])
            self.assertEqual(inspected, node)
            self.assertEqual(
                set(inspected), {"node_id", "revision", "state", "authority_scope", "credential_id"}
            )
        self.assertEqual(self.captain(["plugin", "list"])["lifecycle_record_count"], 4)
        self.assertEqual(self.captain(["preset", "list"])["presets"], [fixture.preset])
        authority = [
            "model-authority",
            "inspect",
            "--caller-plugin-id",
            fixture.engine_plugin,
            "--provider-id",
            fixture.model_provider,
            "--model-id",
            fixture.model_id,
        ]
        self.assertEqual(self.captain(authority)["status"], "active")
        self.assertEqual(self.canonical_fingerprint(), before)
        self.stage(
            "all live captain read families preserve canonical history and omit private material"
        )

        for index, client in enumerate(clients):
            self.assertEqual(
                [item.conversation_id for item in await client.list_conversations()],
                [conversations[index]],
            )
            for other in range(3):
                if other == index:
                    continue
                await self.denied(client.get_conversation(conversations[other]))
                await self.denied(client.conversation_history(conversations[other]))
                await self.denied(
                    client.artifact_content(
                        artifact_id=artifacts[other].artifact_id,
                        version_id=artifacts[other].version_id,
                    )
                )
        await self.remote_inspection_denied(clients[2], conversations[0], fixture.memberships[0])
        self.personal_inspection_denied(conversations[0])
        self.stage(
            "three actual-ID sessions remain private; captain membership and forged headers grant no bypass"
        )

        subject = fixture.identity["accounts"][2]["subject"]
        self.captain(["identity", "revoke", "--subject", subject, "--expected-revision", "1"])
        await self.denied(clients[2].profile(), "membership_required")
        self.assertEqual(
            self.captain(["identity", "inspect", "--subject", subject])["state"], "revoked"
        )
        fixture.identity_process.send_signal(signal.SIGSTOP)
        try:
            self.assertEqual(self.captain(["inspect"]), namespace)
        finally:
            fixture.identity_process.send_signal(signal.SIGCONT)
        self.stage("operator inspection survives revoked human membership and stopped issuer")

        self.captain(["drain"])
        self.assertEqual(self.captain(["inspect"])["phase"], "draining")
        self.captain(["identity", "inspect", "--subject", subject], expected=1)
        self.captain(["node", "inspect", "--node-id", node["node_id"]], expected=1)
        self.captain(["plugin", "list"], expected=1)
        self.captain(["preset", "list"], expected=1)
        self.captain(authority, expected=1)
        self.stage(
            "drain preserves operational phase inspection and closes ordinary metadata admission"
        )

    async def remote_inspection_denied(self, client, conversation, owner):
        headers = {
            "Authorization": client._authorization(),
            "Branespace-Store": client.configuration.store_id,
            "Branespace-History": client.configuration.history_id,
            "Branespace-Contract": MANAGED_CONVERSATION_CONTRACT,
            "X-Branespace-Role": "administrator",
            "X-Branespace-Principal": owner["principal_id"],
        }
        async with httpx2.AsyncClient(
            verify=self.fixture.trust, trust_env=False, timeout=15
        ) as http:
            paths = (
                f"/api/managed/v1/conversations/{conversation}",
                "/api/managed/v1/audit",
                "/api/managed/v1/identity",
                "/api/managed/v1/nodes",
                "/api/v1/permission-grants/audit",
                "/api/v1/branes",
                "/api/v1/events",
                "/api/v1/jobs",
            )
            for path in paths:
                response = await http.get(self.fixture.service_origin + path, headers=headers)
                self.assertEqual(response.status_code, 404)
                self.assertIn("no-store", response.headers["Cache-Control"])
                self.assertFalse(any(value in response.text for value in self.private_markers))

    def personal_inspection_denied(self, conversation):
        for arguments in (
            ["conversations", "list"],
            ["conversations", "inspect", conversation],
            ["conversations", "messages", "inspect", str(uuid4()), "--include-content"],
            ["agent-runs", "inspect", str(uuid4())],
            ["permission-grants", "audit"],
        ):
            result = subprocess.run(
                [
                    str(self.fixture.interpreter),
                    "-B",
                    "-m",
                    "branespace",
                    *arguments,
                    "--home",
                    str(self.fixture.home),
                ],
                cwd=self.fixture.source,
                env=self.fixture.env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, "")
            self.assertIn("Branespace storage recovery required:", result.stderr)
