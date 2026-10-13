"""Three native consumers of an already running, source-frozen R&D fixture.

This script owns no deployment. Launch with the selected fixture interpreter and
a private manifest containing source_root, accounts_file, context_files and the
three public membership receipts. Send privacy, optionally refresh, revoked,
restarted, then close on stdin; the fixture owner performs captain actions
between these stages. Each stage wait expires after fifteen minutes. An explicit
--resume-existing process starts with refresh instead of privacy, captures only
existing metadata, and makes no claim about earlier tokens or restart receipts.
Only closed counts leave this process. Account credentials and bearer tokens
remain private, and no uncertain mutation is retried.
"""

from __future__ import annotations

import asyncio
import json
import os
import select
import ssl
import stat
import sys
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from uuid import uuid4


def _require(condition: bool) -> None:
    if not condition:
        raise RuntimeError("Native rehearsal assertion failed.")


def _read_json(path: str) -> dict:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        metadata = os.fstat(stream.fileno())
        _require(stat.S_ISREG(metadata.st_mode) and not metadata.st_mode & 0o077)
        contents = stream.read(65_537)
    _require(len(contents) <= 65_536)
    result = json.loads(contents)
    _require(isinstance(result, dict))
    return result


def _emit(stage: str, **counts: int) -> None:
    print(json.dumps({"stage": stage, "passed": True, **counts}, sort_keys=True), flush=True)


def _command(*expected: str) -> str:
    readable, _, _ = select.select([sys.stdin], [], [], 900)
    _require(bool(readable))
    value = sys.stdin.readline(128).strip()
    _require(value in expected)
    return value


def _browser(configuration, account):
    import httpx2

    issuer = configuration.oidc.issuer
    trust = ssl.create_default_context(cafile=configuration.oidc.tls_ca_file)
    callback = urlsplit(configuration.oidc.redirect_uri)

    def open_browser(authorization_url):
        with httpx2.Client(
            verify=trust, trust_env=False, follow_redirects=False, timeout=10
        ) as browser:
            response = browser.get(
                authorization_url, headers={"Origin": issuer, "Accept": "application/json"}
            )
            _require(response.status_code in (200, 302))
            target = urljoin(
                issuer,
                response.headers["location"]
                if response.status_code == 302
                else response.json()["url"],
            )
            for page, endpoint, payload in (
                (
                    "/sign-in",
                    "/api/auth/sign-in/email",
                    {"email": account["email"], "password": account["password"]},
                ),
                ("/consent", "/api/auth/oauth2/consent", {"accept": True}),
            ):
                parsed = urlsplit(target)
                if parsed.path == page:
                    _require(
                        (parsed.scheme, parsed.netloc)
                        == (urlsplit(issuer).scheme, urlsplit(issuer).netloc)
                    )
                    response = browser.post(
                        issuer + endpoint,
                        headers={"Origin": issuer},
                        json={**payload, "oauth_query": parsed.query},
                    )
                    _require(response.status_code == 200)
                    target = urljoin(issuer, response.json()["url"])
            parsed = urlsplit(target)
            _require(
                (parsed.scheme, parsed.netloc, parsed.path)
                == (callback.scheme, callback.netloc, callback.path)
                and bool(parsed.query)
                and not parsed.fragment
            )
            response = browser.get(target)
            _require(
                response.status_code == 200 and response.headers["cache-control"] == "no-store"
            )
            return True

    return open_browser


class NativePrivacyRehearsal:
    """Keep live native sessions across operator-controlled fixture transitions."""

    def __init__(self, manifest):
        import branespace

        _require(
            Path(branespace.__file__)
            .resolve()
            .is_relative_to(Path(manifest["source_root"]).resolve())
        )
        from branespace.app.cli.commands.common.managed_contexts import read_managed_configuration
        from branespace.app.runtime.managed.client import ManagedMetadataClient
        from branespace.app.services.governance.identity.contexts import service_configuration

        identity = _read_json(manifest["accounts_file"])
        self.accounts = identity["accounts"]
        self.memberships = manifest["memberships"]
        self.clients = [
            ManagedMetadataClient(service_configuration(read_managed_configuration(path)))
            for path in manifest["context_files"]
        ]
        _require(len(self.clients) == len(self.accounts) == len(self.memberships) == 3)
        _require(len({member["principal_id"] for member in self.memberships}) == 3)
        _require(len({member["private_space_id"] for member in self.memberships}) == 3)
        targets = {
            (
                client.configuration.service_origin,
                client.configuration.store_id,
                client.configuration.history_id,
                client.configuration.oidc.context_id,
                client.configuration.oidc.resource,
            )
            for client in self.clients
        }
        _require(len(targets) == 1)
        _require(len({client.configuration.oidc.redirect_uri for client in self.clients}) == 3)
        _require(len({account["subject"] for account in self.accounts}) == 3)
        for client in self.clients:
            _require(client.configuration.oidc.issuer == identity["issuer"])
            _require(client.configuration.oidc.client_id == identity["client_id"])
        self.key = "native-privacy-" + str(uuid4())
        self.conversations = []

    async def denied(self, operation, code):
        from branespace.app.runtime.managed.client import ManagedClientError

        try:
            await operation
        except ManagedClientError as error:
            _require(error.code == code)
        else:
            _require(False)

    async def privacy(self):
        for index, client in enumerate(self.clients):
            await client.deployment()
            await self.denied(client.profile(), "authentication_required")
            await asyncio.to_thread(
                client.authenticate, opener=_browser(client.configuration, self.accounts[index])
            )
            profile = await client.profile()
            _require(profile.principal_id == self.memberships[index]["principal_id"])
            _require(profile.private_space_id == self.memberships[index]["private_space_id"])
            created = await client.create_conversation(idempotency_key=self.key)
            _require(not created.duplicate)
            self.conversations.append(created.conversation)
        _require(len({item.conversation_id for item in self.conversations}) == 3)
        visible = [
            {item.conversation_id for item in await client.list_conversations(limit=100)}
            for client in self.clients
        ]
        denials = 0
        for index, client in enumerate(self.clients):
            own = self.conversations[index].conversation_id
            _require(own in visible[index])
            _require(await client.get_conversation(own) == self.conversations[index])
            for other, identifiers in enumerate(visible):
                if other != index:
                    _require(not visible[index] & identifiers)
                    for identifier in identifiers:
                        await self.denied(client.get_conversation(identifier), "not_found")
                        denials += 1
            receipt = await client.create_conversation(idempotency_key=self.key)
            _require(receipt.duplicate and receipt.conversation.conversation_id == own)
        _emit("privacy", native_logins=3, private_lists=3, cross_id_denials=denials, duplicates=3)

    async def revoked(self):
        revoked = self.clients[0]
        await self.denied(revoked.profile(), "membership_required")
        await self.denied(revoked.list_conversations(), "membership_required")
        await self.denied(
            revoked.get_conversation(self.conversations[0].conversation_id), "membership_required"
        )
        for index in (1, 2):
            _require(
                await self.clients[index].get_conversation(
                    self.conversations[index].conversation_id
                )
                == self.conversations[index]
            )
        _emit("revoked", revoked_denials=3, unaffected_peers=2)

    async def refresh(self):
        # An explicit operator stage after browser work; this renews native
        # authentication only and never resubmits a conversation mutation.
        await self._authenticate_all()
        _emit("refreshed", native_logins=3, mutations=0)

    async def _authenticate_all(self):
        for index, client in enumerate(self.clients):
            await asyncio.to_thread(
                client.authenticate, opener=_browser(client.configuration, self.accounts[index])
            )
            profile = await client.profile()
            _require(profile.principal_id == self.memberships[index]["principal_id"])
            _require(profile.private_space_id == self.memberships[index]["private_space_id"])

    async def resume_existing(self):
        await self._authenticate_all()
        self.key = None
        for client in self.clients:
            visible = await client.list_conversations(limit=100, include_archived=True)
            _require(bool(visible))
            self.conversations.append(visible[0])
        _require(len({item.conversation_id for item in self.conversations}) == 3)
        for index, client in enumerate(self.clients):
            for other, conversation in enumerate(self.conversations):
                if other != index:
                    await self.denied(
                        client.get_conversation(conversation.conversation_id), "not_found"
                    )
        _emit(
            "resumed_existing",
            native_logins=3,
            existing_snapshots=3,
            cross_id_denials=6,
            mutations=0,
        )

    async def restarted(self):
        from branespace.app.runtime.managed.client import ManagedMetadataClient

        for index, client in enumerate(self.clients):
            await client.deployment()  # Exact original store/history remains required.
            fresh = ManagedMetadataClient(client.configuration)
            await self.denied(fresh.profile(), "authentication_required")
            if index == 0:
                await self.denied(client.profile(), "membership_required")
                continue
            _require(
                await client.get_conversation(self.conversations[index].conversation_id)
                == self.conversations[index]
            )
            if self.key is not None:
                receipt = await client.create_conversation(idempotency_key=self.key)
                _require(receipt.duplicate and receipt.conversation == self.conversations[index])
            for other in (0, 3 - index):
                await self.denied(
                    client.get_conversation(self.conversations[other].conversation_id), "not_found"
                )
        # Revoking Core membership does not silently disable the independent ID
        # account; fresh native authentication still cannot grant Core access.
        client = self.clients[0]
        await asyncio.to_thread(
            client.authenticate, opener=_browser(client.configuration, self.accounts[0])
        )
        await self.denied(client.profile(), "membership_required")
        _emit(
            "restarted",
            unchanged_targets=3,
            fresh_clients_without_authority=3,
            preserved_private_rows=2,
            persistent_duplicates=2 if self.key is not None else 0,
            cross_id_denials=4,
            revoked_fresh_login_denied=1,
        )

    def close(self):
        for client in self.clients:
            client.sign_out()
        self.accounts.clear()


async def _main(manifest, *, resume_existing=False):
    rehearsal = NativePrivacyRehearsal(manifest)
    try:
        _emit("ready", resume_existing=int(resume_existing))
        if resume_existing:
            _command("refresh")
            await rehearsal.resume_existing()
            _command("revoked")
        else:
            _command("privacy")
            await rehearsal.privacy()
            stage = _command("refresh", "revoked")
            if stage == "refresh":
                await rehearsal.refresh()
                _command("revoked")
        await rehearsal.revoked()
        _command("restarted")
        await rehearsal.restarted()
        _command("close")
        _emit("closed")
    finally:
        rehearsal.close()


if __name__ == "__main__":
    try:
        _require(len(sys.argv) in (2, 3))
        _require(len(sys.argv) == 2 or sys.argv[2] == "--resume-existing")
        asyncio.run(_main(_read_json(sys.argv[1]), resume_existing=len(sys.argv) == 3))
    except BaseException:
        # HTTP exceptions may retain credential-bearing requests; never print
        # exception reprs, traceback locals, response bodies or account records.
        print('{"passed": false, "stage": "native_rehearsal_failed"}', flush=True)
        sys.exit(1)
