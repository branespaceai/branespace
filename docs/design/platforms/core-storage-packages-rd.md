# Separately packaged Core storage — R&D profile

This guide describes the native personal and managed Core package paths. It is
supporting documentation, not architecture authority or release qualification.
[ADR-175](../../adr/decisions/substrate/ADR-175-startup-selected-core-storage-adapters.md)
owns infrastructure admission, initialization and maintenance. SQLite remains
bundled and default; using it requires no package admission or braneID account.

## Package and host boundary

A storage package supplies its own implementation of
`branespace.plugin_api.infrastructure.core_storage_v1.CoreStorageFactory`.
It receives one captured revision, destination and read-only credential resolver,
and returns the existing storage, initialization and maintenance interfaces,
including `probe_initialization()` to verify the adapter's initialization
credentials before the host enters database initialization.
Factory composition validates the destination without opening a database or
reading a credential. SQL, drivers and migrations stay inside the adapter.

A managed package supplies
`branespace.plugin_api.infrastructure.managed_storage_v1.ManagedCoreStorageFactory`
instead. Its context additionally carries admitted history; its result supplies
runtime/operator storage, initialization, namespace lifecycle and maintenance.
One package identity declares one profile and factory. The loader requires that
profile's exact context and result types. A matching engine label grants no
additional authority.

The host owns private selection files, credential provisioning and runtime
exclusion. A package must not discover those files or select its own provider.
Explicit imports from Core are limited to `branespace.kernel` and
`branespace.plugin_api`; candidate inspection rejects explicit private imports.
This check and artifact integrity do not sandbox native code or establish that it
is benign. Package admission is an explicit trusted-infrastructure decision.

The manifest is `storage-provider.json`, with these required fields:

| Field | Meaning |
| --- | --- |
| `schema` | `branespace.core-storage-package.v1` |
| `provider_id` | Stable lowercase dotted artifact identifier; `branespace.` is reserved for the host |
| `engine` | Adapter's engine identifier |
| `profile` | `personal-core.v1` or `managed-core.model-only.v1` |
| `contract_id` | `branespace.core-storage.v1` |
| `api_digest` | Exact hexadecimal digest reported by `storage-provider host` |
| `factory` | Declared Python `module:attribute` returning the profile's storage services |
| `destination_kind` | `local-path` or `coordinates`; the current managed profile requires `coordinates` |
| `destination` | One filename under `data/`, or `config/core-storage.destination.json` for coordinates |
| `artifacts` | Explicit relative code/resource paths, excluding the manifest itself |
| `dependencies` | Map of normalized installed distribution names to exact versions |

The optional `setup` field declares a label and bounded inert input fields for
native setup, described below. Omitting it leaves the package available through
the CLI, with native form selection disabled.

The manifest is included automatically in the artifact. Python package parents
need explicit `__init__.py` files. Package code and migration resources load from
the same verified immutable snapshot. Undeclared files are not package resources.
Dependencies must already be installed; admission does not install them.

The conservative R&D API digest covers Core's kernel and public plugin API bytes.
It is an exact host contract pin, not a semantic-version compatibility promise or
a license/dependency audit. Driver distributions and their required transitive
dependencies still need appropriate packaging and qualification.

## Inspect, admit and select

Use a fresh private home for first selection. Inspect the package and review its
source, dependency declaration and reported digest before admission:

```sh
branespace storage-provider host
branespace storage-provider inspect --package /private/path/provider
branespace storage-provider admit --home "$BRANESPACE_DEMO_HOME" \
  --package /private/path/provider --artifact "$REVIEWED_ARTIFACT_SHA256"
branespace storage-provider list --home "$BRANESPACE_DEMO_HOME"
branespace init --home "$BRANESPACE_DEMO_HOME" \
  --storage-provider example.storage.engine
```

Inspection and admission do not execute candidate code. Admission requires a
stopped Core and records the exact reviewed artifact and profile in private bootstrap
custody. The first selected factory call validates the destination when preparing
native setup or initializing through the CLI; it opens no database by itself.

For `coordinates`, add `--destination /private/path/destination.json` to `init`.
The input must be an owned, single-link regular file with mode `0600`, containing
a bounded JSON object. The host canonicalizes JSON; the adapter validates its
closed non-secret coordinate schema before those bytes or an initialization
binding are persisted. Credentials are references to independently provisioned
vault entries. A local-path adapter does not accept coordinate input.

Later `init`, `dev` and `serve` retain the chosen provider. Missing, altered or
incompatible package bytes require recovery; startup does not choose another
store. Changing the selected provider identity requires a new instance.

For an admitted managed package, initialize its dedicated service home with:

```sh
branespace managed-service init --home "$BRANESPACE_DEMO_HOME" \
  --storage-provider example.storage.managed \
  --destination /private/path/destination.json
```

The managed initializer validates the opaque canonical destination through that
factory before publishing its target or initialization binding. Subsequent init
commands retain the selected package when `--storage-provider` is omitted. They
cannot redirect an initialized or staged home to another provider. Personal init
cannot initialize a managed profile.

Private package-admission records now include the profile in their version-two
format. This new-instance R&D workflow does not migrate earlier development pins.

## Select through native database setup

After admitting a reviewed package into a fresh home, launch native setup
explicitly. Admission has already written bootstrap records, so this home is no
longer an empty scaffold that implicitly opens setup:

```sh
branespace serve --home "$BRANESPACE_DEMO_HOME" \
  --host 127.0.0.1 --port 8774 --shell-url http://127.0.0.1:5173/ \
  --storage-setup
```

This development command assumes the separate Vite Shell is running and proxying
to that Core port. Open its printed one-time storage-setup link. Review the
adapter and destination, choose Create, and then Continue. Follow the new trusted
Shell launch link printed after Continue; setup authority never becomes ordinary
Core authority. An installed Shell launcher opens its new window itself. These
Continue instructions apply to the personal profile. A managed package uses the
same destination/password setup and reaches `managed_storage_ready`; complete
the separate [managed service setup](managed-workspace-rd.md) before teammates join.

A local-path package opts in with:

```json
"setup": { "label": "Private local storage", "fields": [] }
```

A coordinate package supplies one to sixteen uniquely keyed non-secret fields.
Text fields declare `key`, `label`, `kind: "text"`, `default` and `limit` (1–1024).
Integer fields declare `key`, `label`, `kind: "integer"`, `default`, `minimum` and
`maximum` (within 0–2147483647). Text defaults may be empty; submitted values
must be nonempty, bounded and free of control characters. Keys use lowercase
letters, digits and underscores, begin with a letter, and have at most 64 characters.
Labels contain plain text, not markup or executable code. Bounds and defaults
are validated during inert inspection. PostgreSQL's bundled definitions live in
its own adapter; the Shell does not prescribe an engine's field names.

This first coordinate form creates an owned runtime/migration credential pair.
It presents password fields separately and adds `runtime_secret_ref` and
`operator_secret_ref` to the adapter's canonical JSON destination. Those keys,
and `schema`, are reserved and cannot be declared as inputs. Password values
never enter this JSON, package metadata or ordinary settings. Other credential
schemes are outside this form's current scope.

The form selects the exact provider ID and artifact digest, not just an engine.
Metadata inspection does not load package code. A changed catalog selection
requires explicit reselection; unresolved setup retains its original artifact.
The host owns credential creation, uncertainty, cleanup and recovery. The adapter
validates its complete destination and probes its credentials through its factory
ports. A failed probe allows explicit cleanup of unused owned credentials;
entered database work must be reconciled without an automatic retry.

## Replace the selected package

Stop Core, its supervisor and commands using the home. Inspect and explicitly
admit the replacement package, then run:

```sh
branespace storage-maintain --home "$BRANESPACE_DEMO_HOME"
```

The provider identity, profile, engine and destination contract must remain the same.
Maintenance applies checksummed forward migrations and records the new artifact
revision while preserving store identity and user data. Ordinary startup refuses
the replacement until that transition settles. Interrupted initialization or
maintenance retains its exact package target; admitting different bytes cannot
replace that unresolved intent. No schema rollback or hot switch is implied.

For a managed package, explicitly drain the namespace and stop its service before
admitting the replacement. Then run:

```sh
branespace managed-service maintain --home "$BRANESPACE_DEMO_HOME"
```

The namespace barrier, recoverable forward migration,
canonical admission receipt and runtime-grant rules are the same as for the
bundled managed adapter. Personal `storage-maintain` cannot bypass that lifecycle.
Ordinary data access uses the runtime credential; managed service startup also
uses the operator credential to advance namespace generation. Neither starting
the service nor admitting a package automatically applies migrations.

## Managed backup and restore

An admitted managed factory also supplies `ManagedStorageRestoration`. Use the
same [captain backup/review/restore commands](managed-core-restore-rd.md) with the
selected package. The adapter owns coherent database capture, native utility and
archive validation, replacement exclusion, atomic history/deletion-exclusion
publication and database readback. No native connection, snapshot or writer scope
escapes to the coordinator. The host owns independent operator/anchor custody,
review acknowledgment, object archives and publication ordering.

The optional native-tool directory is interpreted by the selected adapter.
PostgreSQL requires supported 17.11 utilities; other adapters own their own
requirements. A missing tool or damaged archive cannot enter replacement. Once
replacement is entered, reconcile the exact intent without replay. Restoring
requires the same deployment and exact provider artifact; engine-name equality
cannot substitute for either. Retain that artifact throughout recovery.

Independent packaged PostgreSQL has focused backup/restore and fresh-process
reconciliation evidence. This does not qualify another engine or the separate
personal stopped-node snapshot format. The factory API digest has changed;
reinspect and admit newly built packages for fresh development homes.

These profiles cover native package admission, declared native setup forms and
managed restoration composition. Remote package acquisition and broad driver/runtime
qualification remain outside the verified scope. Refer to the
[coverage snapshot](core-storage-coverage.md) for exact behavioral evidence and
the remaining whole-goal work.
