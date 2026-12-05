# ADR-122: Plugin-Owned Computer Execution, Trusted-Host Authority, And Resource Binding

Date: 2026-07-22

## Status

Accepted

On 2026-12-05, ADR-122 and ADR-146 clarified Windows current-user execution for
an ordinary desktop launch by a member of the local Administrators group.

Amended with ADR-123/175 on 2026-11-03 only for the shared Run-bound Move lifecycle:
exact T1/T2 receipt validation occurs in its writer; custody is acknowledged only
after confirmed commit and cleanup, without a separate normal receipt acquisition.
Physical reservations, approval consumption, uncertain outcomes and subsequent
delivery authority remain unchanged. Direct-supervised execution is unchanged.

Amended by ADR-175 on 2026-10-09 for selected Core persistence. Atomic consent,
intent/reservation and terminal writes, exact fresh readback, one-attempt effect
ordering and conservative uncertainty remain mandatory for every adapter.
Storage selection grants no additional execution authority.

Amended by ADR-159's owner-approved 2026-09-26 exact-material acquisition
amendment for optional contextual-tools v2 Runs. A distinct registered acquisition
capability and separate exact read/disclosure reviews admit canonical acquired
inputs without widening existing execute packages, initial-input consent, model
encoding or uncertain-outcome semantics.

Accepted on 2026-07-22 after review of the local-computer provider,
agent-engine consumer, authority, cross-platform, and no-containment
boundaries.

Amended by ADR-163 on 2026-09-05 to add a separate opaque host-derived
`computer_selection_id` for durable profile intent. It is privately derived
from the exact provider-plugin, provider, and provider-resource tuple;
`provider_resource_id` stays stable for the same logical selectable resource
and changes when that identity changes. The existing `resource_reference`
remains generation-local, non-authorizing, and mandatory for every direct
preparation, approval, and execution operation; no stale alias is admitted.

Normative companion: docs/adr/companions/2026-07-22-direct-supervised-computer-execution-contract.md

Amends: ADR-034, ADR-040

Builds on ADR-004, ADR-010, ADR-016, ADR-023, ADR-028, ADR-065, ADR-097,
ADR-116, ADR-117, and ADR-118.

Amended by ADR-123 on 2026-07-26 to admit the previously reserved finite
Run-bound delegation and `agent.run.computer_resource` role for one exact
trusted-host resource in `agent.run.sequential.trusted_host.v1`, including
presenter-bound approval, revocation/admission serialization, shared
physical-resource quarantine, durable terminalization of each known validated
response, and automatic delivery only while the same callback and worker
remain live and unfrozen and the delegation remains non-revoked under the
fixed bound destination invariant. The direct-supervised profile remains
unchanged.

## Context

A production agent engine and direct local operator now need to execute work on
an explicitly selected computer. Local macOS, Linux, and Windows machines,
remote hosts, disposable sandboxes, and cloud resources may all provide that
kind of work, but they do not share one implementation, trust claim, lifecycle,
or containment guarantee.

Putting process execution inside an agentic-engine plugin would make that
engine the private owner of computer access. A raw command string or generic
capability invoker would hide shell interpretation, provider selection,
authority, resource identity, retry behavior, and provenance. Putting OS
execution in Core would instead make a concrete and rapidly varying feature
part of the microkernel.

Trusted-host execution is especially consequential. It runs with the ambient
authority of one exact host principal and may access files, networks,
credential stores, helper processes, or elevation mechanisms available to that
principal. A working directory and sanitized environment are not containment,
and cancellation cannot undo completed side effects or necessarily stop every
descendant.

The admission gate is met. A real provider and consumer force durable choices
over a new public contract, provider/resource binding, critical authority,
effect ordering, cancellation, and truthful trust claims. Engine-owned
execution, implicit shell commands, generic permission grants, and immutable
provider contracts are materially different alternatives.

## Decision

### Plugin-owned computer execution

branespace accepts the critical-risk capability family:

```text
computer.execute
```

Concrete computer-resource plugins own platform integration, resource
readiness, process creation, path and launcher behavior, stream collection,
provider-local cancellation, cleanup observations, remote or cloud lifecycle,
and private state. Core owns contract identity, exact operation binding,
policy, authority, effect ordering, durable metadata-only provenance, and
revocation mediation. Agentic-engine plugins own planning, command generation,
result interpretation, continuation, and termination.

No provider plugin may be imported by an agent engine, and no provider may be
selected by registry order, sole availability, request metadata, settings,
environment values, or provider code. Every operation binds one exact provider
and resource before provider work.

### Accepted semantic contracts

The inert source steward is:

```text
ai.branespace.core.computer_resources
```

It stewards two exact trusted-host packages under one capability family:

```text
POSIX contract       computer.execute.trusted_host.posix_argv.v1
POSIX semantics      computer.execute.semantics.trusted_host.posix_argv.v1
Windows contract     computer.execute.trusted_host.windows_create_process.v1
Windows semantics    computer.execute.semantics.trusted_host.windows_create_process.v1
shared request       computer.execute.request.trusted_host.v1
shared response      computer.execute.response.trusted_host.v1
Windows transport    computer.execute.windows_command_line.msvcrt.v1
```

The accepted ADR-117 digest vectors are literal:

```text
POSIX semantic       sha256:220bd9894b463504aee3f1c1ac9d1dfcf9d76ce7318cadc1921156bfa5c4c457
Windows semantic     sha256:05d87eb127300cf8baa1f75ccf274ec3d6b647aa1034e660d84fbb18647d15c7
shared request       sha256:d5a8f87863469cc40047d51c43f1e825213f9dee05199ac5a26d88c4ff1f3214
shared response      sha256:86243725169c7596633a212ce8bfb16c8e2d24862f0734bcf50b77b52bea4f2b
POSIX package        sha256:5f3e7cc852e6b57e0b670d3bb3b52aaac0d50364a1ef3c06c7618f07617c267c
Windows package      sha256:fe203dd7519ca4a26a861f6bfbe87d69a69d6a602e5afee5e232d135290d531b
```

They were reproduced by an independent standard-library-only implementation
of ADR-117 canonicalization and digest framing before acceptance. Any semantic
profile or schema change requires a new package digest and, when semantics are
not backward compatible, a new versioned identity.

The steward has no runtime entrypoint, provider, resource, route, permission,
process runner, or implementation monopoly. Providers declare exact ADR-117
compatibility references and ADR-118 runtime sidecars. An operation binding
must intersect the package, provider reference, runtime sidecar, activated
artifact revision, resource descriptor, policy, and authority in the current
operation scope. A source reference or sidecar alone is never conformance or
authority.

The POSIX contract is eligible only for providers that honestly implement
POSIX argv transport. macOS and Linux providers may share it only after
independent native conformance. Windows `CreateProcessW` receives a command
line rather than a POSIX argv vector, so it has a different semantic contract.
The Windows provider passes the absolute executable separately as
`lpApplicationName`, constructs one exact command line with the fixed
`computer.execute.windows_command_line.msvcrt.v1` algorithm, and claims only
that constructed string. It does not claim that every target executable parses
the same argv. Neither platform contract may masquerade as the other.

### Closed semantic request and response

The provider-visible request contains only:

```text
schema version
absolute executable path
bounded ordered arguments excluding argv[0]
absolute working directory
```

For POSIX, the provider sets `argv[0]` to the executable path and passes every
argument as one literal argv entry in order. Empty and whitespace-bearing
arguments are valid. There is no provider-selected command string or shell,
`PATH` lookup, `shell=True`, expansion, or `ENOEXEC` shell fallback. The OS may
apply its native executable-format semantics to the exact executable path,
including invoking the shebang interpreter declared by a script; that
interpreter is not selected or substituted by the provider. An agent that
intends a specific shell selects its exact advertised absolute executable and
passes the script as an ordinary argument.

Provider, plugin, contract, resource, platform, principal, trust,
containment, authority, risk, environment, stdin, network, privilege,
deadline, output, concurrency, secret, retry, routing, and cancellation fields
are forbidden from the request. Those facts come from the sealed host binding.
Secret-bearing arguments are outside these contracts.

The shared response is a bounded binary-safe execution observation. Paired
stdout and stderr observations preserve each stream's byte order and retain
the exact prefix starting at byte zero. They use canonical padded RFC 4648
base64, exact decoded byte counts, and an immutable 768 KiB retained-byte
ceiling per stream. `complete=true` proves EOF was observed and every byte
before EOF was retained. `complete=false` means EOF or full retention was not
established and makes no claim that an omitted suffix remains available.
`launch_failed` proves that the requested executable payload did not begin and
omits termination and streams. `completed` requires observed direct-process
termination and two complete streams. `cancelled` and `deadline_exceeded`
either prove that the requested executable payload did not begin and omit
termination and streams, or require observed direct-process termination and
both streams. `output_limit_exceeded` requires observed termination, both
streams, and at least one incomplete stream. POSIX termination is an exit code from 0
through 255 or a signal from 1 through 127; Windows termination is a DWORD
exit code and never a signal. Any other combination is invalid.

The response cannot author provider identity, trust, containment, authority,
cleanup guarantees, timing, or durable lifecycle state. The host measures
time around the provider interaction. Cross-field, canonical-base64,
byte-count, request-byte-bound, absolute-path, and platform-specific
termination validation supplements the structural ADR-117 closed JSON schema;
all such rules are committed into the package semantic profiles and the Core
domain validator.

Provider failure, invalid response, dispatch uncertainty, and terminal
readback uncertainty are host result states outside the successful provider
response. Once effect certainty is lost, the host returns `outcome_unknown`
and never retries automatically.

### Immutable resource descriptor and binding

Before disclosure or execution, the host seals one immutable computer-resource
descriptor revision. Its safe planning projection includes:

- target kind and exact supported platform family, release/build, and
  architecture;
- path and argument-transport semantics;
- exact advertised shell executable profiles and dialect identities;
- principal class and the `trusted_host` / `containment=none` trust claim;
- filesystem, network, persistence, stdin, PTY, streaming, and background
  affordances;
- bounded execution, output, command-line, and concurrency limits; and
- descriptor revision and host-derived digest.

Provider and plugin identities, activated manifest and artifact revisions,
policy, authority, and routing stay in the private host binding. An agent sees
only a semantic role alias, an immutable safe descriptor projection, and an
opaque operation-affine reference to an already-bound resource. The reference
is neither a bearer token nor a provider selector.

A change to safe planning facts—OS/platform facts, shell executable revision,
affordances, or advertised limits—rotates the safe descriptor revision. A
change to private principal, policy, selected provider, activated manifest or
runtime artifact, or another private binding fact rotates the binding or
mounted generation as applicable. Every such rotation invalidates stale
operation authority. No platform or provider may substitute for another after
binding.

The normative companion allocates the exact closed resource descriptor,
private binding, challenge, supervised-authority, operation, digest, presenter,
quarantine, and callback identities for the direct-supervised profile only. It
does not allocate Run-delegation state or dynamic-agent roles. No prose
category outside that companion may be claimed as a `v1` schema.

### Trusted-host claim

Both accepted contracts make no containment claim. The payload has the ambient
filesystem, network, IPC, device, process, credential, and elevation
opportunities of the bound principal. Effects and detached descendants may
outlive the provider call. The provider and host must not describe a working
directory, environment policy, process group, timeout, or best-effort cleanup
as a sandbox.

The initial local resources execute as the current user. Administrator or
elevated execution is a separate exact resource and authority contract; it is
never a Boolean request option or automatic fallback.

On Windows, the ordinary interactive UAC-filtered primary token qualifies when
both Core and the provider independently verify its medium integrity, limited
elevation type, deny-only Administrators membership and ordinary privileges.
The child inherits that same authority. An elevated token, impersonation,
or a service, batch or network logon cannot qualify through this path.
Each proposed PowerShell command still requires review of its exact contents.

Any future workspace-isolated contract has a different immutable semantic
identity and independent conformance gate. An unavailable isolated request
must fail closed and can never downgrade to trusted-host execution.

### Critical authority

Transport authentication, command admission, generic permission grants, and
provider selection do not authorize trusted-host execution. Every operation
requires exactly one host-selected authority form:

1. a short-lived, single-consumption supervised authorization over one exact
   displayed operation plan; or
2. one atomically reserved allowance from a finite, user-approved, revocable
   Run-bound delegation for one exact resource and policy.

The complete metadata scope is inspectable and binds the actor, origin,
provider, contract, runtime artifact, resource, principal, plan predicates,
limits, validity window, operation and concurrency budgets, and applicable Run
and engine role. Raw executable, argument, and cwd content remains transient;
the durable plan digest binds it without making it reconstructible. A digest
never replaces the scope record or acts as bearer authority. The engine cannot
create, widen, renew, rebind, or retain a delegation.

For the second authority form, Run-delegation revocation serializes with
admission. If revocation wins, no intent or provider work occurs. If admission
wins, the allowance remains consumed and revocation blocks later operations;
in-flight cancellation remains a separate operation-affine signal. The first
direct-supervised profile has no independently mutable authority-revocation
state; its challenge expires, is invalidated, or is consumed under the
normative companion's exact state machine. Uncertain dispatch never refunds
authority and never permits automatic retry.

### Effect ordering, cancellation, and durable facts

The host follows this order:

```text
exact binding and authority admission
-> atomic allowance reservation and metadata-only pre-effect intent
-> at most one exact provider launch attempt
-> bounded response validation
-> at most one metadata-only terminal fact when outcome is known
```

Intent failure prevents provider OS work. Core never retries an uncertain
effect. Dispatch, commit, or readback uncertainty remains `outcome_unknown`
and may leave an intent-only prefix. Provider execution occurs outside Core
database transactions.

Cancellation is valid only for the exact live operation. Providers report
what they attempted and observed for the direct process or provider-created
group. They cannot claim that every descendant stopped, every side effect was
undone, or the host became clean merely because cancellation returned.

Durable events, bindings, authority records, diagnostics, and traces contain
only bounded identity, policy, plan-digest, budget, timing, count, and outcome
metadata. Raw arguments, stdout, stderr, environment values, file contents,
credentials, provider exceptions, and reusable authority never enter Core
durable state.

### Direct surfaces and agent consumption

Computer execution is excluded from generic capability invocation and generic
HTTP capability invocation. Direct CLI and authenticated HTTP use dedicated
typed adapters over one transport-neutral computer-execution application
service. The HTTP bearer establishes only the local HTTP origin and authority
scope; it is not user consent or computer-execution authority. Duplicate
suppression is scoped to the exact origin, authority, binding, and request and
must never redispatch an uncertain effect.

The first accepted direct-supervised profile uses a durable one-use challenge,
an out-of-band `local.cli` controlling-terminal presenter, a token-keyed plan
commitment whose token and token hash are never persisted, and an
alias-collapsed durable physical-resource quarantine. Raw HTTP cannot assert
confirmation. The normative companion fixes the exact effect ordering,
identities, limits, CLI/HTTP commands, and dedicated provider-supervisor
registration gate.

This ADR does not add a computer role to either accepted ADR-116 profile. A
later computer-capable dynamic agent profile must seal a finite set of exact
resource bindings before Job creation and expose only typed, operation-scoped
callbacks. It cannot widen this execution contract, discover providers, or
receive a generic capability invoker.

### Artifacts and plugin trust

Stdout, stderr, a host path, and a generated file are execution observations,
not durable Branespace artifacts. Exact-byte artifact materialization requires
a separately accepted operation building on ADR-065. Execution authority does
not imply persistence authority.

In-process Python loading under ADR-016 is a trusted local-plugin mechanism,
not hostile-plugin containment. First-party providers may use it after exact
artifact and conformance gates. A marketplace for arbitrary community
execution providers additionally requires signing/trust policy and a killable
isolated plugin runtime; payload containment cannot substitute for containing
provider code.

## Alternatives Considered

- **Put execution in the agent engine.** Rejected because it couples every
  engine to platforms/providers and gives one plugin private resource
  authority.
- **Use one shell command string.** Rejected because shell selection, quoting,
  expansion, platform dialect, and injection become implicit.
- **Use a generic capability invoker and ordinary grant.** Rejected because
  critical resource scope, finite delegation, cancellation, and effect
  provenance are operation-specific.
- **Use one request-selected isolation mode.** Rejected because trust and
  containment claims must be immutable provider-contract facts and may never
  downgrade.
- **Treat every platform as POSIX argv.** Rejected because Windows process
  creation has materially different argument transport.
- **Make trusted-host and isolated execution conjunctive for the first product
  slice.** Rejected as a rollout gate. Trusted-host providers may ship first;
  isolated providers remain independently required wherever isolation is
  promised and never weaken their own gate.

## Consequences

Computer resources remain independently installable and usable by direct
surfaces, multiple future agent engines, and later remote/cloud providers
without private imports. Core gains stable identity, policy, authority, and
provenance boundaries without learning subprocess, shell, SSH, cloud, or
sandbox implementation behavior.

The first product path can prove honest current-user trusted-host execution on
macOS, Linux, and Windows through independently identified and natively gated
providers. Workspace isolation, administrator execution, remote allocation,
PTY/session support, secret injection, file capture, artifact materialization,
and dynamic agent orchestration remain independent contracts or later profiles
rather than flags added to these contracts.
