from __future__ import annotations

import re
import unittest
from inspect import Parameter, signature
from pathlib import Path

from branespace.app.services.agents.tools.preparation import services as tool_services
from branespace.app.services.extensions.domain_records import tool_service
from tests.support.architecture.import_references import imported_module_names
from tools.repository.repository_paths import REPOSITORY_ROOT


class AcceptedPluginDomainRecordAdrTests(unittest.TestCase):
    def test_tool_host_services_require_composed_storage_without_adapter_imports(self) -> None:
        for operation in (
            tool_services.prepare_tool_services,
            tool_service.prepare_domain_record_service,
        ):
            self.assertIs(
                signature(operation).parameters["storage_provider"].default, Parameter.empty
            )
        for module in (tool_services, tool_service):
            for imported in imported_module_names(Path(module.__file__)):
                self.assertFalse(imported.startswith("branespace.data_layer"), imported)
                self.assertFalse(imported.startswith("branespace.app.runtime.storage"), imported)

    def test_generic_core_and_shell_implementation_has_no_domain_vocabulary(self) -> None:
        roots = (
            REPOSITORY_ROOT / "branespace/kernel",
            REPOSITORY_ROOT
            / "branespace/plugin_api/contracts/spatial/semantic_record_neighborhood_rank_v1.py",
            REPOSITORY_ROOT / "branespace/app/services/extensions/domain_records",
            REPOSITORY_ROOT / "branespace/app/server/features/extensions/domain_records",
            REPOSITORY_ROOT / "branespace/data_layer/sqlite/extensions/domain_records",
            REPOSITORY_ROOT / "branespace/surfaces/http/features/extensions/domain_records",
            REPOSITORY_ROOT / "branespace/app/services/relevance/record_neighborhoods",
            REPOSITORY_ROOT
            / "branespace/app/server/features/spatial_semantic_record_neighborhoods",
            REPOSITORY_ROOT
            / "branespace/surfaces/http/features/relevance/spatial_semantic_record_neighborhoods",
            REPOSITORY_ROOT / "branespace/kernel/domain/extensions/plugin_views.py",
            REPOSITORY_ROOT / "branespace/app/services/extensions/views",
            REPOSITORY_ROOT / "branespace/app/server/features/extensions/plugin_views",
            REPOSITORY_ROOT / "branespace/surfaces/http/features/extensions/plugin_views",
            REPOSITORY_ROOT / "shell/web/src/bridge/records/domainRecordClient.ts",
            REPOSITORY_ROOT / "shell/web/src/bridge/records/domainRecordContractValidation.ts",
            REPOSITORY_ROOT / "shell/web/src/bridge/relevance/spatialSemanticRecordClient.ts",
            REPOSITORY_ROOT / "shell/web/src/bridge/plugins/pluginViewClient.ts",
            REPOSITORY_ROOT / "shell/web/src/contracts/records/domainRecords.ts",
            REPOSITORY_ROOT / "shell/web/src/contracts/plugins/pluginViews.ts",
            REPOSITORY_ROOT / "shell/web/src/host/pluginViews",
            REPOSITORY_ROOT / "shell/web/src/modules/spatial/records",
            REPOSITORY_ROOT / "shell/web/src/modules/spatial/presentation",
            REPOSITORY_ROOT / "shell/web/src/modules/spatial/workspace",
            REPOSITORY_ROOT / "shell/web/src/modules/spatial/scene/semantics",
            REPOSITORY_ROOT / "shell/web/src/modules/spatial/scene/conversation",
        )
        for root in roots:
            self.assertTrue(root.exists(), f"Missing guarded implementation path: {root}")
        implementation_files = tuple(
            sorted(
                path
                for root in roots
                for path in (root.rglob("*") if root.is_dir() else (root,))
                if path.is_file()
                and path.suffix in {".py", ".ts", ".tsx"}
                and ".test." not in path.name
            )
        )
        self.assertTrue(implementation_files)
        domain_vocabulary = re.compile(
            r"\b(?:crm|contacts?|supabase|postgrest|salesforce|hubspot)\b"
            r"|service[_ -]?role|primary_account_id|primary_contact_id"
            r"|amount_cents|probability_percent",
            re.IGNORECASE,
        )
        for path in implementation_files:
            with self.subTest(path=path.relative_to(REPOSITORY_ROOT)):
                self.assertIsNone(domain_vocabulary.search(path.read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
