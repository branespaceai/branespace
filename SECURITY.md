# Branespace Security Policy

## Release Scope

This policy applies to the internal/private Branespace `0.1.0rc1` engineering
release candidate. Public distribution is not authorized while the project has
no owner-selected license. Only the narrow environment described in
[SUPPORT.md](SUPPORT.md) is in scope.

## Reporting a Vulnerability

Report suspected vulnerabilities privately to the repository owner through the
established private project channel. Do not open a public disclosure, attach
live credentials, or include private Memory content. Provide a minimal
reproduction, affected exact release/pin coordinates, impact, and whether an
external computer or model-provider effect may have happened.

There is no public security-response SLA for this engineering RC. The owner
will coordinate validation, containment, and disclosure timing privately.

## Trust Model

`0.1.0rc1` is a same-user, trusted-host system:

- Core, the Web Shell, and every installed plugin are trusted by the same local
  operator.
- Plugin workers run as the current operating-system user with
  `containment=none`.
- The macOS computer-resource provider can execute approved commands with that
  user's authority and can therefore cause arbitrary or persistent local
  effects permitted to the user.
- The capability, policy, challenge, and presenter-proof layers mediate supported
  paths. They are not an operating-system sandbox and cannot constrain a
  malicious same-user plugin that bypasses those paths through ordinary OS
  access.

Do not install hostile, unreviewed, or marketplace-style third-party plugins in
this release. Run the node on a dedicated OS account or machine when stronger
separation from other local data is required.

## Network Boundary and Browser Authority

The supported node binds to loopback only. Non-loopback exposure, remote clients,
TLS termination by Core, and direct cross-origin browser access are unsupported.
The Web Shell must same-origin proxy `/api` to the loopback Core node; Core does
not grant CORS access to a separate origin.

Server launch creates two distinct, one-use URL-fragment credentials: the
command-authority handoff and the presenter handoff. The shell must remove both
from browser history immediately after capture, redeem them only over the
same-origin proxy, and keep the resulting Bearer token and presenter-session key
in memory only. Handoffs expire after five minutes; presenter sessions expire
after eight hours. Process restart invalidates all of them.

Every sensitive handoff, session, approval, cancellation, and inspection
response is intended to be non-cacheable. Clients must still avoid persistence,
logs, telemetry, crash reports, analytics, URLs, and idempotency keys containing
credentials. See the
[versioned Web Shell integration contract](docs/release/0.1.0rc1-web-shell-integration-v1.md).

The compatibility lock's `memory_candidate_probe` is non-secret but
integrity-critical. It is the shell's sole first-party source for one bound
Memory candidate; Core provides no provider/scope discovery. A matching
four-field echo proves mounted correlation and syntactic scope shape only. It
does not grant permission or prove scope existence, private data, policy, or an
active generation, and challenge preparation may still reject it. Never treat
an empty or mismatched echo as permission to try another provider or scope.

## Secrets and Local Data

Secrets are not settings. Core settings and connection records contain secret
references, never API-key or token values. Secret values must be provisioned
through the supported macOS Keychain, environment, or explicitly configured
dotenv source and must never be written to ordinary configuration fields.

Stopped-node snapshots exclude secret values, logs, and ephemeral run
coordination. Restores therefore require deliberate reprovisioning of external
plugin source catalogs and all Keychain, environment, or dotenv secret values
before startup.

The local home and snapshot machinery applies private filesystem permissions,
but `0.1.0rc1` does not claim application-level encryption at rest or forensic
erasure. Protect the host account, disk, backups, and copied artifacts using
operating-system controls. Memory's private corpus remains plugin-owned, but its
presence in a snapshot still makes that snapshot sensitive.

## Model and Computer-Output Egress

Provider selection is a data-egress decision:

- Ollama is the required local live-qualification path when hosted locally as
  pinned. Its canonical executable path and exact bytes are lock-pinned and
  revalidated; qualified tooling does not resolve it through ambient `PATH`.
  The final SG4 matrix must pass before the RC claims qualification.
- OpenAI sends prompts and related request data to the configured cloud service;
  it is implemented but not credentialed-live-qualified by default in this RC.
- A bound agent may send approved computer output to its bound model provider
  and expose it to the local operator under the declared
  `computer.output_to_agent_bound_model_and_local_operator.v1` flow.
- Private Memory content can influence model requests through an explicitly
  bound Recall path. Operators must review the selected model's egress class
  before approval.

Do not put credentials or unnecessary private data into prompts, command output,
Memory test facts, logs, or release evidence.

Release-gate evidence is bundled and therefore must use the closed sanitized
evidence schema. Never copy raw test transcripts into the bundle. Evidence must
exclude Bearer tokens, launch fragments, handoff/presenter secrets, private
Memory facts, prompts or model responses, computer output, temporary paths, and
environment or Keychain values. The closeout audit hashes every permitted
evidence file, and the qualified verifier rejects any additional rechecksummed
file.

Keep the internal bundle private even after sanitization. Its directory tree is
current-user-owned `0700` and every file is current-user-owned `0600`; broader
modes, foreign ownership, links, or special files invalidate it.

`SHA256SUMS` provides bundle integrity but is not a publisher signature. The
qualified release verifier must bind the lock and audit to the exact clean
closeout Git commit and reconstruct catalogs from the exact external Git
objects. The final annotated tag is an internal receipt. Until a signing policy
exists, its authenticity depends on obtaining the repository and tag through a
trusted private channel; an unsigned tag is not a public supply-chain claim.

## Execution and Recovery Limits

Cancellation and process termination are fail-closed for new supported dispatch,
but they cannot guarantee that an already dispatched model call, computer
command, subprocess descendant, or external provider effect has stopped. An
uncertain result must remain `outcome_unknown` or quarantined and must not be
automatically retried.

After restart, durable Jobs, Runs, Moves, approvals, and effect metadata are
inspectable. The release does not resume, redispatch, reconcile, or automatically
retry interrupted Runs. Start a new Run only after an operator has established
that doing so cannot duplicate an external effect.

If integrity, pin compatibility, or authority custody is in doubt, stop the
node, preserve evidence without exposing secrets, rotate affected credentials,
and restore a verified pre-incident snapshot into an absent home using the
previous exact release bundle. Never down-migrate or run an old binary over a
forward-migrated home.

## Security Non-Claims

`0.1.0rc1` does not claim protection against a malicious same-user process,
host compromise, hostile plugins, a compromised Web Shell, physical access,
provider-side retention, remote network attack surfaces, or data recovery after
forensic deletion. It also does not claim hard cancellation of in-flight
effects. These boundaries are release limitations, not implied guarantees.
