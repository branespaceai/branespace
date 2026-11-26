"""Policy startup and ordinary use consume explicit persistence interfaces."""

import unittest
from inspect import Parameter, signature
from pathlib import Path

from branespace.app.server.features.governance.computer_delegation_policy import endpoint
from branespace.app.services.governance.computer_delegation_policy import service
from tests.support.architecture.adr_corpus import (
    ADR_DIRECTORY,
    adr_declared_amendment_targets,
    adr_records,
    adr_status,
    markdown_section,
)
from tests.support.architecture.import_references import imported_module_names


class PolicyStorageCompositionTests(unittest.TestCase):
    def test_all_computer_policy_entrypoints_require_selected_storage(self):
        for operation in (
            endpoint.AppComputerDelegationPolicyEndpoint,
            service.initialize_computer_delegation_policy,
            service.inspect_computer_delegation_policy,
            service.replace_computer_delegation_policy,
        ):
            parameters = signature(operation).parameters
            self.assertIs(parameters["storage_provider"].default, Parameter.empty)
            self.assertNotIn("home", parameters)
            self.assertNotIn("app_home", parameters)
            required = {
                name: None
                for name, parameter in parameters.items()
                if parameter.default is Parameter.empty
            }
            with self.assertRaises(TypeError):
                operation(**required)

    def test_policy_owners_cannot_import_or_select_concrete_storage(self):
        for module in (endpoint, service):
            for imported in imported_module_names(Path(module.__file__)):
                self.assertFalse(imported.startswith("branespace.data_layer"), imported)
                self.assertFalse(imported.startswith("branespace.app.runtime.storage"), imported)


class PendingContentStorageCompositionTests(unittest.TestCase):
    def test_application_command_owners_have_no_native_storage_dependency(self):
        from branespace.app.services.agents.sessions.inputs import managed, service

        for module in (managed, service):
            for imported in imported_module_names(Path(module.__file__)):
                self.assertFalse(imported.startswith("branespace.data_layer"), imported)

    def test_every_native_command_adapter_implements_the_same_port_calls(self):
        from importlib import import_module

        from branespace.kernel.ports.agents.pending_inputs import (
            ManagedInputContentStore,
            PendingInputStore,
        )
        from branespace.kernel.ports.agents.personal_pending_inputs import (
            BoundPersonalPendingInputs,
        )

        for engine, prefix in (
            ("sqlite", "SQLite"),
            ("postgresql", "PostgreSQL"),
            ("oracle", "Oracle"),
            ("mysql", "MySQL"),
            ("sqlserver", "SQLServer"),
        ):
            root = f"branespace.data_layer.{engine}.agents."
            root += "pending_inputs" if engine == "sqlite" else "inputs"
            managed = prefix + (
                "ManagedPendingInputStore" if engine == "sqlite" else "PendingInputStore"
            )
            for module, implementation, port, operation, arguments in (
                (
                    "managed",
                    managed,
                    PendingInputStore,
                    "inspect",
                    {"session_id": None, "input_id": None, "scope": None},
                ),
                (
                    "managed",
                    managed,
                    PendingInputStore,
                    "list_active_inspections",
                    {"session_id": None, "scope": None},
                ),
                (
                    "managed",
                    managed,
                    PendingInputStore,
                    "create",
                    {"record": None, "capture": None, "command": None, "scope": None},
                ),
                (
                    "content",
                    prefix + "ManagedInputContentStore",
                    ManagedInputContentStore,
                    "publish",
                    {"brane_id": None, "command": None, "scope": None},
                ),
                (
                    "content",
                    prefix + "ManagedInputContentStore",
                    ManagedInputContentStore,
                    "read",
                    {"brane_id": None, "object_id": None},
                ),
                (
                    "personal",
                    prefix + "PersonalPendingInputStore",
                    BoundPersonalPendingInputs,
                    "put",
                    {"record": None, "previous": None, "content": None},
                ),
                (
                    "personal",
                    prefix + "PersonalPendingInputStore",
                    BoundPersonalPendingInputs,
                    "advance",
                    {"record": None, "content": None, "position": 2},
                ),
                (
                    "personal",
                    prefix + "PersonalPendingInputStore",
                    BoundPersonalPendingInputs,
                    "steering_command",
                    {"record": None},
                ),
            ):
                with self.subTest(engine=engine, operation=operation, port=port.__name__):
                    adapter = getattr(import_module(root + "." + module), implementation)
                    signature(getattr(port, operation)).bind(None, **arguments)
                    signature(getattr(adapter, operation)).bind(None, **arguments)


class MessageVectorStorageCompositionTests(unittest.TestCase):
    def test_native_vector_adapters_implement_the_same_engine_neutral_port(self):
        from importlib import import_module

        from branespace.kernel.ports.relevance.message_vectors import MessageVectorStore

        facet_parameters = (
            ("self", Parameter.POSITIONAL_OR_KEYWORD, Parameter.empty),
            ("job_id", Parameter.KEYWORD_ONLY, Parameter.empty),
            ("after", Parameter.KEYWORD_ONLY, None),
            ("limit", Parameter.KEYWORD_ONLY, 32),
        )
        calls = {
            "publish": {"job_id": None, "vector_space": None, "vectors": (), "scope": None},
            "read_page": {"job_id": None, "after_message_id": None, "limit": 32},
            "native_index_capabilities": {},
            "search_native": {"request": None},
            "count": {"job_id": None},
            "read_candidates": {"job_id": None, "vector_space": None, "candidates": ()},
            "read_lexical_page": {"job_id": None, "after_message_id": None, "limit": 32},
            "read_facet_page": {"job_id": None, "after": ("message-id", "facet-id"), "limit": 32},
        }
        self.assertEqual(
            {name for name in MessageVectorStore.__dict__ if not name.startswith("_")},
            set(calls),
        )
        for engine, prefix in (
            ("sqlite", "SQLite"),
            ("postgresql", "PostgreSQL"),
            ("oracle", "Oracle"),
            ("mysql", "MySQL"),
            ("sqlserver", "SQLServer"),
        ):
            module = "relevance.vectors.store" if engine == "sqlite" else "models.message_vectors"
            implementation = getattr(
                import_module(f"branespace.data_layer.{engine}.{module}"),
                prefix + "MessageVectorStore",
            )
            for operation, arguments in calls.items():
                with self.subTest(engine=engine, operation=operation):
                    for owner in (MessageVectorStore, implementation):
                        parameters = signature(getattr(owner, operation))
                        parameters.bind(None, **arguments)
                        if operation == "read_facet_page":
                            self.assertEqual(
                                tuple(
                                    (item.name, item.kind, item.default)
                                    for item in parameters.parameters.values()
                                ),
                                facet_parameters,
                            )


class ProjectionJournalStorageCompositionTests(unittest.TestCase):
    def test_native_journals_implement_only_the_engine_neutral_port_calls(self):
        from importlib import import_module

        from branespace.kernel.ports.relevance.projection_journal import (
            RelevanceProjectionJournalStore,
        )

        calls = {
            "save": {"record": None, "previous": None, "scope": None},
            "get": {"job_id": None, "operation_id": None},
            "list_page": {"job_id": None, "after_operation_id": None, "limit": 64},
        }
        self.assertEqual(
            {name for name in RelevanceProjectionJournalStore.__dict__ if not name.startswith("_")},
            set(calls),
        )
        for engine, prefix in (
            ("sqlite", "SQLite"),
            ("postgresql", "PostgreSQL"),
            ("oracle", "Oracle"),
            ("mysql", "MySQL"),
            ("sqlserver", "SQLServer"),
        ):
            module = (
                "relevance.vectors.journal" if engine == "sqlite" else "models.projection_journal"
            )
            implementation = getattr(
                import_module(f"branespace.data_layer.{engine}.{module}"),
                prefix + "RelevanceProjectionJournalStore",
            )
            self.assertEqual(
                {name for name in implementation.__dict__ if not name.startswith("_")},
                set(calls),
            )
            for operation, arguments in calls.items():
                with self.subTest(engine=engine, operation=operation):
                    signature(getattr(RelevanceProjectionJournalStore, operation)).bind(
                        None, **arguments
                    )
                    signature(getattr(implementation, operation)).bind(None, **arguments)


class ProjectionGenerationStorageCompositionTests(unittest.TestCase):
    def test_native_publication_adapters_share_a_finite_port(self):
        from annotationlib import Format
        from importlib import import_module

        from branespace.kernel.ports.relevance.projection_generations import (
            RelevanceProjectionGenerationStore,
        )

        calls = {
            "complete_batch": {
                "job_id": None,
                "operation": None,
                "message_sources": (),
                "record_sources": (),
                "tombstones": (),
                "scope": None,
            },
            "inherit_base": {
                "job_id": None,
                "base": None,
                "operation": None,
                "vector_space": None,
                "scope": None,
            },
            "save": {"record": None, "previous": None, "scope": None},
            "get": {"job_id": None},
            "retire": {"record": None, "scope": None},
            "get_retirement": {"job_id": None},
        }
        self.assertEqual(
            {
                name
                for name in RelevanceProjectionGenerationStore.__dict__
                if not name.startswith("_")
            },
            set(calls),
        )
        for engine, prefix in (
            ("sqlite", "SQLite"),
            ("postgresql", "PostgreSQL"),
            ("oracle", "Oracle"),
            ("mysql", "MySQL"),
            ("sqlserver", "SQLServer"),
        ):
            module = (
                "relevance.vectors.generations"
                if engine == "sqlite"
                else "models.projection_generations"
            )
            implementation = getattr(
                import_module(f"branespace.data_layer.{engine}.{module}"),
                prefix + "RelevanceProjectionGenerationStore",
            )
            self.assertEqual(
                {name for name in implementation.__dict__ if not name.startswith("_")},
                set(calls),
            )
            for operation, arguments in calls.items():
                with self.subTest(engine=engine, operation=operation):
                    signature(
                        getattr(RelevanceProjectionGenerationStore, operation),
                        annotation_format=Format.STRING,
                    ).bind(None, **arguments)
                    signature(
                        getattr(implementation, operation), annotation_format=Format.STRING
                    ).bind(None, **arguments)


class StartupStorageFactoryTests(unittest.TestCase):
    def test_factory_contract_and_implementations_exclude_private_host_dependencies(self):
        from importlib import import_module

        for name in (
            "branespace.plugin_api.infrastructure.core_storage_v1",
            "branespace.plugin_api.infrastructure.managed_storage_v1",
            "branespace.plugin_api.infrastructure.setup_fields_v1",
            "branespace.data_layer.sqlite.runtime.provider",
            "branespace.data_layer.postgresql.runtime.provider",
            "branespace.data_layer.postgresql.runtime.maintenance",
            "branespace.data_layer.postgresql.runtime.restoration",
            "branespace.data_layer.postgresql.runtime.setup",
            "branespace.data_layer.postgresql.database.destination",
        ):
            module = import_module(name)
            for imported in imported_module_names(Path(module.__file__)):
                self.assertFalse(
                    imported.startswith(
                        ("branespace.app", "branespace.bootstrap", "branespace.surfaces")
                    ),
                    (name, imported),
                )
                if name.startswith("branespace.plugin_api"):
                    self.assertFalse(imported.startswith("branespace.data_layer"), imported)

    def test_managed_maintenance_consumes_a_captured_port_without_native_mechanics(self):
        from branespace.app.runtime.storage import managed_maintenance
        from branespace.app.runtime.storage.managed import SelectedManagedCoreStorage
        from branespace.kernel.ports.substrate.namespace import ManagedStorageMaintenance

        for imported in imported_module_names(Path(managed_maintenance.__file__)):
            self.assertFalse(imported.startswith("branespace.data_layer"), imported)
        self.assertIs(
            signature(SelectedManagedCoreStorage.maintenance_storage).return_annotation,
            ManagedStorageMaintenance,
        )
        for name in ("require_recorded_revision", "migration_digest", "maintain"):
            self.assertTrue(callable(getattr(ManagedStorageMaintenance, name)))
        parameters = signature(ManagedStorageMaintenance.maintain).parameters
        self.assertNotIn("session", parameters)
        self.assertNotIn("after", parameters)

    def test_managed_restoration_consumes_ports_without_native_storage_or_utility_imports(self):
        from branespace.app.cli.commands.managed_service import restore
        from branespace.app.runtime.storage import backup_archive, managed_restore
        from branespace.app.runtime.storage.managed import SelectedManagedCoreStorage
        from branespace.kernel.ports.substrate.namespace import ManagedStorageRestoration
        from branespace.plugin_api.infrastructure.managed_storage_v1 import (
            ManagedCoreStorageServices,
        )

        for module in (restore, backup_archive, managed_restore):
            for imported in imported_module_names(Path(module.__file__)):
                self.assertFalse(imported.startswith("branespace.data_layer"), imported)
        self.assertIs(
            signature(SelectedManagedCoreStorage.restoration_storage).return_annotation,
            ManagedStorageRestoration,
        )
        self.assertIs(
            signature(ManagedCoreStorageServices).parameters["restoration"].default,
            Parameter.empty,
        )
        for name in ("capture", "restoration", "verify_publication", "finish_restoration"):
            self.assertTrue(callable(getattr(ManagedStorageRestoration, name)))

    def test_managed_factory_is_inert_and_rejects_cross_deployment_history(self):
        import json
        from dataclasses import replace
        from unittest.mock import patch
        from uuid import uuid4

        from branespace.app.runtime.storage.managed import SelectedManagedCoreStorage
        from branespace.data_layer.postgresql.runtime.provider import compose_managed_core_storage
        from branespace.kernel.domain.substrate.storage import (
            CoreHistoryAdmission,
            CoreStorageRevision,
            CoreStorageUnavailable,
            CoreStoreIdentity,
        )
        from branespace.plugin_api.infrastructure.managed_storage_v1 import (
            ManagedCoreStorageContext,
            ManagedCoreStorageServices,
        )

        self.assertIs(
            signature(SelectedManagedCoreStorage).parameters["_factory"].default, Parameter.empty
        )
        identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        revision = CoreStorageRevision(identity, 1, "b" * 64, identity.bootstrap_digest)
        history = CoreHistoryAdmission(identity, identity.history_id)
        destination = (
            json.dumps(
                {
                    "host": "unopened.invalid",
                    "port": 5432,
                    "database": "unopened",
                    "namespace": "unopened",
                    "runtime_user": "runtime",
                    "operator_user": "operator",
                    "runtime_secret_ref": "os:unopened.runtime",
                    "operator_secret_ref": "os:unopened.operator",
                    "tls_root_certificate": "/unopened/ca.pem",
                    "tls_root_sha256": "d" * 64,
                },
                sort_keys=True,
                separators=(",", ":"),
            )
            + "\n"
        ).encode()

        class Credentials:
            def read_secret(self, reference):
                raise AssertionError("Factory construction read a credential.")

        context = ManagedCoreStorageContext(revision, destination, Credentials(), history)
        with patch(
            "psycopg.connect", side_effect=AssertionError("Factory construction opened storage.")
        ):
            services = compose_managed_core_storage(context)
        self.assertIs(type(services), ManagedCoreStorageServices)
        self.assertIs(context.destination, destination)
        with self.assertRaises(CoreStorageUnavailable):
            replace(
                context, history=replace(history, identity=replace(identity, store_id=str(uuid4())))
            )

    def test_factory_clarification_keeps_host_custody_and_package_admission_distinct(self):
        from tests.support.architecture.adr_corpus import ADR_DIRECTORY, adr_records

        storage = next(text for number, _, text in adr_records() if number == "175")
        self.assertIn("Status\n\nAccepted", storage)
        storage = " ".join(storage.split())
        self.assertIn(
            "Factories receive verified revision, destination and read-only credential resolution",
            storage,
        )
        self.assertIn("not private bootstrap types or discovery powers", storage)
        self.assertIn("exposing types grants none of those authorities", storage)
        self.assertIn(
            "Setup selects exact artifacts through bounded inert non-secret fields", storage
        )
        self.assertIn(
            "Host-owned bootstrap custody retains provider/contract, destination, credential references",
            storage,
        )
        register = " ".join((ADR_DIRECTORY / "README.md").read_text().split())
        self.assertIn("2026-10-10 factory clarification", register)
        self.assertIn("does not itself admit an external package", register)

    def test_setup_uses_public_inert_fields_and_requires_the_adapter_credential_probe(self):
        from branespace.plugin_api.infrastructure.core_storage_v1 import CoreStorageServices
        from branespace.plugin_api.infrastructure.setup_fields_v1 import StorageSetupField
        from branespace.surfaces.http.features.governance.storage_setup import schemas

        storage = Path(
            "docs/adr/decisions/substrate/ADR-175-startup-selected-core-storage-adapters.md"
        ).read_text()
        storage = " ".join(storage.split())
        self.assertIn("transient exact-reference credentials", storage)
        self.assertIn("a pass cannot authorize creation", storage)

        self.assertIs(
            signature(CoreStorageServices).parameters["probe_initialization"].default,
            Parameter.empty,
        )
        for imported in imported_module_names(Path(schemas.__file__)):
            self.assertFalse(
                imported.startswith(
                    ("branespace.app", "branespace.bootstrap", "branespace.data_layer")
                ),
                imported,
            )
        for field in (
            StorageSetupField("server", "Server", "text", "", limit=100),
            StorageSetupField("partition", "Partition", "integer", 0, minimum=0, maximum=9),
        ):
            dto = schemas.TextSetupField if field.kind == "text" else schemas.IntegerSetupField
            self.assertEqual(
                dto.model_validate(field.to_payload()).model_dump(exclude_unset=True),
                field.to_payload(),
            )


class NativeToolCheckStorageCompositionTests(unittest.TestCase):
    def test_native_check_consumers_cannot_import_or_select_concrete_storage(self):
        from branespace.app.services.agents.tools.native import (
            compatibility_checks,
            discovery,
            provider_options,
        )

        for module in (compatibility_checks, discovery, provider_options):
            for imported in imported_module_names(Path(module.__file__)):
                self.assertFalse(imported.startswith("branespace.data_layer"), imported)
                self.assertFalse(imported.startswith("branespace.app.runtime.storage"), imported)
        for operation in (
            compatibility_checks.check_native_tool_compatibility,
            discovery.discover_native_tool_options,
        ):
            self.assertIs(
                signature(operation).parameters["storage_provider"].default, Parameter.empty
            )


class ClientSetupStorageCompositionTests(unittest.TestCase):
    def test_client_setup_uses_only_supplied_storage_contracts(self):
        from branespace.app.services.governance.authorizations.registration import setup

        for imported in imported_module_names(Path(setup.__file__)):
            self.assertFalse(imported.startswith("branespace.data_layer"), imported)
            self.assertFalse(imported.startswith("branespace.app.runtime.storage"), imported)
        parameters = signature(setup.OAuthClientSetupCommands).parameters
        self.assertIs(parameters["storage_provider"].default, Parameter.empty)
        with self.assertRaises(TypeError):
            setup.OAuthClientSetupCommands(**dict.fromkeys(parameters))


class ProviderFailureStorageCompositionTests(unittest.TestCase):
    def test_diagnostics_require_supplied_storage_without_native_imports(self):
        from branespace.app.services.agents.sessions.projections import provider_failures

        for imported in imported_module_names(Path(provider_failures.__file__)):
            self.assertFalse(imported.startswith("branespace.data_layer"), imported)
            self.assertFalse(imported.startswith("branespace.app.runtime.storage"), imported)
        reader = provider_failures.AgentSessionProviderFailureCodeReader
        self.assertIs(signature(reader).parameters["storage_provider"].default, Parameter.empty)
        with self.assertRaises(TypeError):
            reader(storage_provider=None)


class AcceptedStorageOwnershipAdrTests(unittest.TestCase):
    def test_logical_vector_inheritance_amendment_keeps_scope_custody_and_direct_v1(self):
        relevance = " ".join(self.records["161"].split())
        register = " ".join((ADR_DIRECTORY / "README.md").read_text().split())
        for number, reciprocal in (("161", "175"), ("175", "161")):
            self.assertEqual(adr_status(self.records[number]), "Accepted")
            status = " ".join(markdown_section(self.records[number], "Status").split())
            self.assertIn("Owner-approved 2026-10-31", status)
            self.assertIn("Owner-approved 2026-11-25 with ADR-" + reciprocal, status)
            self.assertIn(
                "coordinated with ADR-" + reciprocal
                if number == "161"
                else "Owner-approved 2026-10-31 with ADR-161",
                status,
            )
            self.assertNotIn("Normative companion:", status)
        for clause in (
            "inherits exact immutable logical membership",
            "does not require reading or copying the base payload corpus",
            "unreleased v1 `inherit_base` operation replaces the physical-copy seed contract directly",
            "no v2 protocol negotiation or legacy compatibility layer",
            "Adapters using physical serving slots may retain at most two",
            "Oracle conversation search shares one native table and index per configured semantic space",
            "custody before its coherent snapshot",
            "retains custody through native cleanup",
            "A timeout is not proof that native work stopped",
            "without blocking canonical source mutation",
            "does not restrict their historical-query features",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, relevance)
        for clause in (
            "all adapters implement the same logical contract",
            "Chat, projection catch-up, publication and search use DML and reads",
            "An upgrade verifies retained vectors before retiring the old physical layouts",
            "Publication uses bounded DML on private successors",
            "DDL, initial construction, reorganization and retirement retain operator authority",
            "Native VECTOR/ANN engines own internal algorithms",
            "optional internal diagnostics are not an application-admission prerequisite",
            "admits no native recipe, resource envelope, extension, preview, engine profile or release",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, self.storage)
        self.assertIn("2026-10-31 vector-reuse amendment", register)
        self.assertIn("no new ADR number, retired identity or normative companion", register)

    def test_nonready_record_preparation_reads_are_maintenance_only(self):
        for clause in (
            "Under explicit maintenance custody, full canonical operator admission",
            "typed record-preparation input facts while the ordinary profile is nonready",
            "One coherent snapshot binds exact selected revision/history",
            "one plugin's lifecycle and pending activity",
            "No ordinary fallback, effects or generic callbacks are admitted",
            "the result is not DDL authority",
            "preparation rechecks its exact inputs under maintenance custody",
        ):
            self.assertIn(clause, self.storage)

    def test_selected_runtime_lifecycle_uses_explicit_exact_api_admission(self):
        from branespace.plugin_api.infrastructure.core_storage_v1 import (
            CORE_STORAGE_CONTRACT,
            CoreStorageServices,
        )
        from branespace.plugin_api.infrastructure.managed_storage_v1 import (
            ManagedCoreStorageServices,
        )

        storage = self.storage
        register = " ".join((ADR_DIRECTORY / "README.md").read_text().split())
        self.assertIn("Owner-approved 2026-10-30", storage)
        self.assertIn("Host-owned closure fences new work/leases", storage)
        self.assertIn("No no-op closure", storage)
        self.assertIn("stale packaged adapters fail before import", storage)
        self.assertIn("Contract IDs participate in immutable initial-binding identity", storage)
        self.assertIn("2026-10-30 lifecycle amendment", register)
        self.assertEqual(CORE_STORAGE_CONTRACT, "branespace.core-storage.v1")
        for contract in (CoreStorageServices, ManagedCoreStorageServices):
            self.assertIs(signature(contract).parameters["close"].default, Parameter.empty)

    def setUp(self):
        self.records = {number: text for number, _, text in adr_records()}
        self.storage = " ".join(self.records["175"].split())

    def test_online_vector_amendment_is_bounded_and_reciprocal(self):
        self.assertEqual(adr_status(self.records["161"]), "Accepted")
        self.assertIn("161", adr_declared_amendment_targets(self.records["175"]))
        self.assertIn(
            "Amended by ADR-175 on 2026-10-17",
            markdown_section(self.records["161"], "Status"),
        )
        for clause in (
            "Runtime has no DDL authority",
            "Queries/discovery/activation cannot provision",
            "canonical application tables cannot be altered",
            "one maintenance owner per object set, separate from content publication",
            "Uncertainty reconciles retained intent with exact catalogs",
            "recovery includes dynamic objects and unresolved intent",
            "Preparation preserves promoted availability",
            "incompatible selection cannot authorize re-embedding old data",
            "pure planner seals bounded host-validated index semantics without DB or maintenance authority",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, self.storage)
        relevance = " ".join(self.records["161"].split())
        self.assertIn("no database handle, DDL callback or credential", relevance)
        self.assertIn("Query validation stays read-only", relevance)
        register = " ".join((ADR_DIRECTORY / "README.md").read_text().split())
        self.assertIn("owner-approved 2026-10-17 amendment to ADR-175", register)
        for number in ("161", "175"):
            self.assertNotIn(
                "Normative companion:", markdown_section(self.records[number], "Status")
            )

    def test_single_database_policy_is_accepted_and_reciprocal(self):
        self.assertEqual(adr_status(self.records["175"]), "Accepted")
        targets = adr_declared_amendment_targets(self.records["175"])
        for number in ("013", "121", "150", "156", "158", "161"):
            with self.subTest(adr=number):
                self.assertIn(number, targets)
                status = markdown_section(self.records[number], "Status")
                self.assertIn("Amended by ADR-175 on 2026-10-16", status)
                self.assertEqual(adr_status(self.records[number]), "Accepted")

    def test_relational_placement_is_not_a_file_blob_or_shared_sql_requirement(self):
        for clause in (
            "One selected database, including SQLite, holds all instance-owned relational data",
            "Plugin-private means logical ownership and scoped access, not another DB",
            "message bodies, business documents",
            "Memory revisions, vectors, index generations, tombstones, receipts",
            "PDFs, images, videos, uploads and generated bytes stay in a dedicated file store",
            "Co-location grants no raw Core SQL, cross-plugin read or shared writer",
            "authorization, deletion and projection freshness remain mandatory",
            "tombstones and uncertainty without replay/re-embedding",
            "Unavailable storage/vector support permits no SQLite fallback",
            "Relational models use at least third normal form (3NF)",
            "candidate keys, typed relationships, FKs, uniqueness and domain constraints",
            "Serialized documents or key/value substitutes cannot hide entities",
            "Immutable event envelopes, exact encodings and opaque values retain their contracts, "
            "not replace relational integrity",
            "Events remain canonical; normalized projections remain rebuildable",
            "without legacy import, shims or development-data preservation",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, self.storage)

    def test_register_does_not_claim_existing_installations_conform(self):
        register = (ADR_DIRECTORY / "README.md").read_text()
        spine = " ".join(markdown_section(register, "Current Decision Spine").split())
        self.assertIn("owner-directed 2026-10-16 amendment", spine)
        self.assertIn("Existing implementations require explicit correction", spine)
        self.assertIn("no new number or normative companion is introduced", spine)
        self.assertNotIn("Normative companion:", markdown_section(self.records["175"], "Status"))


class RecordVectorStorageCompositionTests(unittest.TestCase):
    def test_selected_adapters_implement_the_bounded_record_vector_port(self):
        from importlib import import_module

        from branespace.kernel.ports.relevance.record_vectors import RecordVectorStore

        calls = {
            "publish": {"job_id": None, "vector_space": None, "vectors": (), "scope": None},
            "count": {"job_id": None},
            "read_page": {"job_id": None, "after": None, "limit": 32},
        }
        self.assertEqual(
            {name for name in RecordVectorStore.__dict__ if not name.startswith("_")}, set(calls)
        )
        for engine, prefix in (
            ("sqlite", "SQLite"),
            ("postgresql", "PostgreSQL"),
            ("oracle", "Oracle"),
            ("mysql", "MySQL"),
            ("sqlserver", "SQLServer"),
        ):
            module = "relevance.vectors.records" if engine == "sqlite" else "models.record_vectors"
            adapter = getattr(
                import_module(f"branespace.data_layer.{engine}.{module}"),
                prefix + "RecordVectorStore",
            )
            for operation, arguments in calls.items():
                with self.subTest(engine=engine, operation=operation):
                    signature(getattr(RecordVectorStore, operation)).bind(None, **arguments)
                    signature(getattr(adapter, operation)).bind(None, **arguments)
