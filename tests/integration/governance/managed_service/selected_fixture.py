"""Owned disposable ID/Core processes configured through the actual captain CLI.

Call ``start`` only after coordinating the R&D source freeze. This is rehearsal
support, not a release artifact or a selectable-backend qualification claim.
Returned public paths contain no database credentials or account passwords.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import sysconfig
import tempfile
import time
import unittest
import venv
from pathlib import Path
from urllib.parse import quote, urlencode
from uuid import uuid4

from cryptography import x509
from cryptography.hazmat.primitives import serialization

from tests.integration.governance.managed_access.test_native_tls import _certificate
from tests.integration.substrate.runtime.test_managed_storage_bootstrap import (
    ManagedStorageBootstrapTests,
)
from tests.support.plugins.catalog import CORE_PLUGIN_SOURCE_ROOT

ENGINE_PLUGIN = "ai.branespace.core.agentic_engine"
MODEL_PLUGIN = "ai.branespace.fixture.external_history_model"
MODEL_ID = "external-history-model-v1"


def _private_json(path: Path, value) -> None:
    with path.open("x", encoding="utf-8") as output:
        path.chmod(0o600)
        json.dump(value, output, sort_keys=True)


def _ports(count: int) -> list[int]:
    reservations = [socket.socket() for _ in range(count)]
    try:
        for reservation in reservations:
            reservation.bind(("127.0.0.1", 0))
        return [reservation.getsockname()[1] for reservation in reservations]
    finally:
        for reservation in reservations:
            reservation.close()


class SelectedManagedFixture(unittest.TestCase):
    """Cleanup stack plus a public command API for the three-origin browser owner."""

    _cleanup = ManagedStorageBootstrapTests._cleanup

    def start(self):
        """Freeze Core once, initialize a blank selected service, then launch it."""
        try:
            ManagedStorageBootstrapTests.setUp(self)
            self.source_root = self.source
            self._frozen_interpreter()
            self.captain_home = self.home
            self.certificate, self.key = _certificate(self.root)
            self.trust = ssl.create_default_context(cafile=str(self.certificate))
            public_key = x509.load_pem_x509_certificate(self.certificate.read_bytes()).public_key()
            der = public_key.public_bytes(
                serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
            )
            self.spki = base64.b64encode(hashlib.sha256(der).digest()).decode()
            port, *callback_ports = _ports(4)
            self.service_origin = f"https://127.0.0.1:{port}"
            self.callbacks = [f"http://127.0.0.1:{p}/oidc/callback" for p in callback_ports]
            self._plugins()
            self._start_identity()
            self._configuration(port)
            self.cli(["init", "--destination", str(self.setup_file)])
            for plugin in (
                "ai.branespace.core.models",
                "ai.branespace.core.agent_runtime",
                MODEL_PLUGIN,
                ENGINE_PLUGIN,
            ):
                for action in ("install", "enable"):
                    self.cli(["plugin", action, plugin])
            # Contract stewards are inert manifests with no runtime entrypoint.
            # Only executable providers receive canonical activation receipts.
            for plugin in (MODEL_PLUGIN, ENGINE_PLUGIN):
                self.cli(["plugin", "activate", plugin])
            self.preset = self.cli(
                [
                    "preset",
                    "create",
                    "--display-name",
                    "Deterministic managed rehearsal",
                    "--agent-provider-id",
                    ENGINE_PLUGIN + ".agent_run",
                    "--agent-provider-plugin-id",
                    ENGINE_PLUGIN,
                    "--model-provider-id",
                    MODEL_PLUGIN + ".default",
                    "--model-provider-plugin-id",
                    MODEL_PLUGIN,
                    "--model-id",
                    MODEL_ID,
                ]
            )["preset"]
            self.cli(
                [
                    "model-authority",
                    "grant",
                    "--caller-plugin-id",
                    ENGINE_PLUGIN,
                    "--provider-id",
                    MODEL_PLUGIN + ".default",
                    "--model-id",
                    MODEL_ID,
                ]
            )
            self.memberships = [
                self.cli(["identity", "provision", "--subject", account["subject"]])
                for account in self.identity["accounts"]
            ]
            self._start_service()
            self._context_files()
            return self
        except BaseException:
            # Keep private failure evidence before deleting disposable credentials.
            evidence = Path(tempfile.mkdtemp(prefix="managed-rehearsal-failure-"))
            if hasattr(self, "root"):
                for path in self.root.glob("*.log"):
                    shutil.copyfile(path, evidence / path.name)
                    (evidence / path.name).chmod(0o600)
            self.doCleanups()
            raise RuntimeError(
                f"Selected rehearsal failed; private diagnostics: {evidence}"
            ) from None

    def close(self):
        self.doCleanups()

    def _frozen_interpreter(self):
        """Isolated workers must resolve this source even when Python ignores cwd."""
        environment = self.root / "interpreter"
        venv.EnvBuilder(with_pip=False).create(environment)
        self.interpreter = environment / "bin/python"
        packages = (
            environment
            / f"lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages"
        )
        # A plain .pth path adds dependencies without executing the live editable
        # install's .pth file. Frozen Core precedes that dependency directory.
        (packages / "rehearsal.pth").write_text(
            str(self.source) + "\n" + sysconfig.get_paths()["purelib"] + "\n"
        )
        result = subprocess.run(
            [
                str(self.interpreter),
                "-I",
                "-B",
                "-c",
                "import pathlib,sys,branespace; "
                "assert pathlib.Path(branespace.__file__).resolve().is_relative_to("
                "pathlib.Path(sys.argv[1]).resolve())",
                str(self.source),
            ],
            capture_output=True,
            timeout=10,
        )
        if result.returncode:
            raise RuntimeError("Isolated Python failed to resolve frozen Core.")

    def restart_service(self):
        """Restart only the owned service process without changing durable setup."""
        self.service_process.terminate()
        try:
            self.service_process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.service_process.kill()
            self.service_process.wait(timeout=5)
            raise RuntimeError("Managed service required forced termination.") from None
        self._start_service()

    def _plugins(self):
        from branespace.kernel.domain.models.model_inference import MODEL_INFER_REQUEST_SCHEMA_ID
        from branespace.kernel.domain.models.model_inference_contextual import (
            MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
        )
        from tests.integration.agents.runs.invocation.test_external_conversation_history import (
            _write_capturing_model_provider,
        )

        catalog = self.root / "plugin-catalog"
        catalog.mkdir()
        shutil.copytree(CORE_PLUGIN_SOURCE_ROOT, catalog / "contracts")
        shutil.copytree(
            Path(os.environ["BRANESPACE_TEST_ENGINE_ROOT"]) / "agentic_engine",
            catalog / "providers" / "agentic_engine",
            ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__", "*.pyc"),
        )
        _write_capturing_model_provider(catalog / "providers", call_log=self.root / "model-calls")
        source = catalog / "providers/external_history_model/external_history_model_runtime.py"
        source.write_text(
            source.read_text()
            .replace(
                repr(MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID), repr(MODEL_INFER_REQUEST_SCHEMA_ID)
            )
            .replace("provider_class='cloud_api'", "provider_class='deterministic_test'")
            .replace("data_egress_class='external_provider'", "data_egress_class='none'")
        )
        self.plugin_roots = (catalog / "contracts", catalog / "providers")
        self.engine_plugin, self.model_plugin = ENGINE_PLUGIN, MODEL_PLUGIN
        self.agent_provider, self.model_provider = (
            ENGINE_PLUGIN + ".agent_run",
            MODEL_PLUGIN + ".default",
        )
        self.model_id = MODEL_ID

    def _identity_database(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection

        namespace = "rehearsal_id_" + uuid4().hex
        roles = []

        def cleanup():
            with open_connection(self.operator, namespace_required=False) as connection:
                connection.execute(
                    sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(namespace))
                )
                for role in roles:
                    connection.execute(
                        sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role))
                    )

        self.addCleanup(cleanup)
        files = []
        for label in ("owner", "runtime"):
            role, credential = (
                "rehearsal_id_" + label + "_" + uuid4().hex,
                secrets.token_urlsafe(32),
            )
            with open_connection(self.operator, namespace_required=False) as connection:
                connection.execute(
                    sql.SQL(
                        "CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD {}"
                    ).format(sql.Identifier(role), sql.Literal(credential))
                )
            roles.append(role)
            query = urlencode({"options": f"-c search_path={namespace},pg_catalog,pg_temp"})
            path = self.root / f"id-{label}.url"
            with path.open("x") as output:
                path.chmod(0o600)
                output.write(
                    f"postgresql://{quote(role, safe='')}:{quote(credential, safe='')}"
                    f"@127.0.0.1:{self.operator.port}/{quote(self.operator.database, safe='')}?{query}"
                )
            files.append(str(path))
        with open_connection(self.operator, namespace_required=False) as connection:
            connection.execute(
                sql.SQL("CREATE SCHEMA {} AUTHORIZATION {}").format(
                    sql.Identifier(namespace), sql.Identifier(roles[0])
                )
            )
        return {
            "owner_url_file": files[0],
            "runtime_url_file": files[1],
            "schema": namespace,
            "runtime_role": roles[1],
            "ca_file": self.destination["tls_root_certificate"],
        }

    def _spawn(self, arguments, label, *, cwd=None, env=None):
        path = self.root / (label + "-" + uuid4().hex + ".log")
        log = path.open("xb")
        path.chmod(0o600)
        self.addCleanup(log.close)
        process = subprocess.Popen(arguments, cwd=cwd, env=env, stdout=log, stderr=log)

        def stop():
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)

        self.addCleanup(stop)
        return process

    def _start_identity(self):
        web_root = Path(os.environ["BRANESPACE_ID_SOURCE_ROOT"])
        self.accounts_file = self.root / "identity.private.json"
        identity_input = self.root / "identity-input.json"
        _private_json(
            identity_input,
            {
                "web_root": str(web_root),
                "certificate_file": str(self.certificate),
                "key_file": str(self.key),
                "callbacks": self.callbacks,
                "resource": self.service_origin + "/api",
                "postgres": self._identity_database(),
                "assets_root": str(web_root / "apps/id/dist/assets"),
            },
        )
        process = self._spawn(
            [
                "node",
                "--experimental-strip-types",
                str(Path(__file__).parents[1] / "managed_access/real_identity_fixture.mjs"),
                str(identity_input),
                str(self.accounts_file),
            ],
            "identity",
        )
        self.identity_process = process
        deadline = time.monotonic() + 30
        while (
            not self.accounts_file.exists()
            and process.poll() is None
            and time.monotonic() < deadline
        ):
            time.sleep(0.05)
        if not self.accounts_file.exists():
            raise RuntimeError("ID fixture failed; inspect its private diagnostics.")
        self.identity = json.loads(self.accounts_file.read_text())

    def _configuration(self, port):
        self.service_file = self.root / "service.json"
        self.issuer_policy = {
            "context_id": "selected-three-user-proof",
            "issuer": self.identity["issuer"],
            "discovery_url": self.identity["issuer"] + "/.well-known/openid-configuration",
            "client_id": self.identity["client_id"],
            "redirect_uri": self.callbacks[0],
            "signing_algorithm": "ES256",
            "resource": self.service_origin + "/api",
            "tls_ca_file": str(self.certificate),
        }
        _private_json(
            self.service_file,
            {
                "schema_id": "branespace.managed_service.v1",
                "profile": "managed-core.model-only.v1",
                "public_origin": self.service_origin,
                "bind_host": "127.0.0.1",
                "bind_port": port,
                "certificate_file": str(self.certificate),
                "private_key_file": str(self.key),
                "issuer": self.issuer_policy,
                "execution": {
                    "agent_provider_id": self.agent_provider,
                    "model_provider_id": self.model_provider,
                    "model_id": self.model_id,
                },
            },
        )

    def _arguments(self, arguments):
        command = [
            str(self.interpreter),
            "-B",
            "-m",
            "branespace",
            "managed-service",
            *map(str, arguments),
            "--home",
            str(self.home),
        ]
        if arguments[0] not in {"init", "maintain"}:
            command.extend(("--configuration", str(self.service_file)))
        if arguments[0] in {"plugin", "model-authority", "serve"}:
            for root in self.plugin_roots:
                command.extend(("--plugin-source-root", str(root)))
        return command

    def cli(self, arguments):
        """Run a captain command; return only its public JSON result."""
        result = subprocess.run(
            self._arguments(arguments),
            cwd=self.source,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=45,
        )
        diagnostic = self.root / "last-command.log"
        with diagnostic.open("w") as output:
            diagnostic.chmod(0o600)
            output.write(result.stdout + result.stderr)
        if result.returncode:
            raise RuntimeError(
                f"Captain {arguments[0]} failed; inspect private command diagnostics."
            )
        return json.loads(result.stdout)

    def _start_service(self):
        self.service_process = self._spawn(
            self._arguments(["serve"]), "service", cwd=self.source, env=self.env
        )
        deadline = time.monotonic() + 30
        while self.service_process.poll() is None and time.monotonic() < deadline:
            client = http.client.HTTPSConnection(
                "127.0.0.1",
                int(self.service_origin.rsplit(":", 1)[1]),
                context=self.trust,
                timeout=1,
            )
            try:
                client.request("GET", "/api/managed/v1/deployment")
                response = client.getresponse()
                if response.status == 200:
                    self.deployment = json.loads(response.read())
                    return
            except OSError:
                pass
            finally:
                client.close()
            time.sleep(0.05)
        raise RuntimeError("Managed service failed; inspect its private diagnostics.")

    def _context_files(self):
        from branespace.kernel.domain.governance.managed_identity import ManagedContextConfiguration

        self.context_files = []
        for index, callback in enumerate(self.callbacks):
            configuration = ManagedContextConfiguration(
                service_origin=self.service_origin,
                store_id=self.deployment["store_id"],
                history_id=self.deployment["history_id"],
                context_id=self.issuer_policy["context_id"],
                issuer=self.identity["issuer"],
                discovery_url=self.issuer_policy["discovery_url"],
                client_id=self.identity["client_id"],
                redirect_uri=callback,
                signing_algorithm="ES256",
                resource=self.service_origin + "/api",
                issuer_ca_file=str(self.certificate),
                service_ca_file=str(self.certificate),
            )
            path = self.root / f"context-{index}.json"
            _private_json(path, configuration.payload())
            self.context_files.append(path)
