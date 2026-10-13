# Registry publication and installation: staging R&D results

Date: 2026-10-13

This is a supporting implementation record, not architecture authority, a
compatibility lock, or release-qualification evidence. Accepted ADR-176 and its
exact companion govern the implemented boundary.

## Observable result

The [staging Registry](https://branespace-registry-staging.ivansivak.workers.dev)
publishes 48 distinct first-party plugin releases. Each catalog entry has an
immutable, anonymously downloadable source package, manifest, file inventory,
source commit and signed TUF release metadata. Publication verifies stored
objects before the catalog transaction commits. A listing alone cannot make an
unavailable package public.

The 61 local discoveries comprise 48 plugin implementations and 13 Core
contract/source declarations. The latter are not additional downloadable feature
releases. The earlier design investigation prepared 50 local archives because
two Core declarations passed that older preparer; the official publication
scope is the 48 implementations in the plugin monorepo.

A fresh disposable Core home installed all 47 macOS-compatible releases through
the actual CLI over staging HTTPS, then reopened and reconciled all 47 installed
records. Fresh server composition recovered their source roots. Nothing was
enabled or activated and no plugin runtime or third-party integration was
invoked. The Linux computer provider is globally listed with its Linux profile;
a focused regression verifies its rejection on macOS before materialization.

Reacquiring OpenAI and Ollama after targets metadata advanced from version 2 to
3 retained the exact package bytes and installed state. A maintained regression
also verifies this case against a disposable signed HTTP repository.

Package profiles include arm64 and x86_64. Actual hosted installation was tested
on macOS arm64. Acquisition uses the selected storage ports; the five existing
database adapters expose the same history contract. The native disposable
workflow used SQLite, and does not qualify Intel hardware or other engines.
Database selection remains the captain's choice; no SQLite-only product gate
was added.

Browser verification showed 48 plugins across four pages, real version details,
installation commands and the signing-root guide. Old prototype screenshots,
permissions, tags and dependencies were removed from the two reused listing
identities rather than presented as facts about their new real packages.

## Coordinates and custody

| Item | Coordinate |
| --- | --- |
| Plugin source | `branespaceai/branespace_plugins@5d327da8208c7606d714858d4891008db67e3b1a` |
| Deployed web source | `branespaceai/branespace_web@9c1a1bf` |
| Core source | The commit introducing this report, based on `48cb4b687bba2b050e10b42e9759e5592ef0b051` |
| Registry identity | `ai.branespace.registry.staging` |
| Worker version | `c2ee75d7-9f30-475e-9781-fb4fb4c241ce` |
| Full publication generation | `0b20cc4661984346a2a9d4efad3beb9f` |
| Listing correction generation | `1c41d5e029304f1586f5eccf8bb44e18` |
| Correction candidate SHA-256 | `10d9424b4f66224ab3ba3593436c78a0b7709c9bbb14a28af1b9b6f0ace71800` |

Public bootstrap root SHA-256:

```text
c6abdbd71de3a47b4f57270a2f941e88a306ef3e67e94dc3e07b72aaba5eb140
```

Public readback at 16:25 UTC reported acquisition available, 48 plugins and 96
TUF targets (one release descriptor and one package per plugin). Root metadata
is version 1; targets, snapshot and timestamp metadata were version 3.

The Worker checks metadata every six hours. Snapshot and timestamp renewal use
separate encrypted Worker signing secrets. Root and targets private keys remain
in owner-only operator custody outside Git. Targets expire at
2027-01-10 16:22:01 UTC: the operator must renew them before
2026-11-27 04:22:01 UTC. Root expires at 2027-10-13 15:50:17 UTC; root authority
rotation requires a separately reviewed rollout. Expired metadata fails closed.
See `apps/registry/docs/PUBLICATION.md` in the web repository for the publishing,
renewal and uncertain-outcome recovery procedure.

First-party source uses the owner-approved AGPL-3.0-only license; existing
third-party notices remain in packages. GitHub repositories remain private, but
the published source packages are accessible through staging without GitHub
credentials. No production domain, release tag or qualified application bundle
was deployed.

## Focused verification

Run from Core unless a directory is stated. Commands requiring a loopback server
ran with the sandbox permission needed to bind that server.

```sh
.venv/bin/python -m unittest \
  tests.integration.extensions.registry_sources.test_cli_plugin_registries \
  tests.unit.app.services.registry_acquisition.test_verification \
  tests.integration.extensions.registry_sources.test_registry_acquisition
# 28 passed before adding the metadata-renewal regression.

.venv/bin/python -m unittest \
  tests.integration.extensions.registry_sources.test_registry_acquisition
# Final module: 11 passed, including the new renewal regression.

.venv/bin/python -m unittest \
  tests.integration.extensions.registry_sources.test_cli_plugin_registries \
  tests.integration.extensions.registry_sources.test_plugin_registry_source_server_composition \
  tests.integration.extensions.registry_sources.test_selected_registry_sources \
  tests.integration.extensions.registry_sources.test_registry_source_guards
# Earlier boundary run: 24 passed, 2 skipped (26 total).
```

Existing HTTP registry tests also passed (8 tests). Five focused ADR checks
passed: complete/reserved identities, resolved references, complete Accepted
spine, reciprocal amendments and exact normative companions:

```sh
.venv/bin/python -m unittest tests.integration.extensions.registry.test_http_plugin_registry_sources
.venv/bin/python -m unittest \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_current_and_legacy_adr_identities_are_complete_and_reserved \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_adr_references_resolve \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_current_decision_spine_is_the_complete_accepted_corpus \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_cross_adr_amendments_have_reciprocal_metadata \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_normative_companions_are_exact_single_layer_and_status_bound
```

Ruff over all 37 changed/new Python files, the changed source-file size limits,
relative links in the new design/ADR documents and `git diff --check` passed.

From `shell/web`:

```sh
npm run typecheck
npm run test:interaction -- \
  src/bridge/plugins/pluginRegistryClient.test.ts \
  src/host/system/plugins/RegistryManager.interaction.test.tsx
# Typecheck passed; 26 interaction/client tests passed.
```

From the web repository:

```sh
npm run typecheck:registry
node apps/registry/scripts/verify-publication.mjs \
  /private/tmp/branespace-publication-rehearsal-20261013/second-candidate \
  /private/tmp/branespace-publication-rehearsal-20261013/keys
# Passed: authorization, object availability, CAS rollback, uncertain-commit
# reconciliation, stale replay, renewal and removal of prototype listing facts.
```

The isolated build used only committed Registry source and staging bindings;
unrelated in-progress web design changes were excluded. Registry build and
deployment passed. Local D1/R2 publication rehearsal preceded hosted publication.

Disposable hosted CLI and renewal results are retained in
`/private/tmp/branespace-publication-rehearsal-20261013/` as
`staging-full-cli-home-result.json`, `staging-reacquisition-result.json` and
`staging-public-readback.json`. Publication attempt files and durable receipts
are retained there too. A failed initial local publication and a sandbox-denied
test invocation remain as diagnostic evidence; corrected scenarios passed.

## Known limits and unrun gates

The architecture boundary run executed 68 tests: 66 passed and two failed on
pre-existing source-catalog version expectations. The conversations assertion
expects 0.2.5 while baseline source already declares 0.2.6; the models assertion
expects 0.1.6 while baseline source already declares 0.1.7. Neither manifest was
changed here. An earlier broad project-metadata run also encountered existing
qualified-dependency expectations, a retired ADR-133 expectation and missing
ADR-175 Context heading. These are not a green whole-repository suite.

```sh
.venv/bin/python -m unittest \
  tests.architecture.repository.test_import_and_core_boundaries \
  tests.architecture.plugins.test_source_catalog_boundaries \
  tests.architecture.application.test_service_and_cli_layout_boundaries
```

No full product suite, canonical release evidence, compatibility-lock repin,
macOS application packaging/notarization, Intel or Linux runtime qualification,
other-database acquisition rehearsal, provider activation or real third-party
service integration was run. Shell installation was covered by focused client,
interaction, authenticated HTTP and server recomposition checks; a full manual
Shell session across a running server restart was not performed.
