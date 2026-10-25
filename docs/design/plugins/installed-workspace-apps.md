# Installed workspace apps: physical files and workers

Date: 2026-10-25. Mode: R&D. This is implementation evidence, not architecture
authority or release qualification. The governing owner-approved amendment is
[ADR-153](../../adr/decisions/surfaces/ADR-153-installed-plugin-sandboxed-view-application-boundary.md),
with unchanged [ADR-118](../../adr/decisions/extensions/ADR-118-activated-runtime-artifact-revision-and-provider-contract-sidecar-boundary.md)
runtime-artifact custody.

## Implemented scope

- Opt-in v5 workspace views with human-directed Open, Save, Save As and Export.
  File bytes stay between the browser and the selected physical filesystem.
  No artifact/project store, backend file route or database migration is needed.
- Browser-held destination tokens, explicit release, fresh currentness checks
  on trusted confirmation, cancellation and uncertain-write handling.
- Verified worker/binary package resources and a host-provided `window.braneView`
  author API, with [TypeScript declarations](../../../shell/web/public/plugin-app-api.d.ts).
- Separate opaque worker/non-worker hosts. The shared bootstrap retires its
  initial external-hash script allowance before running plugin bytes.
- Ordered v5 request identities with constant lifetime replay state. Existing
  v1-v4 contracts remain unchanged; adopting v5 is explicit.

Artifact-backed projects, autonomous saves, directory/path access, detached
background work and cross-origin-isolated shared-memory execution are deferred.
The author workflow is documented in the
[development guide](../../development/plugin-workspace-and-local-registry.md#developing-workspace-apps-with-physical-files).

## Observable browser rehearsal

A disposable Chrome 155 run imported the actual SandboxedPluginViewController
and PluginFileHost through Vite, with deterministic catalog/asset fixtures and
the real fixed v5 host/SDK. A trusted host file-input selection opened a
2,259,000-byte temporary file. Save and Export downloaded physical copies into
the disposable download directory; their bytes and SHA-256 matched the input.
The API correctly returned `download_started`, never claimed native save
completion. No file-content Core endpoint or internal artifact store was used.

The same run loaded a verified worker and a 102,400-byte data resource, observed
opaque worker origin, transferred an ArrayBuffer, used OffscreenCanvas, and
blocked worker network fetch. Closing the app removed its frame. Separate
probes confirmed SharedWorker and service-worker access denied in the opaque
Chrome frame. Removing CSP meta elements and attempting an external script
with the bootstrap's known integrity value produced zero network requests.

Native OS picker/overwrite UI was not exercised in this browser rehearsal;
native save lifecycle is covered by focused fault tests. Safari/WebKit and
Firefox live integration remain unverified. The disposable browser and files
were cleaned up; no existing user session was restarted.

## Focused verification

Commands ran from the Core repository root, using Node 24.16.0 and Python 3.14.

```sh
.venv/bin/python -B -m unittest \
  tests.unit.extensions.test_plugin_views \
  tests.unit.extensions.test_plugin_view_resources \
  tests.contract.extensions.catalogs.manifests.test_plugin_view_types_manifest \
  tests.integration.extensions.plugin_views.test_plugin_view_catalog \
  tests.integration.extensions.plugin_views.test_http_plugin_views \
  tests.integration.extensions.plugin_views.test_plugin_view_operations
```

53 backend tests passed, including real activation/catalog reads and unchanged
policy-mediated operation dispatch.

```sh
npm --prefix shell/web run test:interaction -- \
  src/bridge/plugins/pluginViewClient.test.ts \
  src/host/pluginViews/PluginWorkspaceView.interaction.test.tsx \
  src/host/pluginViews/pluginOperationHost.test.ts \
  src/host/pluginViews/pluginFileHost.test.tsx \
  src/host/pluginViews/sandboxedPluginView.test.ts \
  src/host/pluginViews/sandboxViewProtocol.test.ts \
  serving/pluginAppBootstrap.test.ts \
  serving/fixedPluginHosts.test.ts \
  serving/productionProxy.test.ts
```

The non-listener tests passed. The two serving tests initially failed because
the execution sandbox refused localhost listeners; rerunning the three
`serving/` files with listener permission passed all 18 tests. File fault tests
cover stale confirmations, activation loss, interrupted/failed writes and
handle release. The actual controller completed 1,100 requests without teardown
and rejected duplicate/in-flight replay without settling the original twice.

Python fixed-host tests and all 12 Shell control-boundary tests passed. ADR-153
and runtime-contract checks passed; 42 metadata/runtime-contract checks passed
after reconciling three stale compaction/setup-renewal assertions. These were
test-only corrections, with no new compaction or setup behavior.

```sh
npm --prefix shell/web run typecheck
.venv/bin/python -B tools/repository/architecture_guard.py --check
.venv/bin/python -B tools/repository/test_tiers.py validate
.venv/bin/ruff check .
.venv/bin/ruff format --check .
git diff --check
```

All passed. The architecture guard reported 492 warning-level source findings
and no errors. The inventory collected 22,840 tests across 1,854 modules without
executing an exhaustive suite. No release artifacts, dependency pins or
canonical qualification evidence were produced.

## Final adversarial pass before push

The additional review traced stale authority through file confirmation, picker
selection and stream close; cancellation and replay settlement; worker host
policy and bootstrap loading; exact resource custody; and v1-v4 compatibility.
It found one file interoperability defect: the SDK forwards a Blob's MIME type,
but the bridge rejected ordinary parameters such as `charset=utf-8`. A failing
test reproduced `invalid_request` through the actual mounted controller for a
`text/plain;charset=utf-8` snapshot. The corrected bounded validation accepts
token and quoted MIME parameters, retains control-character rejection, and
allows both Save and Export to reach the existing trusted file gateway. No
additional authority or backend file access was introduced.

The nine frontend files listed above were rerun together with localhost listener
permission: **134 tests passed**. The six backend modules above plus
`tests.architecture.repository.test_project_metadata`,
`tests.architecture.repository.test_accepted_runtime_contract_adrs` and
`tests.architecture.shell.test_control_boundaries` passed together: **107 tests**.
Type checking, the standalone public API declaration check, Ruff, diff checking,
the architecture guard and test inventory validation were rerun successfully.
No further blocking defect was found in this pass. The native-picker and
cross-browser verification limits above still apply.
