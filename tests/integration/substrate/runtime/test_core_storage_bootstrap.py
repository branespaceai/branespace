from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import (
    _artifact_digest,
    admitted_provider,
    initialize_selected_core,
    select_core_storage,
)
from branespace.app.server.application.main import create_server_app
from branespace.app.services.governance.identity.local import read_local_identity
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage.files import (
    CURRENT_FILENAME,
    STAGED_FILENAME,
    publish_binding,
    read_bindings,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
    run_migrations,
)
from branespace.data_layer.sqlite.substrate.identity.store import SQLiteLocalIdentityStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.domain.governance.identity import LocalIdentityUnavailable
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from tests.integration.substrate.runtime import test_managed_storage_bootstrap as tls
from tests.support.substrate.cli import LocalCliTestCase


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_ROOT"),
    "requires disposable TLS PostgreSQL fixture",
)
class PersonalPostgreSQLStartupTests(tls.PostgreSQLTLSFixture, unittest.TestCase):
    def cli(self, action, *extra, expected=0):
        arguments = [
            sys.executable,
            "-B",
            "-m",
            "branespace",
            action,
            *extra,
            "--home",
            str(self.home),
        ]
        if action == "init" and not extra:
            arguments.extend(
                ("--storage-engine", "postgresql", "--destination", str(self.setup_file))
            )
        result = subprocess.run(
            arguments,
            cwd=self.source,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=45,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        for name in ("BRANESPACE_BOOT_OPERATOR", "BRANESPACE_BOOT_RUNTIME"):
            if secret := self.env.get(name):
                self.assertNotIn(secret, result.stdout + result.stderr)
        return result

    def test_real_cli_initializes_and_server_restarts_with_runtime_credentials_only(self):
        self.assertIn("PostgreSQL", self.cli("init").stdout)
        binding = read_bindings(self.home)[1]
        self.assertEqual(binding.profile, "personal-core.v1")
        self.assertEqual(binding.provider_id, "branespace.storage.postgresql.bundled")
        self.env.pop("BRANESPACE_BOOT_OPERATOR")
        self.python("""
import sys
from pathlib import Path
from fastapi.testclient import TestClient
from unittest.mock import patch
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.server.application.main import create_server_app
home=Path(sys.argv[1])
provider=select_core_storage(home).conversation_storage()
with provider.session(readonly=True) as storage, storage.read_snapshot():
    principal=storage.local_identity.read().principal_id
for _ in range(2):
    with patch('branespace.app.server.application.main._generate_http_command_authority_secret',
               return_value='disposable-startup-proof'), TestClient(
        create_server_app(app_home=home), headers={'Authorization': 'Bearer disposable-startup-proof'}
    ) as client:
        response=client.get('/api/v1/identity/local')
        assert response.status_code == 200, response.text
        assert response.json()['principal_id'] == principal
""")
        self.cli("init", "--storage-engine", "postgresql")
        self.cli("dev")
        self.assertIn("Core storage: postgresql (ready)", self.cli("doctor").stdout)
        self.assertEqual(read_bindings(self.home)[1], binding)

    def test_public_serve_starts_and_stops_with_runtime_credential_only(self):
        self.cli("init")
        self.env.pop("BRANESPACE_BOOT_OPERATOR")
        self.python("""
import os,signal,socket,subprocess,sys,time
from urllib.error import HTTPError,URLError
from urllib.request import urlopen
with socket.socket() as reservation:
    reservation.bind(('127.0.0.1',0)); port=reservation.getsockname()[1]
process=subprocess.Popen([sys.executable,'-B','-m','branespace','serve','--home',sys.argv[1],
                          '--host','127.0.0.1','--port',str(port)],
                         stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
try:
    deadline=time.monotonic()+15
    while time.monotonic()<deadline:
        assert process.poll() is None, 'Core exited before listening'
        try: urlopen(f'http://127.0.0.1:{port}/api/v1/identity/local',timeout=1)
        except HTTPError as error:
            assert error.code==401
            break
        except URLError: time.sleep(.1)
        else: raise AssertionError('Identity was disclosed without local HTTP authority')
    else: raise AssertionError('Core did not start within the fixture deadline')
finally:
    process.terminate()
    try: output,error=process.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill(); process.communicate(); raise
assert process.returncode in (0,-signal.SIGTERM),(process.returncode,output,error)
assert 'Application shutdown complete.' in error,error
assert 'Traceback' not in error,error
assert os.environ['BRANESPACE_BOOT_RUNTIME'] not in output+error
""")

    def test_changed_engine_or_destination_cannot_replace_a_bound_store(self):
        self.cli("init")
        before = read_bindings(self.home)
        self.cli("init", "--storage-engine", "sqlite", expected=1)
        self.destination["namespace"] += "_other"
        self.setup_file.write_text(json.dumps(self.destination))
        self.cli("init", expected=1)
        self.assertEqual(read_bindings(self.home), before)
        self.cli("dev")

    def test_local_snapshot_never_certifies_an_unrelated_file_as_selected_remote_data(self):
        self.cli("init")
        self.env.pop("BRANESPACE_BOOT_OPERATOR")
        self.env.pop("BRANESPACE_BOOT_RUNTIME")
        for local_file_exists in (False, True):
            with self.subTest(local_file_exists=local_file_exists):
                if local_file_exists:
                    self.python("""
import shutil,sys
from pathlib import Path
from branespace.app.runtime.storage.selection import initialize_selected_core
home=Path(sys.argv[1]); local=home.parent/'unrelated'
initialize_selected_core(local)
shutil.copy2(local/'data/branespace.sqlite3',home/'data/branespace.sqlite3')
""")
                destination = self.root / "snapshot"
                result = self.cli(
                    "backup",
                    "create",
                    "--destination",
                    str(destination),
                    "--confirm-stopped",
                    expected=1,
                )
                self.assertIn("cannot capture or restore the selected Core storage", result.stderr)
                self.assertFalse(destination.exists())

    def test_a_concurrent_different_selection_cannot_satisfy_the_requested_engine(self):
        self.cli("init")
        before = read_bindings(self.home)
        self.python("""
import sys
from unittest.mock import patch
from branespace.app.cli.main import main
from branespace.bootstrap.storage.files import read_bindings
first=True
def initially_blank(*args,**kwargs):
    global first
    if first:
        first=False
        return None,None
    return read_bindings(*args,**kwargs)
# The first observation precedes the other initializer's publication; the
# decisive read sees its real admitted store. No native factory is substituted.
with patch('branespace.app.runtime.storage.selection.read_bindings',initially_blank):
    assert main(['init','--home',sys.argv[1],'--storage-engine','sqlite'])==1
""")
        self.assertEqual(read_bindings(self.home), before)

    def test_forward_maintenance_preserves_private_identity_and_rejects_old_sessions(self):
        self.cli("init")
        with patch.dict(os.environ, self.env):
            selected = select_core_storage(self.home)
        configuration = selected.plugin_configuration_storage()
        reader = configuration.preparation_reader()
        self.addCleanup(reader.close)
        with patch.dict(os.environ, self.env):
            cursor = reader.read().cursor
        self.python("""
import json,sys
from pathlib import Path
from branespace.app.runtime.storage.selection import select_core_storage
home=Path(sys.argv[1]); selected=select_core_storage(home)
with selected.conversation_storage().session(readonly=True) as storage, storage.read_snapshot():
    (home/'principal-proof.json').write_text(json.dumps(storage.local_identity.read().principal_id))
""")
        before = read_bindings(self.home)[1]
        self.upgrade()
        self.cli("dev", expected=1)
        self.assertIn("Forward migrations applied this run: 1", self.cli("storage-maintain").stdout)
        after = read_bindings(self.home)[1]
        self.assertEqual(after.identity, before.identity)
        self.assertEqual(after.selection_revision, 2)
        with patch.dict(os.environ, self.env):
            with (
                self.assertRaises((CoreStorageUnavailable, ConversationStorageError)),
                selected.conversation_storage().session(),
            ):
                self.fail("old conversation selection admitted")
            with self.assertRaises(PluginConfigurationStorageError), configuration.session():
                self.fail("old configuration selection admitted")
            with self.assertRaises(ProfilePreparationChangesUnavailable):
                reader.read(cursor=cursor)
        self.cli("storage-maintain")
        self.python("""
import json,sys
from pathlib import Path
from branespace.app.runtime.storage.selection import select_core_storage
home=Path(sys.argv[1]); selected=select_core_storage(home)
with selected.conversation_storage().session(readonly=True) as storage, storage.read_snapshot():
    assert storage.local_identity.read().principal_id == json.loads((home/'principal-proof.json').read_text())
    admissions=storage.events.list_events_by_type(event_types=('kernel.storage.provider_admitted.v1',))
    assert len(admissions)==1
""")

    def test_lost_initialization_publication_resumes_exact_staged_identity(self):
        self.python(
            """
import os,sys
from pathlib import Path
from unittest.mock import patch
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.bootstrap.storage.files import publish_binding
def lose(home, binding, *, current=False):
    if current: os._exit(87)
    return publish_binding(home,binding)
with patch('branespace.app.runtime.storage.selection.publish_binding', lose):
    initialize_selected_core(Path(sys.argv[1]), engine='postgresql', destination=Path(sys.argv[2]))
""",
            expected=87,
        )
        staged, current = read_bindings(self.home)
        self.assertIsNotNone(staged)
        self.assertIsNone(current)
        self.cli("init")
        self.assertEqual(read_bindings(self.home)[1], staged)
        self.cli("init")

    def test_partial_maintenance_retains_exact_target_until_explicit_resume(self):
        self.cli("init")
        before = read_bindings(self.home)[1]
        self.upgrade()
        self.python(
            """
import os,sys
from pathlib import Path
from unittest.mock import patch
from branespace.app.runtime.storage.maintenance import maintain_selected_core
from branespace.data_layer.postgresql.runtime.provider_selection import run_forward_migrations
def interrupt(connection):
    run_forward_migrations(connection)
    os._exit(87)
with patch('branespace.data_layer.postgresql.runtime.provider_selection.run_forward_migrations', interrupt):
    maintain_selected_core(Path(sys.argv[1]))
""",
            expected=87,
        )
        self.assertEqual(read_bindings(self.home)[1], before)
        self.cli("dev", expected=1)
        self.cli("storage-maintain")
        self.assertEqual(read_bindings(self.home)[1].selection_revision, 2)
        self.cli("dev")

    def test_unsafe_runtime_maintenance_privilege_blocks_startup(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection

        self.cli("init")
        with open_connection(self.operator) as connection:
            connection.execute(
                sql.SQL("GRANT CREATE ON SCHEMA {} TO {}").format(
                    sql.Identifier(self.namespace), sql.Identifier(self.role)
                )
            )
        self.cli("dev", expected=1)
        with open_connection(self.operator) as connection:
            connection.execute(
                sql.SQL("REVOKE CREATE ON SCHEMA {} FROM {}").format(
                    sql.Identifier(self.namespace), sql.Identifier(self.role)
                )
            )
        self.cli("dev")

    def test_runtime_truncate_privilege_blocks_startup(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection

        self.cli("init")
        with open_connection(self.operator) as connection:
            connection.execute(
                sql.SQL("GRANT TRUNCATE ON events TO {}").format(sql.Identifier(self.role))
            )
        self.cli("dev", expected=1)

    def test_personal_maintenance_cannot_enter_a_managed_namespace(self):
        tls.PostgreSQLTLSFixture.cli(self, "init")
        before = read_bindings(self.home)
        self.cli("storage-maintain", expected=1)
        self.cli("dev", expected=1)
        self.assertEqual(read_bindings(self.home), before)
        self.python("""
import sys
from pathlib import Path
from branespace.app.runtime.storage.destination_input import load_destination_bytes
from branespace.app.runtime.storage.managed import select_managed_core_storage
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.data_layer.postgresql.database.destination import PostgreSQLCoreDestination
from branespace.data_layer.postgresql.runtime.personal import PostgreSQLPersonalCoreStorageBootstrap
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
vault=default_secret_vault_registry()
selected=select_managed_core_storage(Path(sys.argv[1]),vault=vault)
destination=PostgreSQLCoreDestination.from_bytes(load_destination_bytes(Path(sys.argv[2])))
bootstrap=PostgreSQLPersonalCoreStorageBootstrap(destination.operator(vault),destination.runtime(vault))
for action in (bootstrap.initialize, bootstrap.require_maintenance_target):
    try: action(selected.identity)
    except CoreStorageUnavailable: pass
    else: raise AssertionError('personal entrypoint admitted a managed namespace')
""")

    def test_personal_runtime_custody_excludes_remote_maintenance_before_dispatch(self):
        from branespace.bootstrap.storage.runtime import personal_storage_runtime

        self.cli("init")
        before = read_bindings(self.home)
        self.upgrade()
        with personal_storage_runtime(self.home):
            self.cli("storage-maintain", expected=1)
            self.assertEqual(read_bindings(self.home), before)
        self.cli("storage-maintain")

    def test_normal_server_applies_and_reopens_foundation_on_selected_postgresql(self):
        self.cli("init")
        self.env.pop("BRANESPACE_BOOT_OPERATOR")
        self.python(
            """
import sys
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from branespace.app.server.application.main import create_server_app
sys.path.append(REPOSITORY)
from tests.integration.onboarding import test_first_run_runtime_expansion as foundation
home=Path(sys.argv[1])
roots=foundation.stage_first_run_bundle_catalogs(home/'catalogs')
with foundation.ollama_fixture() as url:
    for fresh in (True,False):
        with patch('branespace.app.server.application.main._generate_http_command_authority_secret',
                   return_value='disposable-startup-proof'), TestClient(
            create_server_app(app_home=home,plugin_source_roots=roots,
                              reconcile_standard_agentic_foundation_on_start=True),
            headers={'Authorization':'Bearer disposable-startup-proof'}
        ) as client:
            if fresh:
                selection={'provider_key':'ollama','model_id':foundation.MODEL_ID,
                           'settings':{'base_url':url},'secret_values':{}}
                response=client.post('/api/v1/onboarding/apply',
                                     json={'inference':selection,'embedding':selection})
            else: response=client.get('/api/v1/onboarding')
            assert response.status_code==200,response.text
            assert response.json()['state']=='configured',response.text
            for endpoint in ('/api/v1/plugins','/api/v1/identity/local'):
                response=client.get(endpoint)
                assert response.status_code==200,response.text
            if fresh:
                response=client.post('/api/v1/agent-sessions',json={},
                                     headers={'Idempotency-Key':'first-conversation'})
                assert response.status_code==201,response.text
                session_id=response.json()['session']['session_id']
            for endpoint in ('/api/v1/agent-sessions',
                             '/api/v1/agent-sessions/'+session_id):
                response=client.get(endpoint)
                assert response.status_code==200,response.text
""".replace("REPOSITORY", repr(str(Path(__file__).resolve().parents[4]))),
            timeout=90,
        )


class CoreStorageBootstrapTests(LocalCliTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.home = self.root / "home"

    def test_public_factory_opens_exact_destination_without_private_host_modules(self):
        scenario = """
import importlib.abc
import sys
from pathlib import Path
from uuid import uuid4

class WithoutHost(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith(('branespace.app', 'branespace.bootstrap', 'branespace.surfaces')):
            raise AssertionError('storage factory imported a private host module: ' + fullname)
sys.meta_path.insert(0, WithoutHost())
from branespace.plugin_api.infrastructure.core_storage_v1 import CoreStorageContext
from branespace.kernel.domain.substrate.storage import CoreStoreIdentity, CoreStorageRevision
from branespace.data_layer.sqlite.runtime.provider import compose_core_storage

class NoCredentials:
    def read_secret(self, ref):
        raise AssertionError('local factory requested a credential')

destination = Path(sys.argv[1]).resolve() / 'explicitly-selected.sqlite3'
identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), 'a' * 64)
revision = CoreStorageRevision(identity, 1, 'b' * 64, 'a' * 64)
context = CoreStorageContext(revision, destination, NoCredentials())
services = compose_core_storage(context)
assert not destination.exists(), 'composition initialized storage implicitly'
assert services.bootstrap.initialize(identity) > 0
services.bootstrap.require_ready(identity)
services.require_revision()
with services.conversations.session(readonly=True) as session, session.read_snapshot():
    assert any(event.event_type == 'kernel.storage.initialized.v1' for event in session.events.list_events())
assert services.bootstrap.initialize(identity) == 0
assert destination.is_file()
assert not any(name.startswith(('branespace.app', 'branespace.bootstrap', 'branespace.surfaces'))
               for name in sys.modules)
"""
        result = subprocess.run(
            [sys.executable, "-B", "-c", scenario, str(self.root)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_cli_default_is_private_offline_and_restart_stable(self):
        from branespace.app.runtime.storage import selection
        from branespace.app.runtime.storage_setup.profiles import binding_profile

        with patch("socket.socket.connect", side_effect=AssertionError("unexpected network")):
            code, output, error = self.run_cli(["init", "--home", str(self.home)])
            self.assertEqual(code, 0, output + error)
            identity = read_local_identity(self.home)
            staged, current = read_bindings(self.home)
            self.assertEqual(staged, current)
            admitted_provider.cache_clear()
            self.addCleanup(admitted_provider.cache_clear)
            with patch.object(selection, "_artifact_digest", wraps=_artifact_digest) as checked:
                with select_core_storage(self.home) as selected:
                    self.assertEqual(current, selected.binding)
                descriptor = binding_profile(self.home, current).provider
                self.assertEqual(current.provider_id, descriptor.provider_id)
                self.assertEqual(current.artifact_digest, descriptor.artifact_digest)
                checked.assert_called_once()
            for filename in (STAGED_FILENAME, CURRENT_FILENAME):
                self.assertEqual((self.home / "config" / filename).stat().st_mode & 0o777, 0o600)
            self.assertEqual(initialize_selected_core(self.home).applied_count, 0)
            self.assertEqual(read_local_identity(self.home), identity)
            self.assertEqual(select_core_storage(self.home).binding, current)
            with patch.object(selection, "_artifact_digest", return_value="0" * 64) as changed:
                with self.assertRaisesRegex(CoreStorageUnavailable, "storage artifact changed"):
                    selection._selected_provider(current, self.home, fresh=True)
                admitted_provider.cache_clear()
                with self.assertRaisesRegex(CoreStorageUnavailable, "storage artifact changed"):
                    select_core_storage(self.home)
                self.assertEqual(changed.call_count, 2)

    def test_unknown_engines_fail_before_creating_home(self):
        for engine in ("", "mssql", "unknown"):
            with self.subTest(engine=engine):
                code, _, error = self.run_cli(
                    [
                        "init",
                        "--home",
                        str(self.home),
                        "--storage-engine",
                        engine,
                    ]
                )
                self.assertEqual(code, 1)
                self.assertIn("not admitted", error)
                self.assertFalse(self.home.exists())

    def test_server_engines_require_explicit_destination_before_creating_home(self):
        for engine in ("postgresql", "oracle", "mysql", "sqlserver"):
            with self.subTest(engine=engine):
                code, _, error = self.run_cli(
                    ["init", "--home", str(self.home), "--storage-engine", engine]
                )
                self.assertEqual(code, 1)
                self.assertIn("destination", error)
                self.assertFalse(self.home.exists())

    def test_existing_unbound_database_is_never_adopted(self):
        ensure_home(self.home)
        initialize_database(self.home)
        before = database_path(self.home).read_bytes()
        code, _, error = self.run_cli(["init", "--home", str(self.home)])
        self.assertEqual(code, 1)
        self.assertIn("refusing adoption", error)
        self.assertEqual(database_path(self.home).read_bytes(), before)
        self.assertEqual(read_bindings(self.home), (None, None))

    def test_partial_schema_resumes_only_its_exact_staged_receipt(self):
        def interrupted(connection, migrations):
            run_migrations(connection, migrations[:3])
            raise OSError("disposable initialization interruption")

        with (
            patch(
                "branespace.data_layer.sqlite.runtime.initialization.run_migrations",
                side_effect=interrupted,
            ),
            self.assertRaises(CoreStorageUnavailable),
        ):
            initialize_selected_core(self.home)
        staged, current = read_bindings(self.home)
        self.assertIsNotNone(staged)
        self.assertIsNone(current)
        with self.assertRaises(CoreStorageUnavailable):
            create_server_app(app_home=self.home)
        initialize_selected_core(self.home)
        self.assertEqual(select_core_storage(self.home).binding, staged)

    def test_database_confirmation_without_binding_acknowledgement_is_recovered(self):
        def interrupted(home, binding, *, current=False):
            if current:
                raise OSError("disposable publication failure")
            return publish_binding(home, binding)

        with (
            patch(
                "branespace.app.runtime.storage.selection.publish_binding", side_effect=interrupted
            ),
            self.assertRaises(CoreStorageUnavailable),
        ):
            initialize_selected_core(self.home)
        staged, current = read_bindings(self.home)
        self.assertIsNone(current)
        with self.assertRaises(LocalIdentityUnavailable):
            read_local_identity(self.home)
        # Inspect the unacknowledged durable fact through its concrete owner;
        # ordinary application reads must await successful storage admission.
        with closing(connect_database(database_path(self.home))) as connection:
            principal = SQLiteLocalIdentityStore(
                connection, transactions=SQLiteUnitOfWork(connection)
            ).read()
        with self.assertRaises(CoreStorageUnavailable):
            select_core_storage(self.home)
        initialize_selected_core(self.home)
        self.assertEqual(select_core_storage(self.home).binding, staged)
        self.assertEqual(read_local_identity(self.home), principal)
        with closing(connect_database(database_path(self.home))) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM events").fetchone()[0], 6)

    def test_binding_published_but_acknowledgement_lost_is_not_reinitialized(self):
        def lost(home, binding, *, current=False):
            result = publish_binding(home, binding, current=current)
            if current:
                raise OSError("disposable acknowledgement loss")
            return result

        with (
            patch("branespace.app.runtime.storage.selection.publish_binding", side_effect=lost),
            self.assertRaises(CoreStorageUnavailable),
        ):
            initialize_selected_core(self.home)
        selected = select_core_storage(self.home)
        self.assertEqual(initialize_selected_core(self.home).applied_count, 0)
        self.assertEqual(select_core_storage(self.home).binding, selected.binding)

    def test_process_death_immediately_after_binding_publication_is_recoverable(self):
        # A stable source copy keeps this process-death experiment independent
        # of simultaneous development edits to the admitted package artifact.
        source = self.root / "frozen-source"
        shutil.copytree(
            Path(__file__).resolve().parents[4] / "branespace",
            source / "branespace",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        script = """
import os
import sys
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from branespace.app.runtime.storage.selection import initialize_selected_core
rename = os.rename
def crash_after_publication(source, destination, **options):
    rename(source, destination, **options)
    if destination == sys.argv[2]:
        os._exit(87)
with patch('branespace.bootstrap.storage.files.os.rename', crash_after_publication):
    initialize_selected_core(Path(sys.argv[1]))
"""
        for filename in (STAGED_FILENAME, CURRENT_FILENAME):
            with self.subTest(filename=filename):
                home = self.root / filename
                result = subprocess.run(
                    [sys.executable, "-B", "-c", script, str(home), filename],
                    capture_output=True,
                    text=True,
                    timeout=20,
                    cwd=source,
                )
                self.assertEqual(result.returncode, 87, result.stderr)
                self.assertEqual((home / "config" / filename).stat().st_nlink, 1)
                staged, _ = read_bindings(home)
                recovered = subprocess.run(
                    [sys.executable, "-B", "-c", script, str(home), "no-interruption"],
                    capture_output=True,
                    text=True,
                    timeout=20,
                    cwd=source,
                )
                self.assertEqual(recovered.returncode, 0, recovered.stderr)
                self.assertEqual(read_bindings(home), (staged, staged))
                with closing(connect_database(database_path(home))) as connection:
                    self.assertEqual(
                        connection.execute("SELECT count(*) FROM events").fetchone()[0], 6
                    )

    def test_swapped_store_is_rejected_before_server_or_command_execution(self):
        initialize_selected_core(self.home)
        other = self.root / "other"
        initialize_selected_core(other)
        shutil.copyfile(database_path(other), database_path(self.home))
        with self.assertRaises(CoreStorageUnavailable):
            create_server_app(app_home=self.home)
        code, _, error = self.run_cli(["plugins", "list", "--home", str(self.home)])
        self.assertEqual(code, 1)
        self.assertIn("does not match", error)

    def test_foreign_hardlink_is_never_treated_as_recoverable_publication(self):
        initialize_selected_core(self.home)
        published = self.home / "config" / CURRENT_FILENAME
        foreign = self.home / "config" / "foreign.json"
        os.link(published, foreign)
        before = published.read_bytes()
        with self.assertRaises(CoreStorageUnavailable):
            initialize_selected_core(self.home)
        self.assertEqual(published.read_bytes(), before)
        self.assertTrue(foreign.exists())
        self.assertEqual(published.stat().st_nlink, 2)

    def test_selected_providers_and_retained_reader_reject_later_store_replacement(self):
        initialize_selected_core(self.home)
        selected = select_core_storage(self.home)
        conversations = selected.conversation_storage()
        configuration = selected.plugin_configuration_storage()
        reader = configuration.preparation_reader()
        self.addCleanup(reader.close)
        cursor = reader.read().cursor
        other = self.root / "foreign"
        initialize_selected_core(other)
        replacement = self.root / "replacement.sqlite3"
        shutil.copyfile(database_path(other), replacement)
        replacement.replace(database_path(self.home))
        with self.assertRaises(ConversationStorageError), conversations.session():
            self.fail("Selected conversation provider reopened a foreign namespace")
        with self.assertRaises(PluginConfigurationStorageError), configuration.session():
            self.fail("Selected configuration provider reopened a foreign namespace")
        with self.assertRaises(ProfilePreparationChangesUnavailable):
            reader.read(cursor=cursor)

    def test_selected_namespace_provenance_corruption_denies_sessions_and_cursors(self):
        initialize_selected_core(self.home)
        selected = select_core_storage(self.home)
        reader = selected.plugin_configuration_storage().preparation_reader()
        self.addCleanup(reader.close)
        cursor = reader.read().cursor
        with closing(connect_database(database_path(self.home))) as connection:
            confirmation = connection.execute(
                "SELECT id FROM events WHERE event_type='kernel.storage.initialized.v1'"
            ).fetchone()[0]
            connection.execute(
                "UPDATE branes SET source_event_id=? WHERE id=?",
                (confirmation, selected.binding.store_id),
            )
        with self.assertRaises(ConversationStorageError), selected.conversation_storage().session():
            self.fail("Corrupt namespace provenance admitted a session")
        with self.assertRaises(ProfilePreparationChangesUnavailable):
            reader.read(cursor=cursor)

    def test_changed_binding_or_artifact_requires_recovery_without_mutation(self):
        initialize_selected_core(self.home)
        before = database_path(self.home).read_bytes()
        staged, _ = read_bindings(self.home)
        for field, value in (("provider_id", "example.postgresql"), ("artifact_digest", "0" * 64)):
            with self.subTest(field=field):
                payload = json.loads(staged.to_bytes())
                payload[field] = value
                raw = (json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n").encode()
                for name in (STAGED_FILENAME, CURRENT_FILENAME):
                    (self.home / "config" / name).write_bytes(raw)
                with self.assertRaises(CoreStorageUnavailable):
                    select_core_storage(self.home)
                self.assertEqual(database_path(self.home).read_bytes(), before)
        for name in (STAGED_FILENAME, CURRENT_FILENAME):
            (self.home / "config" / name).write_bytes(staged.to_bytes())

    def test_concurrent_initializers_share_one_namespace_and_principal(self):
        admitted_provider()
        barrier = Barrier(3)

        def initialize(_):
            barrier.wait(timeout=5)
            initialize_selected_core(self.home)
            return select_core_storage(self.home).binding

        with ThreadPoolExecutor(max_workers=3) as pool:
            bindings = tuple(pool.map(initialize, range(3)))
        self.assertEqual(len(set(bindings)), 1)
        with closing(connect_database(database_path(self.home))) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM events").fetchone()[0], 6)

    def test_package_digest_is_path_independent_and_changes_with_resources(self):
        source = self.root / "package"
        source.mkdir()
        (source / "__init__.py").write_text("x = 1\n")
        (source / "schema.sql").write_text("SELECT 1;\n")
        cache = source / "__pycache__"
        cache.mkdir()
        (cache / "ignored.py").write_text("not artifact content")
        baseline = _artifact_digest(source)
        wheel = self.root / "package.zip"
        with zipfile.ZipFile(wheel, "w") as archive:
            for path in source.iterdir():
                if path.is_file():
                    archive.write(path, path.name)
        with zipfile.ZipFile(wheel) as archive:
            self.assertEqual(_artifact_digest(zipfile.Path(archive)), baseline)
        (source / "schema.sql").write_text("SELECT 2;\n")
        self.assertNotEqual(_artifact_digest(source), baseline)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLCoreBootstrapPortTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.postgresql.database.connection import PostgreSQLDestination
        from branespace.data_layer.postgresql.runtime.initialization import (
            PostgreSQLCoreStorageBootstrap,
        )
        from branespace.kernel.domain.substrate.storage import CoreStoreIdentity
        from branespace.kernel.ports.substrate.storage import CoreStorageBootstrap
        from tests.integration.substrate.persistence.test_conversation_storage import (
            _drop_owned_namespace,
        )

        settings = dict(
            line.split("=", 1)
            for line in Path(os.environ["BRANESPACE_TEST_POSTGRES_ENV"]).read_text().splitlines()
            if line and not line.startswith("#")
        )
        self.destination = PostgreSQLDestination(
            host="127.0.0.1",
            port=int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"]),
            database=settings["POSTGRES_DB"],
            user=settings["POSTGRES_USER"],
            namespace="rd_bootstrap_" + uuid4().hex,
            password=lambda: settings["POSTGRES_PASSWORD"],
            local_tcp=True,
        )
        self.addCleanup(_drop_owned_namespace, self.destination)
        self.bootstrap: CoreStorageBootstrap = PostgreSQLCoreStorageBootstrap(self.destination)
        self.identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)

    def snapshot(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection

        with open_connection(
            self.destination, namespace_required=False, readonly=True
        ) as connection:
            tables = tuple(
                row["table_name"]
                for row in connection.execute(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema=%s ORDER BY table_name",
                    (self.destination.namespace,),
                )
            )
            contents = {}
            for table in ("core_storage_identity", "core_schema_migrations", "events", "branes"):
                if table in tables:
                    rows = connection.execute(
                        sql.SQL("SELECT row_to_json(t)::text AS row FROM {} t").format(
                            sql.Identifier(table)
                        )
                    ).fetchall()
                    contents[table] = tuple(sorted(row["row"] for row in rows))
            return tables, contents

    def test_readiness_does_not_create_an_absent_namespace(self):
        before = self.snapshot()
        with self.assertRaises(CoreStorageUnavailable):
            self.bootstrap.require_ready(self.identity)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(before, ((), {}))

    def test_exact_initialization_reports_migrations_and_repeated_admission_writes_nothing(self):
        from branespace.data_layer.postgresql.database.migrations import load_migrations

        self.assertEqual(self.bootstrap.initialize(self.identity), len(load_migrations()))
        before = self.snapshot()
        for _ in range(2):
            self.bootstrap.require_ready(self.identity)
            self.assertEqual(self.bootstrap.initialize(self.identity), 0)
        self.assertEqual(self.snapshot(), before)

    def test_all_identity_components_are_required_for_readiness_and_initialization(self):
        self.bootstrap.initialize(self.identity)
        before = self.snapshot()
        for field in ("store_id", "history_id", "initialization_id", "bootstrap_digest"):
            changed = replace(
                self.identity, **{field: "b" * 64 if field == "bootstrap_digest" else str(uuid4())}
            )
            for operation in (self.bootstrap.require_ready, self.bootstrap.initialize):
                with (
                    self.subTest(field=field, operation=operation.__name__),
                    self.assertRaises(CoreStorageUnavailable),
                ):
                    operation(changed)
                self.assertEqual(self.snapshot(), before)

    def test_partial_initialization_resumes_only_the_exact_intent_and_reports_remaining_migrations(
        self,
    ):
        from branespace.data_layer.postgresql.database import migrations, schema

        expected = migrations.load_migrations()

        def interrupt(connection):
            with patch.object(migrations, "load_migrations", return_value=expected[:3]):
                migrations.run_forward_migrations(connection)
            raise RuntimeError("fixture interruption after three committed migrations")

        with (
            patch.object(schema, "run_forward_migrations", side_effect=interrupt),
            self.assertRaisesRegex(RuntimeError, "fixture interruption"),
        ):
            self.bootstrap.initialize(self.identity)
        before = self.snapshot()
        with self.assertRaises(CoreStorageUnavailable):
            self.bootstrap.require_ready(self.identity)
        with self.assertRaises(CoreStorageUnavailable):
            self.bootstrap.initialize(replace(self.identity, initialization_id=str(uuid4())))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.bootstrap.initialize(self.identity), len(expected) - 3)
        self.bootstrap.require_ready(self.identity)

    def test_new_schema_requires_maintenance_and_is_not_applied_by_initialization_or_readiness(
        self,
    ):
        from branespace.data_layer.postgresql.database import migrations

        self.bootstrap.initialize(self.identity)
        before = self.snapshot()
        package = Path(self.enterContext(tempfile.TemporaryDirectory())) / "migrations"
        shutil.copytree(
            migrations.resources.files("branespace.data_layer.postgresql.migrations"), package
        )
        (package / "substrate/9999_fixture.sql").write_text(
            "CREATE TABLE forbidden_implicit_upgrade (value TEXT);"
        )
        with patch.object(migrations.resources, "files", return_value=package):
            for operation in (self.bootstrap.require_ready, self.bootstrap.initialize):
                with (
                    self.subTest(operation=operation.__name__),
                    self.assertRaises(CoreStorageUnavailable),
                ):
                    operation(self.identity)
        self.assertEqual(self.snapshot(), before)

    def test_foreign_populated_namespace_is_neither_adopted_nor_modified(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection

        with open_connection(self.destination, namespace_required=False) as connection:
            connection.execute(
                sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.destination.namespace))
            )
            connection.execute("CREATE TABLE foreign_marker (value TEXT)")
            connection.execute("INSERT INTO foreign_marker VALUES ('retained')")
        before = self.snapshot()
        for operation in (self.bootstrap.require_ready, self.bootstrap.initialize):
            with (
                self.subTest(operation=operation.__name__),
                self.assertRaises(CoreStorageUnavailable),
            ):
                operation(self.identity)
        self.assertEqual(self.snapshot(), before)
        with open_connection(self.destination, readonly=True) as connection:
            self.assertEqual(
                connection.execute("SELECT value FROM foreign_marker").fetchone()["value"],
                "retained",
            )

    def test_unknown_initialization_outcome_is_not_reclassified(self):
        from branespace.data_layer.postgresql.runtime import initialization
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )

        unknown = TransactionCommitOutcomeUnknownError("fixture unknown acknowledgement")
        with (
            patch.object(initialization, "initialize_postgresql_core", side_effect=unknown),
            self.assertRaises(TransactionCommitOutcomeUnknownError) as caught,
        ):
            self.bootstrap.initialize(self.identity)
        self.assertIs(caught.exception, unknown)
