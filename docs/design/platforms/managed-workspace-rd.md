# Fresh managed workspace: R&D walkthrough

This is non-authoritative implementation guidance for the current
`managed-core.model-only.v1` slice. It is not production qualification or general
PostgreSQL support. ADR-173, ADR-174 and ADR-175 govern identity, execution and
storage. Personal Core defaults to local SQLite and needs no ID account, network
connection or managed workspace. Selecting a remote personal database does not
make it a managed workspace or require braneID.

The owner selected this first managed profile as the current goal's enterprise
exit on 2026-10-12. It includes private conversations, model runs, exact-version
attachments and queues. Managed tools/computer actions, Memory/Relevance, channels
and schedules are deferred; those features remain available in Personal through
the selected storage interfaces. This walkthrough does not enable them on the
managed service. Full public release qualification is separate work.

The flow is: an administrator provisions ID and a TLS Core service; a captain
grants membership and publishes a model profile; each teammate joins from their
own local Core, enrolls that node, and signs in through the local Web Shell.
Managed conversations belong to the selected service. Joining does not upload
Personal conversations. Model execution and provider credentials remain on the
originating teammate's node.

The examples use synthetic names and public references. Replace paths, origins,
identifiers and model selection deliberately. Never substitute passwords, API
keys or tokens into command arguments or the configuration JSON below. Commands
describe the current interfaces. The combined selected-TLS rehearsal completed
captain setup, browser Join/sign-in, node enrollment and an actual Engine turn
using a deterministic model fixture. The paid OpenAI example and complete local
`onboarding prepare-provider` sequence below were not exercised in that rehearsal;
their command shapes were source/parser checked. This guide is not evidence of
general backend eligibility or a qualified enterprise deployment.

## 1. Prepare the development hosts

Use Python 3.14 for Core and Node 24.16.x for the sibling `branespace_web` ID
application. Current native custody evidence is from POSIX development hosts;
this guide makes no Windows deployment claim. Obtain the matching Core,
`branespace_plugins` and `branespace_web` source checkouts explicitly.

On the service host, install Core with `server`, `identity` and `postgres` extras;
on each teammate node, `server` and `identity` suffice. From the Core checkout:

```sh
python3.14 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[server,identity,postgres]"

export CORE_ROOT=/absolute/path/branespace
export PLUGIN_ROOT=/absolute/path/branespace_plugins
export CAPTAIN_HOME=/absolute/path/managed-core
export SERVICE_CONFIG=/absolute/path/service.json
export ENGINE=ai.branespace.core.agentic_engine
export MODEL_PROVIDER=ai.branespace.provider.openai
export MODEL_ID=gpt-5.6
```

`MODEL_ID` names the registered selection used by the focused R&D checks; it is
not a promise of account access or a completed external model call. Choose an
available model deliberately and use the same selection in all following steps.
The administrator supplies DNS, certificates and trusted CA bundles before
starting services:

- ID: `https://id.example.test`, with an explicitly managed TLS ingress to its
  loopback Node listener on `127.0.0.1:5182`.
- Core: `https://core.example.test:8443`, served with Core's native TLS listener.
  Core does not use forwarded proxy headers as authority in this profile.
- PostgreSQL: an existing database with separate ID and Core namespaces,
  migration/operator credentials, and restricted runtime roles. Database TLS
  must verify the actual hostname and CA.

ID's plaintext loopback development issuer is insufficient for this Core join
configuration, which requires HTTPS. Private CA files are public trust material;
private keys and database credentials stay with their respective host owners.

## 2. Start ID and register a native Core client

Use the sibling repository's `apps/id/docs/README.md` as the exact ID setup
reference. Its Node/PostgreSQL profile is the private deployment path here.
Workers/D1 has a separate portability proof; Node SQLite is a test fixture.

Apply `apps/id/migrations/postgres/0001_identity.sql` once to a blank ID namespace
using the separately provisioned migration credential and its selected search
path. Grant the ID runtime only its required table/sequence access. ID startup
does not migrate. Core never reads the ID tables or receives ID's DB credential.

From the `branespace_web` root, install dependencies with `npm ci`, then configure
protected inputs through the deployment's secret workflow. File names below
are references, not secret values:

```sh
export ID_ISSUER=https://id.example.test
export ID_CORE_RESOURCE=https://core.example.test:8443/api
export ID_SECRET_FILE=/absolute/path/private/id-signing-secret
export ID_DATABASE_CA_FILE=/absolute/path/database-ca.pem
export ID_DATABASE_URL_FILE=/absolute/path/private/id-operator-database-url
export ID_ACCOUNT_INPUT_FILE=/absolute/path/private/id-account.json
export ID_CLIENT_INPUT_FILE=/absolute/path/native-core-client.json
export ID_CLIENT_OUTPUT_FILE=/absolute/path/private/new-native-client.json
npm run build:id
npm run operator --workspace @branespace/id -- create-account
npm run operator --workspace @branespace/id -- create-client
```

The account file contains `name`, `email`, and `password`, supplied privately.
Retain the returned `accountId`: it is the exact OIDC subject used for membership,
not the email address. Provision a separate account and membership for each
teammate. The public native client can be shared by those installations; its
registration does not grant them membership. The client input is non-secret:

```json
{
  "client_name": "Development Core workspace",
  "redirect_uris": ["http://127.0.0.1:49152/callback"],
  "purpose": "core"
}
```

The explicit `core` purpose creates a public native client with S256 PKCE and
links the configured Core resource. Read its generated `clientId` from the
protected, newly created output file through the deployment workflow. Only that
public identifier belongs in Core configuration. Use the same ID signing secret,
issuer and Core resource for operator and runtime, but start ID with its runtime
database credential:

```sh
export ID_DATABASE_URL_FILE=/absolute/path/private/id-runtime-database-url
npm run start --workspace @branespace/id
```

Keep ID's TLS ingress running. Remove temporary account inputs through the
secret-management workflow. Account creation and native-client registration
do not create Core membership. Public signup, verified email ownership, refresh
tokens, MFA and public password recovery are outside this ID slice.

## 3. Initialize Core storage and its service policy

Follow [Managed Core storage](managed-core-storage-rd.md) to provision the blank
Core namespace and private destination JSON. The pre-Core vault must already
resolve its `os:` or securely injected `env:` credential references. Do not run
ordinary Personal `init` against `CAPTAIN_HOME`.

```sh
branespace managed-service init --home "$CAPTAIN_HOME" \
  --destination /absolute/path/core-destination.json
```

Save this service policy as a regular owner-only `0600` file at `SERVICE_CONFIG`.
Replace `native-client-id-from-ID` with the registered public ID. The TLS private
key must also be an owner-only regular file. Certificate names must match the
public origin. Bind to the actual numeric service interface; the loopback example
below works only for clients that can reach that same host.

```json
{
  "schema_id": "branespace.managed_service.v1",
  "profile": "managed-core.model-only.v1",
  "public_origin": "https://core.example.test:8443",
  "bind_host": "127.0.0.1",
  "bind_port": 8443,
  "certificate_file": "/absolute/path/core-service.pem",
  "private_key_file": "/absolute/path/private/core-service.key",
  "issuer": {
    "context_id": "development-team",
    "issuer": "https://id.example.test",
    "discovery_url": "https://id.example.test/.well-known/openid-configuration",
    "client_id": "native-client-id-from-ID",
    "redirect_uri": "http://127.0.0.1:49152/callback",
    "signing_algorithm": "ES256",
    "resource": "https://core.example.test:8443/api",
    "tls_ca_file": "/absolute/path/issuer-ca.pem",
    "proof_max_age_seconds": 300
  },
  "execution": {
    "agent_provider_id": "ai.branespace.core.agentic_engine.agent_run",
    "model_provider_id": "ai.branespace.provider.openai.default",
    "model_id": "gpt-5.6"
  }
}
```

Omitting `execution` permits metadata and prior-evidence operations but does not
admit new model work. The following setup prepares the exact configured tuple.

## 4. Captain: publish a profile and admit a teammate

The captain commands use the selected namespace and their own bounded operator
admission. Run each step once and inspect its result before continuing. These
commands configure registered contracts; no provider API key belongs on the
service host for this workflow.

For each of `$ENGINE` and `$MODEL_PROVIDER`, run `install`, then `enable`, then
`activate`, substituting one plugin ID and action at a time:

```sh
branespace managed-service plugin install "$ENGINE" \
  --home "$CAPTAIN_HOME" --configuration "$SERVICE_CONFIG" \
  --plugin-source-root "$CORE_ROOT/plugins" --plugin-source-root "$PLUGIN_ROOT"
```

Then grant the exact Engine-to-model scope and create the matching visible preset:

```sh
branespace managed-service model-authority grant \
  --home "$CAPTAIN_HOME" --configuration "$SERVICE_CONFIG" \
  --plugin-source-root "$CORE_ROOT/plugins" --plugin-source-root "$PLUGIN_ROOT" \
  --caller-plugin-id "$ENGINE" --provider-id "$MODEL_PROVIDER.default" \
  --model-id "$MODEL_ID"

branespace managed-service preset create \
  --home "$CAPTAIN_HOME" --configuration "$SERVICE_CONFIG" \
  --display-name "Team text model" \
  --agent-provider-id "$ENGINE.agent_run" --agent-provider-plugin-id "$ENGINE" \
  --model-provider-id "$MODEL_PROVIDER.default" \
  --model-provider-plugin-id "$MODEL_PROVIDER" --model-id "$MODEL_ID"

branespace managed-service identity provision \
  --home "$CAPTAIN_HOME" --configuration "$SERVICE_CONFIG" \
  --subject ACCOUNT_ID_RETURNED_BY_ID
branespace managed-service inspect \
  --home "$CAPTAIN_HOME" --configuration "$SERVICE_CONFIG"

branespace managed-service serve \
  --home "$CAPTAIN_HOME" --configuration "$SERVICE_CONFIG" \
  --plugin-source-root "$CORE_ROOT/plugins" --plugin-source-root "$PLUGIN_ROOT"
```

Retain the service inspection's exact `store_id` and `history_id`. Membership
provisioning returns the principal, private space and revision. `identity inspect`
reads the current state; `identity revoke` and `activate` require the subject and
current `--expected-revision`. Authentication alone never provisions membership.
Use `plugin list`, `preset list` and `model-authority inspect` under the same
captain prefix to inspect configuration after an uncertain command.

## 5. Teammate: prepare the local origin and join

Each teammate initializes a separate Personal home. Keep the same explicit source
roots and compatible Engine/provider artifacts on this host. Install the model
provider through local onboarding, keeping its credential in the local vault.
The existing [local setup guide](../../development/plugin-workspace-and-local-registry.md#5-complete-onboarding-in-the-shell)
describes the full Personal wizard. For a managed-only text origin, the bounded
CLI setup below avoids choosing unrelated embedding defaults:

```sh
export ORIGIN_HOME=/absolute/path/personal-core
branespace init --home "$ORIGIN_HOME"
branespace onboarding prepare-provider --provider openai \
  --home "$ORIGIN_HOME" \
  --plugin-source-root "$CORE_ROOT/plugins" --plugin-source-root "$PLUGIN_ROOT" \
  --secrets-json-stdin
```

Supply the bounded `api_key` secret document over standard input through the
trusted secret workflow; do not type it into command arguments or this guide.
On the local home, install, enable and activate `$ENGINE` using the ordinary
`branespace plugins` commands, checking each result. Install and activate require
the explicit source roots; enable uses the already installed record:

```sh
branespace plugins install "$ENGINE" --home "$ORIGIN_HOME" \
  --plugin-source-root "$CORE_ROOT/plugins" --plugin-source-root "$PLUGIN_ROOT"
branespace plugins enable "$ENGINE" --home "$ORIGIN_HOME"
branespace plugins activate "$ENGINE" --home "$ORIGIN_HOME" \
  --plugin-source-root "$CORE_ROOT/plugins" --plugin-source-root "$PLUGIN_ROOT"
```

The Core source root supplies the inert contract manifests; do not manually
activate contract stewards. Start the local server after these steps so its
mounted runtime includes the activated Engine and provider. Grant the local
exact model scope separately:

```sh
branespace model-inference authority grant --home "$ORIGIN_HOME" \
  --plugin-source-root "$CORE_ROOT/plugins" --plugin-source-root "$PLUGIN_ROOT" \
  --caller-plugin-id "$ENGINE" --provider-id "$MODEL_PROVIDER.default" \
  --model-id "$MODEL_ID"
```

The captain supplies a non-secret join file with the exact service identities.
CA paths name files on the teammate's host; use `null` when the relevant system
trust store already trusts that service. Include both fields even when null.
The UUIDs below are examples and must be replaced with inspected service values:

```json
{
  "service_origin": "https://core.example.test:8443",
  "store_id": "11111111-1111-4111-8111-111111111111",
  "history_id": "22222222-2222-4222-8222-222222222222",
  "context_id": "development-team",
  "issuer": "https://id.example.test",
  "discovery_url": "https://id.example.test/.well-known/openid-configuration",
  "client_id": "native-client-id-from-ID",
  "redirect_uri": "http://127.0.0.1:49152/callback",
  "signing_algorithm": "ES256",
  "resource": "https://core.example.test:8443/api",
  "issuer_ca_file": "/absolute/path/issuer-ca.pem",
  "service_ca_file": "/absolute/path/core-ca.pem"
}
```

```sh
branespace managed join --home "$ORIGIN_HOME" \
  --configuration /absolute/path/workspace.json
branespace managed inspect --home "$ORIGIN_HOME"
```

Join opens the external browser for ID sign-in and explicit consent, verifies
membership through Core TLS, and saves only the local connection metadata. The
returned local `context_id` is a UUID, distinct from the configuration's
`development-team` label. Retain that UUID and its current revision. Joining
does not retain a reusable human login token.

## 6. Enroll and prove this origin node

On the teammate host, substitute the inspected local context UUID and revision:

```sh
branespace managed node prepare --home "$ORIGIN_HOME" \
  --context LOCAL_CONTEXT_UUID --expected-context-revision CONTEXT_REVISION \
  > /absolute/path/node-manifest.json
branespace managed node inspect --home "$ORIGIN_HOME" --context LOCAL_CONTEXT_UUID
```

The manifest contains public scope and a credential digest. The raw credential
stays in the local vault. Transfer only the manifest to the captain, who runs:

```sh
branespace managed-service node enroll \
  --home "$CAPTAIN_HOME" --configuration "$SERVICE_CONFIG" \
  --manifest /absolute/path/node-manifest.json
```

Return the resulting `node_id` and revision to the teammate. Use the current
local binding revision from `managed node inspect` for proof:

```sh
branespace managed node prove --home "$ORIGIN_HOME" \
  --context LOCAL_CONTEXT_UUID --expected-revision LOCAL_BINDING_REVISION \
  --node-id CAPTAIN_NODE_UUID --node-revision CAPTAIN_NODE_REVISION
```

Require a confirmed active local binding before sending. If enrollment's outcome
is unknown, the captain can `node inspect --credential-id CREDENTIAL_UUID` using
the manifest's identifier. Inspect local custody too; do not generate a second
credential as a retry. Node authority is separate from human membership.

## 7. Open the local Web Shell

Install Shell dependencies once with `npm --prefix shell/web ci`. Keep these two
processes running from the Core checkout, on the teammate host:

```sh
branespace serve --home "$ORIGIN_HOME" \
  --plugin-source-root "$CORE_ROOT/plugins" --plugin-source-root "$PLUGIN_ROOT" \
  --host 127.0.0.1 --port 8774 --shell-url http://127.0.0.1:5173/
```

```sh
BRANESPACE_API_TARGET=http://127.0.0.1:8774 npm --prefix shell/web run dev
```

Open Core's one-time trusted Shell launch URL to pair the browser; keep that
pairing URL private. Then use **Choose workspace** to select the joined managed
context, confirm the switch, choose **Sign in**, finish ID sign-in/consent in the
external browser, and choose **Complete sign-in**. Create a conversation and
choose the captain's model profile before sending text.

As an alternative to CLI join, **System → Settings → Managed workspaces** accepts
the same non-secret JSON: **Review configuration → Trust and sign in → Complete
workspace join**. The first onboarding screen also offers **Join managed
workspace**. Node enrollment and local model preparation remain prerequisites.

This initial engine profile is text-only and model-only: no tool execution,
artifacts, memory profile, general background worker or arbitrary plugin-private
PostgreSQL storage is implied. Catalog visibility does not grant model authority
or establish local provider readiness. The same model tuple must be registered
and authorized centrally and ready on the origin.

## Private file transfers

After signing in to a managed workspace, open **File transfers → Upload file**
and choose one file of at most 16 MiB. This explicitly sends that file to your
private space on the selected service. Use **Download file** to retrieve its
exact version under current sign-in and ownership checks.

The list tracks this browser's transfers. It retains import identifiers and,
after confirmation, artifact/version references; it keeps no file bytes,
filenames, content digests or login tokens. Confirmed references survive receipt
expiry. **Remove from this list** removes only that browser reference and leaves
the service-owned file in place. This is not a complete artifact catalog.

If an upload is uncertain, retain its reference and choose **Check import**
after signing in again. Inspection never repeats the upload. An unresolved or
expired receipt cannot prove that no file was created. The current managed
model-only Agent profile cannot use these files as attachments.

The native HTTPS client, protected local routes and Shell component have focused
R&D checks. A [three-browser rehearsal with real ID](core-storage-coverage.md#real-braneid-and-browser-private-file-rehearsal--2026-10-11)
now verifies private uploads/downloads, foreign-file refusal, expiry, membership
revocation, explicit sign-out and service/local Core restart. These bounded file
checks do not qualify attachments or the other managed workflows.

### HTTP interface

The service advertises `managed-artifacts.v1` for explicit private uploads and
exact artifact/version downloads. The native client checks that contract and the
selected deployment before sending human authority or file bytes. It follows no
redirects and retries no upload automatically.

Every operation requires the current human bearer token, deployment store/history
headers and this exact contract. `POST /api/managed/v1/artifact-imports` accepts
the existing `application/vnd.branespace.artifact-import.v1` binary envelope
(four-byte big-endian JSON metadata length, UTF-8 `display_name`/`media_type`
metadata, then at most 16 MiB of bytes) and a canonical UUID `Idempotency-Key`.
Success returns artifact, version and content identities plus `duplicate`.
The supplied display name participates in request equality but is not retained
as a file path or public profile field.

After an uncertain response, retain the UUID and call the body-free
`POST /api/managed/v1/artifact-imports/{operation_id}/inspect` under fresh sign-in.
It reports `confirmed` with the artifact or `unresolved`; it never starts another
import. An unresolved result is not proof that another upload is safe.

`GET /api/managed/v1/artifacts/{artifact_id}/versions/{version_id}/content`
returns exact owned bytes as an attachment with `Cache-Control: no-store`.
Range requests are rejected. Conditional headers and content digests supply no
authority. Captain membership does not grant access to another member's material.
Joining still uploads nothing automatically. The protected service volume must
be included in its coordinated backup; private imports do not enable sharing,
model disclosure, tool execution, search or rendering.

## Inspect permitted operational metadata

The captain uses the independently provisioned service host and its operator
credential. An ordinary braneID membership, an `admin` claim, or a caller-supplied
principal identifier does not grant that authority. The same person's signed-in
workspace session still sees only that person's private data. This profile does
not expose a remote administrator or private-content audit API.

These are the seven read-command families registered under `managed-service`:

| Command suffix | Permitted result | Authority and availability |
| --- | --- | --- |
| `inspect` | Store/history IDs, service generation and operating phase. | Exact selected deployment; remains useful while drained or ID is unavailable. |
| `identity inspect --subject SUBJECT` | The configured issuer's exact subject binding: Core principal/private-space IDs, membership state and revision. | Operator admission for this configured context; no account credentials or other issuer's binding. |
| `node inspect --node-id NODE` or `--credential-id CREDENTIAL` | Enrolled node ID, scope, state, revision and public credential identifier. | Current namespace admission; never the credential value or verifier digest. |
| `plugin list` | Deployment source/catalog, lifecycle and activation configuration. | Explicit trusted source roots and current namespace admission; no user conversation or object body. |
| `preset list` | Deployment model Profile configuration and pagination. | Current namespace admission; does not inspect a user's captured Run or prompt. |
| `model-authority inspect --caller-plugin-id PLUGIN --provider-id PROVIDER --model-id MODEL` | The exact configured model scope and grant state. | Current selected history and runtime admission; does not invoke a provider. |
| `restore inspect [--intent INTENT] [--offset N] [--limit N]` | Retained restore intent/phase, review digest and paged content-free work/deletion provenance. | Independent enrolled history anchor and exclusive local recovery custody. Follow the [restore guide](managed-core-restore-rd.md); no enrolled anchor means inspection is unavailable. |

Supply `--home` and `--configuration` for the selected service, and the explicitly
trusted `--plugin-source-root` values for plugin/model inspection. There is no
generic ledger, object, Job or conversation reader among these commands. Personal
CLI inspection and personal HTTP inspection routes are not managed audit APIs.
Shared SQL credentials are not distributed to teammates.

Drain closes ordinary membership, node, plugin, preset and model-authority reads;
the separate namespace/restore inspection paths retain their bounded operational
purpose. Revoking the captain's ordinary workspace membership does not delete the
independently provisioned host authority. Conversely, possession of that person's
OIDC token cannot invoke captain commands or read another user's private material.

`cleanup`, `restore reconcile`, lifecycle changes and other maintenance commands
can change durable state; their metadata responses do not make them read-only
inspection. Raw database/host/backup access remains infrastructure trust outside
application privacy and audit guarantees. No private-content auditor role or
database-native audit-logging guarantee is introduced by this workflow.

## Inspect uncertainty and maintain deliberately

Human bearer tokens live only in the local Core process, expire within the
issuer's finite five-minute access-token window, and are not refreshed. Sign in
again after expiry or Core restart. **Sign out** clears that local human session;
it does not undo a model effect. ID browser-session revocation is also distinct
from already issued access-token expiry. Leaving a workspace retains its remote
data and does not convert it into Personal data.

For a lost response or cancelled send, retain the operation identifier and use
**Retained operations → Inspect operation**. Do not resend or invent a fresh key
to turn an unknown result into a second effect. Absence of a local success
message, or unavailable custody, does not prove that execution never happened.
Inspection remains available separately from human sign-in where prior-attempt
custody admits it. Stop tracking only after an explicitly settled/disposed state.

Archive before permanent deletion. Object cleanup may remain pending after the
logical deletion; the captain's bounded `managed-service cleanup` command reports
completed and globally pending candidate counts. Membership revocation cannot
undo already authorized effects or erase their retained uncertainty evidence.

For artifact changes, drain and maintain using the
[storage guide](managed-core-storage-rd.md#run-and-maintain); keep origin Personal
maintenance separate. Do not edit storage identities, redirect an existing home,
or fall back to SQLite after a managed failure. Password values may rotate behind
fixed secret references; replacing the bound database CA is not yet an admitted
maintenance operation.

Focused real ID/OIDC, native SQLite/PostgreSQL, TLS, command and HTTP tests cover
individual boundaries. They do not qualify this whole deployment, a paid model
request, remote cloud hosting, failover, arbitrary database engines or a release.
The captain test
`tests/integration/governance/managed_service/test_setup_commands.py` includes
blank selected TLS PostgreSQL initialization through real CLI setup and service
composition, without a SQLite mirror or model effect. The walkthrough's JSON and
CLI examples were also validated against current parsers; that check does not
execute the deployment.
