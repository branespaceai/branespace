"""Actual native sign-in joins local context metadata without a remote mirror."""

import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.cli.main import main
from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.governance.identity.contexts import (
    LocalManagedContextError,
    inspect_managed_contexts,
    join_managed_context,
    leave_managed_context,
    read_active_context,
    read_owned_context,
    rejoin_managed_context,
)
from branespace.app.services.governance.identity.local import read_local_identity
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.governance.managed_identity import ManagedContextConfiguration

from . import test_managed_native_flow as native_fixture


@unittest.skipUnless(os.environ.get("BRANESPACE_ID_SOURCE_ROOT"), "explicit ID source not supplied")
class LocalManagedContextCommandTests(unittest.TestCase):
    def setUp(self):
        # Reuse the disposable real ID/HTTPS fixture, not its behavior test.
        self.fixture = native_fixture.ManagedNativeFlowTests()
        self.fixture.addCleanup = self.addCleanup
        self.fixture.setUp()
        self.home = self.fixture.directory / "personal"
        initialize_selected_core(self.home)
        self.personal = read_local_identity(self.home)
        policy = self.fixture.configurations[0]
        self.configuration = ManagedContextConfiguration(
            service_origin=self.fixture.origin,
            store_id=self.fixture.handle.stamp.store_id,
            history_id=self.fixture.handle.stamp.history_id,
            context_id=policy.context_id,
            issuer=policy.issuer,
            discovery_url=policy.discovery_url,
            client_id=policy.client_id,
            redirect_uri=policy.redirect_uri,
            signing_algorithm=policy.signing_algorithm,
            resource=policy.resource,
            issuer_ca_file=policy.tls_ca_file,
            service_ca_file=str(self.fixture.certificate),
        )
        self.common = {"home": self.home, "command_origin": "local.cli"}

    def browser(self, account=0):
        return self.fixture._browser(self.fixture.fixture["accounts"][account])

    def command(self, action, *arguments):
        output, error = StringIO(), StringIO()
        with redirect_stdout(output), redirect_stderr(error):
            code = main(["managed", action, "--home", str(self.home), *arguments])
        return code, output.getvalue(), error.getvalue()

    def test_real_join_restart_inspect_leave_and_exact_rejoin(self):
        configuration_path = self.fixture.directory / "join.json"
        configuration_path.write_text(json.dumps(self.configuration.payload()))
        with patch(
            "branespace.app.services.governance.identity.contexts.join_managed_context",
            side_effect=lambda **kwargs: join_managed_context(opener=self.browser(), **kwargs),
        ):
            code, output, error = self.command("join", "--configuration", str(configuration_path))
        self.assertEqual(code, 0, error)
        joined = inspect_managed_contexts(**self.common)[0]
        self.assertEqual(json.loads(output)["context_id"], joined.context_id)
        self.assertEqual(joined.local_principal_id, self.personal.principal_id)
        admission = {
            "home": self.home,
            "context_id": joined.context_id,
            "expected_revision": 1,
            "expected_configuration_digest": self.configuration.digest,
            "expected_remote_scope": joined.remote_scope,
        }
        self.assertEqual(read_active_context(**admission), joined)
        self.assertNotEqual(joined.remote_scope.principal_id, self.personal.principal_id)
        duplicate = join_managed_context(
            configuration=self.configuration, opener=self.browser(), **self.common
        )
        self.assertEqual(duplicate, joined)
        code, output, error = self.command("inspect", "--context", joined.context_id)
        self.assertEqual(code, 0, error)
        self.assertEqual(json.loads(output)["context_id"], joined.context_id)
        self.assertNotIn("access_token", output)
        self.assertNotIn("password", output)
        self.assertEqual(read_local_identity(self.home), self.personal)
        with closing(sqlite3.connect(database_path(self.home))) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT count(*) FROM branes WHERE brane_type = 'core.conversation'"
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                connection.execute("SELECT count(*) FROM managed_identity_bindings").fetchone()[0],
                0,
            )
            self.assertIsNone(
                connection.execute(
                    "SELECT id FROM branes WHERE id = ?", (joined.remote_scope.principal_id,)
                ).fetchone()
            )
        # Leaving is an offline local mutation. It does not revoke an issuer
        # account or delete origin vault / unresolved-attempt evidence.
        with patch("socket.socket.connect", side_effect=AssertionError("unexpected network")):
            code, output, error = self.command(
                "leave", "--context", joined.context_id, "--expected-revision", "1"
            )
        self.assertEqual(code, 0, error)
        self.assertEqual(json.loads(output)["state"], "left")
        with self.assertRaises(LocalManagedContextError):
            read_active_context(**admission)
        self.assertEqual(
            read_owned_context(home=self.home, context_id=joined.context_id).state, "left"
        )
        with self.assertRaises(LocalManagedContextError):
            join_managed_context(
                configuration=self.configuration, opener=self.browser(), **self.common
            )
        with self.assertRaises(LocalManagedContextError):
            rejoin_managed_context(
                context_id=joined.context_id,
                expected_revision=2,
                opener=self.browser(1),
                **self.common,
            )
        rejoined = rejoin_managed_context(
            context_id=joined.context_id,
            expected_revision=2,
            opener=self.browser(),
            **self.common,
        )
        self.assertEqual(rejoined.context_id, joined.context_id)
        self.assertEqual(rejoined.remote_scope, joined.remote_scope)
        self.assertEqual(rejoined.revision, 3)
        self.assertEqual(inspect_managed_contexts(**self.common), (rejoined,))

    def test_wrong_target_and_revoked_membership_never_persist_a_join(self):
        with self.assertRaises(LocalManagedContextError):
            join_managed_context(
                configuration=replace(self.configuration, store_id=str(uuid4())),
                opener=lambda _: self.fail("wrong target must fail before browser"),
                **self.common,
            )
        self.fixture._membership("revoke", self.fixture.fixture["accounts"][0]["subject"], 1)
        with self.assertRaises(LocalManagedContextError):
            join_managed_context(
                configuration=self.configuration, opener=self.browser(), **self.common
            )
        self.assertEqual(inspect_managed_contexts(**self.common), ())
        self.assertEqual(read_local_identity(self.home), self.personal)

    def test_cli_rejects_secret_or_duplicate_configuration_and_remote_origin(self):
        path = self.fixture.directory / "context.json"
        payload = self.configuration.payload()
        payload["access_token"] = "disposable-must-not-print"
        path.write_text(json.dumps(payload))
        code, output, error = self.command("join", "--configuration", str(path))
        self.assertEqual(code, 1)
        self.assertEqual(output, "")
        self.assertNotIn(payload["access_token"], error)
        path.write_text('{"issuer":"one","issuer":"two"}')
        self.assertEqual(self.command("join", "--configuration", str(path))[0], 1)
        with self.assertRaises(LocalManagedContextError):
            leave_managed_context(
                home=self.home,
                context_id="invalid",
                expected_revision=1,
                command_origin="managed.http",
            )
        self.assertEqual(inspect_managed_contexts(**self.common), ())


class LocalContextStorageFaultTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / "personal"
        initialize_selected_core(self.home)

    def test_removed_target_after_selection_is_never_recreated_by_a_write(self):
        def remove_after_selection(home):
            selected = select_core_storage(home)
            database_path(home).unlink()
            return selected

        with (
            patch(
                "branespace.app.services.governance.identity.storage.select_core_storage",
                side_effect=remove_after_selection,
            ),
            self.assertRaises(LocalManagedContextError),
        ):
            leave_managed_context(
                home=self.home,
                context_id=str(uuid4()),
                expected_revision=1,
                command_origin="local.cli",
            )
        self.assertFalse(database_path(self.home).exists())

    def test_personal_core_replacement_during_login_cannot_receive_the_join(self):
        configuration = ManagedContextConfiguration(
            service_origin="https://core.example.test",
            store_id=str(uuid4()),
            history_id=str(uuid4()),
            context_id="example",
            issuer="https://id.example.test",
            discovery_url="https://id.example.test/.well-known/openid-configuration",
            client_id="native",
            redirect_uri="http://127.0.0.1:31337/oidc/callback",
            signing_algorithm="ES256",
            resource="https://core.example.test",
        )

        def replace_during_login(*_args, **_kwargs):
            self.home.rename(self.root / "old-personal")
            initialize_selected_core(self.home)
            return PrincipalScope(str(uuid4()), str(uuid4()))

        with (
            patch(
                "branespace.app.services.governance.identity.contexts._verified_scope",
                side_effect=replace_during_login,
            ),
            self.assertRaises(LocalManagedContextError),
        ):
            join_managed_context(
                home=self.home, configuration=configuration, command_origin="local.cli"
            )
        self.assertEqual(inspect_managed_contexts(home=self.home, command_origin="local.cli"), ())
