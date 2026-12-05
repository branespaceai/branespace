# Branespace Security Policy

## Supported versions

Report security issues affecting the current default branch or the latest stable
release. Check the [published releases](https://github.com/branespaceai/branespace/releases)
for versioned builds and the platforms covered by each release.

Support covers the Core and plugin revisions and environments identified in
the corresponding release. Older commits, mixed revisions and modified
bundles fall outside that scope. The project has no contractual security
response time.

## Reporting a vulnerability

Please report suspected vulnerabilities privately. On the repository’s
**Security → Advisories** page, select **Report a vulnerability**. If the
button is unavailable, contact the owner through your established private
project channel. Keep the report and its details private.

Maintainers enable and verify the reporting form when the repository becomes
public. [GitHub’s private reporting instructions](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/configure-vulnerability-reporting/configure-for-a-repository)

Include a minimal reproduction, the exact Core and plugin revisions involved,
the likely impact, and whether a model request, computer command, or other
external effect may already have occurred. Never include credentials, Bearer
tokens, launch handoffs, presenter-session keys, private Memory content, raw
computer output, or other sensitive user data.

## Current trust boundaries

- Hosted ID self-service enrollment requires verified email and Better Auth's
  credential/recovery flows. The deployment supplies its mail transport and
  sender; no mail token enters ordinary settings or logs. Consented verified
  email claims provide notification contacts only, never identity linking or
  reviewer grants. Mail-provider acceptance is not inbox-delivery proof, and
  uncertain sends are not automatically repeated.

- ADR-173/174/175 admit optional external identity, private managed Core access
  and replaceable storage as architecture. Each runtime path still needs its own
  conformance evidence before managed exposure; acceptance does not make current
  local routes safe for remote users. A fresh personal principal is local
  bookkeeping and requires no braneID registration or network access.

  Managed identity is verified for the configured issuer, subject, audience and
  purpose. It remains separate from local browser authority, resource ownership,
  capability grants and executor custody. Current principal/resource authority
  gates every bounded disclosure and dispatch, including cached streams. Prior
  release/dispatch authorization is not a promise that bytes/effects can be
  recalled after revocation. Finite identity/key freshness is explicit policy.

  Managed administrators do not implicitly read private conversations. Operators
  who control the service host, database, backups, signing keys or arbitrary
  trusted server plugins remain inside the infrastructure trust boundary. Personal
  plugin selection must not load code into the shared service. Ordinary runtime
  credentials cannot perform DDL. Separately provisioned maintenance authority
  must work independently of broken Core role tables or unavailable cohosted ID;
  its exclusion intersects ordinary transactions before general schema changes. A lease
  timeout alone authorizes neither takeover nor replay of uncertain work.

  Database connections verify TLS server identity using driver/system trust or an
  explicitly imported public CA. Personal setup may explicitly select TCP only
  to literal loopback (localhost is pinned to loopback); managed and network
  destinations cannot downgrade. This does not isolate hostile same-host processes.

  Startup storage packages are explicitly admitted trusted infrastructure, not
  sandboxed feature plugins. They may access the selected Core store only under
  their admitted contract. Secrets stay in independent vault custody; a failed
  provider never authorizes an empty SQLite fallback. Late execution evidence
  grants no new access and never silently rewrites `outcome_unknown` as success.

- Native database setup may delegate explicit renewal to its already-authorized tab.
  A separate memory-only credential lasts at most four hours from the original
  native launch, within the same process, home, generation, Origin and purpose.
  Renewal rotates both it and the fifteen-minute action credential; neither an
  expired action bearer nor a page URL suffices. No credential is persisted, and
  a lost renewal reply is never replayed. Continue setup clears passwords and
  reads current state without repeating an effect. Native close or transition to
  normal Core retires renewal authority. Same-user host and trusted-Shell limits
  still apply; this is no browser compromise or memory-confidentiality guarantee.

- ADR-172 admits local scheduled submissions from canonical occurrence claims.
  The replaceable calendar provider receives only a recurrence and UTC bound,
  without prompts, credentials or an execution callback. Saving a task delegates
  repeated submission to its captured Profile; every run retains normal model
  and effect permissions. Private, finite per-occurrence presentation custody
  can be claimed only by a currently authenticated Shell. It is not a browser
  binding or a general submission identity, is never persisted, cannot approve
  an action by itself, and expires on Core restart. Claims and uncertain effects
  are never automatically replayed after interruption.

- ADR-148 separates a finite configured Web action request budget from response
  validation. A provider-side action or cost ceiling cannot be guaranteed by
  that request. Fully completed, validated answers remain usable after an
  observed overrun, which is recorded with closed numeric diagnostics only.
  Completed response/answer, at least one completed native Web action, valid sources
  and transport bounds remain required. Known unsuccessful or unfinished action
  evidence may be discarded with content-free counts; its status is not rewritten
  or certified successful. Unknown statuses, incomplete envelopes and transport
  timeouts still fail. Neither overruns nor discarded actions authorize
  another request, automatic retry, wider grant or budget extension.

- ADR-171 admits separately authorized pre-execution routing to a finite set of
  exact saved executable Profiles. Router input contains current task/attachment
  metadata and host-issued placement handles. Canonical history is prepared for
  the classifier under independently reviewed `compact` or `recent` authority;
  recent mode trims locally before remote counting and never calls a summarizer.
  Artifact bytes, Memory and raw tool results are excluded from routing.
  Optional classifier inference requires its own exact recipient disclosure and
  model grant. A routing result grants no destination effect authority. Only a
  valid uncertain result may use the configured fallback; failed or uncertain
  dispatch never does. Durable reservations/decisions retain content-free
  provenance and idempotent acceptance, not automatic replay or a hidden Agent.
  Summary uncertainty fences classifier dispatch, fallback and retry, including
  concurrent cancellation. Content-free progress belongs to the routing attempt.
  One detached review may disclose and grant exact destination compaction scopes;
  identical grant identities/payloads deduplicate, collisions fail, and destination
  tool/computer authority is never inferred. Changed numerical policy invalidates
  preparation without widening unchanged retention or model-recipient consent.

- ADR-159 permits explicit local capture of prepared portable Agent requests for
  one exact Profile revision. Copies remain only in bounded, expiring process
  memory, independently of execution custody; clearing/disabling is synchronous
  and restart loses them. Capture failures do not change dispatch or settlement.
  Captured request text can contain private user content: this is not semantic
  secret redaction. Credentials, native wire payloads and artifact bytes are not
  capture inputs. Durable audit remains content-free; a prepared request does
  not prove transmission or success and supplies no effect/replay authority.
  Plugin-owned editable guidance retains settings/currentness and grant fences.

- ADR-165 skills are inert plugin resources. Exact activation binds declarations
  to staged bytes; each conversation Run retains its selected catalog revision.
  Resource reads are limited to declared files under one non-overlapping skill
  root, and workspace materialization executes nothing. Imported `allowed-tools`
  and instruction text grant no capability or credential authority. The engine
  frames skills as guidance for the sole current user goal. Model disclosure
  follows the selected model's authorization. Skill read receipts contain only
  identity, revision, path, digest, and size, with brane/Run provenance.

- ADR-081/133/146's 2026-10-25 onboarding amendment admits a separate
  provider-owned Ollama setup capability. Human review binds the Core host,
  runtime acquisition and exact selected models before effects. Registration,
  activation, catalogue reads and inference never install software or download
  models. Durable setup inspection does not replay an uncertain operation;
  cancellation does not claim rollback. Credentials remain scoped vault values,
  and setup completion grants no model or computer authority.

Branespace is currently a local-first, same-user, trusted-host system:

- ADR-170's R&D implementation connects explicitly paired remote channels to
  original function-tool Agent sessions and one-use tool/computer approvals.
  Disposable installed-plugin tests use a fake native helper; real Apple
  interoperability and release qualification remain unverified. The boundary
  binds one exact account/chat/participant to one fresh conversation and saved Agent Profile.
  Chat access, model/context authority, approval-detail disclosure and answer
  disclosure are distinct local authorizations. Remote decisions are expiring,
  single-use, exact-operation consent within existing grants; they cannot create
  grants or administrative authority. A fresh admitted task may refresh expired
  catalog readiness for the unchanged paired Profile under existing exact
  grants and live route custody. Missing or changed authority fails closed;
  no generic remote catalog command, uncertain retry or live-Run renewal is added.
  Restart, revocation and uncertain delivery
  invalidate outstanding decisions. A channel acknowledgement is not delivery,
  and uncertain effects are never automatically retried. iMessage self-chat
  trusts devices sharing the Apple Account, not an attested iPhone. The native
  helper remains trusted same-user code with macOS-granted access; no OS sandbox
  or reduced Full Disk Access scope is claimed.
- The R&D WhatsApp channel plugin uses Baileys, an unofficial WhatsApp client, in
  a pinned Node.js helper. Linking makes this Mac a linked device of one account;
  its keys grant account access and stay in a private 0700 per-user folder outside
  every Branespace home, not in settings, logs or snapshots. Node's permission
  model narrows the helper's file access but is not an OS sandbox. Self-chat
  authorizes every device linked to that account. Under ADR-170's 2026-09-28
  clarification, sends use the route's live listener session; without active
  receive custody nothing is sent, and there is no reconnect or retry.
- The R&D Slack channel plugin connects outbound through Socket Mode and the Slack
  Web API; no public listener exists. Its bot and app-level tokens are ordinary
  Core connection secrets: under ADR-170's 2026-09-28 amendment only its transport
  calls resolve them, per invocation, and setup calls receive none. Messages pass
  through Slack's cloud. The paired DM authorizes one exact workspace user; a
  service-announced refresh may replace the socket before it closes, but any other
  loss pauses the route. Replies escape Slack control markup and are never retried.
- The R&D Telegram channel plugin long-polls the Bot API outbound; no public
  listener or webhook exists. Its bot token is an ordinary Core connection secret
  resolved as for Slack. The Bot API carries it in the request path, so it is sent
  only over TLS to the fixed api.telegram.org host, without proxies or redirects,
  and never logged. Bot chats are Telegram cloud chats, not end-to-end encrypted.
  The paired chat authorizes one exact Telegram user. Only a failed read repeats,
  at most three times at the same unconfirmed position (ADR-170's 2026-09-28
  clarification); replies are plain text, refused over the limit, never retried.
- The R&D Signal channel plugin runs signal-cli, an unofficial client installed
  separately, as a linked device of one account. Linking lets it read that
  account's new messages and metadata; its keys and send log stay in a private
  0700 per-user folder outside every Branespace home, not in settings, logs or
  snapshots. It runs with a closed environment, `--trust-new-identities
  on-first-use` and downloads off, which is not an OS sandbox. Note to Self
  authorizes every device linked to the account. Under ADR-170's 2026-09-28
  clarification, sends use the route's live signal-cli session; without it nothing
  is sent, and there is no restart or retry. signal-cli's own internal network
  reconnects are invisible to the plugin; only its exit ends intake.
- The R&D Teams channel plugin receives Microsoft Bot Framework deliveries through
  a Dev Tunnel the operator runs, so anyone who learns the tunnel URL can reach its
  listener. Under ADR-170's 2026-09-28 amendment that listener binds 127.0.0.1 only
  while inspecting or listening, runs in a child process without Core authority or
  the client secret, and reads no request body before the token verifies: RS256
  against Microsoft's published keys, issuer, audience, validity, serviceUrl and
  channel endorsement. The client secret is an ordinary Core connection secret; its
  access token goes only to smba.trafficmanager.net. Replies are plain text, never
  retried, and a personal chat authorizes one exact Entra user.
- The R&D Google Chat channel plugin pulls a classic Chat app's events from a
  dedicated Cloud Pub/Sub subscription over outbound HTTPS; no public listener or
  tunnel exists. Its service-account JSON key is an ordinary Core connection
  secret resolved as for Slack; a running listener holds it until its route stops.
  A stdlib RS256 signer mints one token per scope; tokens go only to oauth2,
  pubsub and chat .googleapis.com, without proxies or redirects. Pub/Sub events
  carry no Google signature: inbound authenticity rests on topic publish IAM plus
  exact route matching, so anyone who can publish to the topic can forge task and
  control messages (/status, /cancel, /new) or a removal from the paired user, and
  anyone who can attach a subscription to the topic reads every inbound message.
  No one can approve without the code shown in the DM, but a topic reader also
  sees it in the user's reply, so topic publishers and subscribers must stay with
  the owner. Delivery is at least once and deduplicated, replies are never
  retried, and the DM authorizes one exact Workspace user.
- Core, the Web Shell, and installed plugins are trusted by the same local
  operator. Plugin workers run as the current operating-system user with
  `containment=none`; capability and approval checks are not an OS sandbox.
- ADR-159/160 accept architecture for opt-in finite Agent tools and OAuth;
  acceptance alone does not claim those features are implemented or qualified.
  A model-authored tool call needs the exact Profile binding, Agent and leaf
  grants, live provider/connection authority, and informed argument approval.
  MCP users may explicitly remember consent for future arguments to the exact
  tool and connection in a conversation or selected Profile. SDK execution-context
  typed tools with v2 bindings, no connection authentication and the exact execution
  authority leaf may remember consent only for the exact conversation and Profile.
  Future validated arguments may include writes. This consent is separate from
  ordinary grants, revocable, and invalidated by relevant binding or service changes;
  it does not lower registered risk or authorize replay of uncertain effects.
  The local Web Shell may also remember one reviewed tool during its original
  live request. Later arguments may exercise any effect that tool permits.
  An explicit connection-wide request review lists every selected MCP tool and
  its possible writes. A reviewed folder can also allow native listing and local
  file reads within its enforced boundary until the prompt finishes. Sending file
  contents to a model or editing them requires a separate decision.
  A separately approved computer command may repeat only with
  the identical command and working directory on the same computer and Run.
  Arbitrary remote MCP is critical unclassified-effect work. A possible
  unconfirmed tool effect remains `outcome_unknown` and is never replayed.
  An already accepted trusted Shell Send may start the original undelegated,
  unconstructed function-tool Run without a second outer prompt only when every
  computer and tool selection retains per-operation approval. This grants or
  remembers no effect consent. Memory/native roles keep their exact grants and
  custody; finite request sets, construction and direct initial endpoints retain
  their initial ceremony. Current bindings, presenters, deadlines and one-use
  launch/dispatch fences remain; an expired or uncertain attempt is never replayed.
  Job-specific tool-signing keys derive from the private parent presenter key;
  HTTP returns only public derivation metadata. A command bearer cannot fetch
  that signing key or substitute for argument consent.
- Explicit response filters use separately approved construction custody.
  Function-tool conversations retain their initial review. Ordinary sequential
  conversations capture the selected stack at acceptance, then require a one-use
  signed Web review of the prepared Run, turn, operators and destination before
  source dispatch. Send and saved response selections confer no operator-reveal authority;
  selected construction suppresses provider activity and raw previews. Filters
  receive final text after model and Memory processing; generated artifacts keep
  their own publication rules.
  Only gated text and content-free provenance become canonical conversation
  output. A required filter failure withholds text and preserves Run truth;
  restart or duplicate submission does not replay construction. This is not a
  sanitizer or a retroactive confidentiality guarantee.
- Bearer-authenticated MCP and OAuth typed resources join the credential-
  confidentiality TCB: the user and host policy must accept the exact recipient
  as trusted not to reflect the credential. Its returned content remains
  untrusted, prompt-injection-capable data. Fixed exact-token/reversible-wrapper
  scans of bounded raw and normalized responses are defense in depth, not a
  confidentiality guarantee against a malicious recipient or arbitrary encoding.
  Raw plus normalized response admission precedes every catalog/result custody,
  presentation, caller release, or model disclosure. Reflection blocks release
  and invalidates exact recipient acceptance without proving no external effect.
- Fixed activated first-party OAuth handlers are trusted with operation-affine
  protocol secrets through sealed contexts. Durable lifecycle, custody inventory,
  OS-vault bundle publication, and credential-use/writer fences remain host-owned.
  Two phase-specific approvals are required. Neither HTTP authority, browser
  renewal, token readiness, 401/403, nor transport loss supplies consent or
  permits reactive refresh, scope step-up, or replay. Unknown credential mutation
  before tool dispatch disables only that tool and requires reconciliation.
  A host-terminal catalog rejection releases ordinary credential use after
  context closure, permitting a later independently authorized refresh. It
  does not prove absence of a network request or external effect. Unfinished
  dispatch remains fenced without exact closure evidence. For OAuth MCP tools,
  a separate canonical receipt may prove that the actual synchronous provider
  call ended and its protected context was revoked, or that explicit local
  recovery proved its exact old owner quiescent and excluded further use.
  A closed flag during an active call, timeout or restart alone is insufficient.
  Such cleanup preserves the unknown external result and permits only later
  independently authorized work; it never resumes or replays the old operation.
  Credential reflection and unknown token mutation keep their separate fences.
- Reviewed public-client OAuth onboarding adds a fixed first-party capability
  before account sign-in. Signed reviews constrain public discovery and the
  exact registration recipient/callback/metadata. Dispatch is durable; a lost
  registration result remains uncertain without automatic replay. No client
  secret or registration-management token is retained by this public-client flow.
- Standard MCP OAuth discovery admits only the bounded public challenge and
  path/root/RFC 8414/OIDC sequence. Client metadata documents contain public app
  identity, not private callback traffic. The browser returns directly to the
  local listener; state, PKCE and exact issuer validation bind the attempt.
  Missing `iss` is accepted only when server metadata did not advertise support.
  Supplied issuers always match literally, including on error responses. New
  issuers, clients or scopes require explicit setup/consent; old journal decoding
  never admits an old runtime schema or renews an approval.
  When no scopes are named, the browser review explicitly delegates permission
  choice to the provider's consent page. The exact returned set binds the new
  credential generation. Named requests remain ceilings; refresh cannot expand
  or reduce the saved set, and account consent never authorizes MCP tool calls.
  An explicitly empty registration with no previous grants stays unnamed despite
  metadata or refresh opt-in. The reviewed scope-selection rule is recorded;
  historical approvals retain their original scope interpretation (ADR-160,
  2026-09-29). A mismatch requires fresh consent, never acceptance of a quarantined
  credential or automatic replay of its exchange.
- Under ADR-160's 2026-11-30 amendment, Core's OAuth HTTP readers and MCP Gateway
  0.1.8 validate every response header line and discard unused fields, including
  repeated cookies. Media and framing fields remain single-valued and folded lines
  are rejected. Core combines authentication challenges in their original order.
  The gateway scans all raw response bytes for credential reflection.
- The R&D HubSpot integration registers HubSpot's MCP server as a confidential
  OAuth client (`client_secret_post`). The client secret is an ordinary Core
  connection secret used only for token requests, and the plugin's metadata
  adapter admits only `https://mcp.hubspot.com`. HubSpot defines the tools; they
  remain unclassified external effects that need approval, and their arguments
  go to HubSpot.
- The supported HTTP node binds to loopback. Remote exposure, Core-managed TLS,
  and a hostile network boundary are not supported. ADR-170's signed push ingress
  for channel plugins is the one exception; see the Teams channel entry.
- ADR-162's accepted Windows distribution boundary requires native Authenticode,
  an owner-pinned signer and an authenticated manifest covering complete payload
  bytes before candidate execution. Staging/production signer policies stay
  separate; downloaded feeds cannot replace trust. Administrators/SYSTEM-owned
  application inputs require protected effective access, rejecting ordinary-user
  modification, substituted objects, unexpected reparse paths and named streams.
  Private instance/service readers keep their existing current-user custody.
  PowerShell and Chocolatey share one native installation owner outside the
  replaceable recipe directory, retaining normal-update settlement and recovery.
  This approved boundary requires native implementation evidence; it is not a
  claim of release readiness, SmartScreen reputation or hostile-host containment.
  The dedicated native registration-retirement entry admits only an ordinary
  account's unchanged active-to-retiring or retiring-to-absent record transition
  under the exact protected removal reservation. Its bounded common prefix binds
  removal purpose, operation, original inventory and canonical application; its
  digest must match the installer-held pending record. Normal update prefixes,
  another account, new registrations and changed selections are refused. The
  pending record remains held and ordinary inventory/startup operations stay
  blocked. This entry changes only public operational records; owner settlement,
  private startup removal and final application-file removal remain separate.
  The ordinary stopped-owner cleanup can now compose that entry with its exact
  private registration and Task Scheduler definition. It holds the protected
  removal reservation across both public transitions, native task removal and
  private operational-record removal. Missing proof prevents mutation; an
  uncertain shared write retains recovery state and cannot be retried implicitly.
  The ordinary account neither clears the hold nor removes application/data
  files. Running-owner retirement uses the existing settled supervisor exchange:
  private storage admission stays closed before stop, the exact protected removal
  reservation precedes dispatch, and each received listener pair is retained
  before acknowledgement. Verified native process exit precedes acquisition of
  private storage, runner and runtime locks and exact task cleanup. Cancellation
  releases admission before reopening Core intake; an uncertain stop retains the
  private journal and native hold without replay. Final application-file removal
  remains separate.
  The native removal participant uses its own fixed task action and account-scoped
  task name, with the same no-hard-termination lifetime as update participants.
  The installer sends only the removal prefix and that account's public records;
  private homes are resolved by their ordinary owner. Both native and Python
  boundaries validate purpose, application, operation and closed phase ordering.
  The exact full-request digest binds prepare/cancel/retire replies. A terminal
  acknowledgement requires private scope and child-process exit before exact
  temporary-task cleanup; unavailable or lost replies preserve that task and any
  native hold. This protocol does not remove application files or clear the hold.
  The all-account removal coordinator validates the full active inventory and
  prepares every owner before publishing the common reservation. Only then may
  it release public-record custody and ask each owner to retire. The accepted
  peer's wait-only process handle must report exit as well as exact temporary-task
  settlement. After every owner confirms, the installer releases its participant
  image readers, freezes a fresh empty inventory and claims exclusive native
  application custody. Any unready owner postpones before reservation; uncertainty
  after reservation retains the hold. Closing this scope deletes no application,
  database or physical file and cannot clear that hold.
  The native file-removal owner accepts a one-time transfer only after all those
  accounts have retired. Before deleting application files it retains the current
  trusted installer bytes and an exact owners-settled record in a separate
  administrator-only directory. A full metadata preflight refuses reparse paths,
  hardlinks, named streams, foreign/writable files and changed root identities.
  File deletion streams directory metadata without reading application contents;
  no private instance path is accepted. The retained helper's explicit finish
  command checks its own hash, the original root identity, exact pending intent
  and a fresh empty inventory while the application exists. The retained record
  also binds the empty registry directory and lock identities. After application
  removal, only those exact objects may be deleted; unknown records and replacement
  directories remain untouched. Interrupted registry cleanup may finish from its
  original partial state or verified absence under the same startup hold. Only
  verified application and registry absence archives the receipt, allowing a later
  fresh install without adopting an old inventory. Repeated completed repair
  observes both absences and the receipt, never deletes a new installation. This file-phase repair does not infer missing owner settlement or
  resolve an interruption before the owners-settled record was retained.
  The read-only Windows owner inspection entry derives the application from its
  own native image and the account from the current ordinary OS identity. Only
  an administrator-owned, verified local channel supplies the bounded public
  inventory. Private selections and native tasks are inspected under that user's
  account; the installer receives only an independently computed public-request
  digest or a fixed failure. A fixed bundled-Python command inherits only its
  pipes, application lease and native environment, with bounded output and a
  temporary process job for cleanup. This is not a Python sandbox or permission
  to inspect another user's data. Inspection admits no storage preflight, update,
  startup or registration mutation; installation orchestration remains separate.
  A separate installer-only native adapter can request that fixed inspection in
  an existing interactive login through Task Scheduler. Its fresh task is owned
  by Administrators, has only Administrators/SYSTEM access, requests limited
  execution, has no triggers/retries/password and is read back exactly before
  launch or cleanup. The owner channel independently refuses elevated peers.
  Windows accepting Run is not evidence of execution or update readiness. Only
  the verified account channel proves a peer; a verified public-request digest
  is still required to prove registration inspection. Missing login, altered
  task state or an uncertain OS result cannot authorize file replacement. The
  adapter never targets instance startup tasks; it can stop/remove only its own
  exact temporary read-only task. COM calls themselves have no hard deadline.
  The installer inspection coordinator derives its application from the held
  shared inventory, sends only the requested account's canonical active records,
  and accepts only their exact digest over that verified channel. Success also
  requires unchanged inventory and confirmed temporary-task cleanup. A missing
  peer yields an unavailable result, not evidence of a dormant or idle instance.
  Uncertain task creation or cleanup remains unsettled even after a valid reply.
  This read-only result does not authorize storage preparation or replacement.
  The separate internal candidate-preflight context supports the ordinary Windows
  account and a protected shared candidate. It checks the exact native startup
  definition and selected storage through the existing provider interfaces;
  private candidate paths, changed registrations, unsettled runtimes and prior
  update holds are refused. Candidate runtime/release admission remains required.
  The result is a live, private inspection context, not a transferable readiness
  receipt or permission to stop, admit storage or replace files. The native
  preflight coordinator consumes a live authenticated candidate and the held
  installed inventory, refuses overlapping application paths, and launches only
  that candidate's closed preflight entry. The additional request field is the
  installed application's canonical public path; no private home, command or
  database coordinate is supplied. The ordinary entry retains the installed
  namespace, checks its own identity and returns only the native-computed public
  request digest after private inspection. A single-use Python child derives
  private temporary storage from native account paths before selected-storage
  inspection. Candidate
  and inventory currentness plus exact task cleanup remain required. This
  read-only task's termination rule must not be reused for a mutating participant;
  the separate preparation entry uses a non-terminating child lifetime.
  The separate native update-task profile has no execution deadline, restart or
  trigger, disables Scheduler hard termination, and cannot use the read-only
  stop/cleanup entry. Its temporary name binds the update ID and canonical account
  SID digest so accounts can coexist in one transaction. Identity still requires
  the exact task principal and verified channel; a name grants no authority.
  Releasing installer handles never stops or removes it.
  Its cleanup entry requires the trusted coordinator to have received an exact
  authenticated terminal reply after private custody settles; task exit or a
  lost response is not confirmation. It waits for the unchanged task to become
  idle with no hidden running instances before removal, never calling Stop.
  Running, queued, changed or unconfirmed tasks remain registered. This adapter
  alone does not authorize an update. The closed ordinary update entry now
  supports preparation, cancellation before stop, and reserved settled stop:
  its request binds the full
  public inventory, authenticated candidate archive and compatibility digests,
  installed application and that account's active records. The account derives
  its own private paths, retains registration and selected-storage custody, and
  journals the attempt privately without replaying an existing request ID. The
  native bridge forwards only exact bounded status replies, never child text.
  Lost connections request cooperative pre-stop cancellation; no timeout kills
  the mutating child. Windows runtime and maintenance admission take a shared
  gate before their ordinary storage lock. After running instances prepare,
  their updater retains that gate exclusively, preventing an admission gap
  while the old runtime releases its process-owned lock and the updater acquires
  its own exclusive lock. The reservation grants no shutdown, database changes
  or application replacement. Cancellation releases admission before reopening
  Core intake; a failed claim retains admission until its owning scope closes.
  Windows child launch activates the retained exclusive loopback listener in the
  supervisor before inheritance; child-local listening metadata alone is not
  accepted as parent custody evidence after child exit.
  The installed Windows supervisor offers its Core/Shell listener copies only
  for the exact stopped generation/update/selection, once per attempt. Socket
  duplication targets the control pipe's OS-identified peer while retaining and
  rechecking that live process; caller-supplied PIDs are refused. The receiver
  retains storage admission, validates the bound response and exclusive loopback
  listeners, and checks the unchanged persisted Shell origin. Partial imports
  close their copies; lost offers never replay or release the originals. This
  phase neither retires the supervisor nor authorizes replacement or restart.
  The installer-only native reservation creates and flushes the protected exact
  pending request before old image exit, retaining the application namespace.
  Reservation itself grants no file replacement or owner shutdown. One later
  claim must acquire both entry-image write gates after ordinary settlement and
  revalidate the retained record. Failed or repeated claims cannot resume in
  place; partial gates remain until close, and the durable startup hold requires
  explicit repair.
  Closing or losing the controller never deletes that hold. Existing direct
  begin mode still refuses a busy image before publishing its pending request.
  A separate stopped-supervisor retirement exchange joins those existing
  boundaries. The supervisor derives its application from the launch spec and
  holds the exact administrator-owned reservation through an acknowledgement of
  both listener copies. It revalidates the reservation before permitting clean
  exit. The receiver retains and waits on the named pipe's verified OS process
  object; it never uses process killing or a new PID lookup as exit proof.
  Missing or invalid receipt preserves the old supervisor. An uncertain final
  reply cannot replay retirement; the receiver's copies and storage admission
  remain owned until explicit reconciliation/closure. Retirement alone grants
  no selected-storage admission, image-write custody, replacement or restart.
  The ordinary participant now connects these steps under that exact native
  reservation. It records stopping before dispatch, retains each listener receipt
  before acknowledgement, confirms supervisor exit, and acquires private storage,
  runner and runtime locks. Exact startup-task inspection must show no running
  instance; no Scheduler Stop is used. A stopped reply also requires unchanged
  registrations and storage selection, and keeps the received resources held.
  Missing reservation refuses stop before dispatch. Repeated stop and cancellation
  after dispatch are refused. Disconnect after stop retains the private journal
  and native hold; private resources close with the exiting participant, without
  reporting completion or reopening intake. A cancelled reply requires private
  contexts and the child process to settle before the installer may remove the
  unchanged idle task. The installer coordinator validates the complete frozen
  inventory before opening one participant per account, prepares all accounts,
  and checks their common candidate/inventory binding before reserving or stopping.
  All stopped acknowledgements precede the native image-write claim. An empty
  inventory is distinct from an unavailable account. Channel waits share one
  bounded budget; synchronous native calls are not preemptible. Reservation or
  stop uncertainty prevents an in-place retry or cancellation and retains the
  pending hold. Releasing the coordinator does not report completion.
  Native directory custody includes directory-read access: metadata-only handles
  do not enforce the intended delete-sharing exclusion. After the exact private
  stopped reply, the bridge releases the installed application directory handle
  before acknowledging stop, retaining its protected parent namespace. The native
  guard separately releases its application directory after the image-write claim.
  Extraction retains the same effective directory hold while its worker runs.
  These handles do not make a directory containing open files movable; publication
  must account for the retained entry-image handles explicitly.
  The installer prepares a second authenticated, inert candidate before private
  preparation/stop so the original candidate remains available to its ordinary
  update workers. The second tree receives a protected pending record before
  materialization and retained native image-write gates after verification.
  Before dispatching any owner stop, the coordinator flushes the existing
  operational journal's exact original directory and entry-file identities under
  the protected reservation. This read-only checkpoint permits no image write or
  move; the later image-write claim must match the recorded entries. A partial
  checkpoint retains the hold and cannot dispatch stop. Only the all-stopped
  coordinator may attempt publication, once. It appends attempted renames to that
  journal and reserves a pending name for the retained old tree before moving
  anything. Entry images move under their existing handles to
  a private exchange directory before directory relocation; destination objects
  are never overwritten. The previous tree is retained and the authenticated
  second tree occupies the installed path. Only new-image write gates are then
  released; installed and retained startup holds remain. Partial failure retains
  files, journal and reservations for explicit reconciliation, without automatic
  retry, reversal or a completion claim. The original candidate and public
  inventory stay held through this stage. Native file publication alone grants
  no database admission, registration change or restart.
  A separate post-publication request now delegates each inspected selected-storage
  scope to its ordinary-account participant. It requires the exact startup
  reservation, replacement release, unchanged private inventory and retained
  maintenance custody. The existing storage adapter interface preserves provider,
  destination, store and history; the administrator never opens the private database.
  Exact non-secret intents and an admission-attempt phase precede effects. Unknown
  or partial admission retains journals and startup holds without automatic replay
  or cancellation. The private Windows preparation v2 record retains the original
  release digest, storage artifact/revision delta and migration digest alongside
  registration evidence before disruption. Its shared reconstruction code admits
  only the recorded before/after selection and binding, preserving paths, database
  destination and identity. The explicit same-user package repair can now finish
  a stopped instance's private tail after native file completion. It reconstructs
  the original inventory, holds the exact protected receipt, verifies the selected
  release and settled storage, and binds the inspection to private/public progress.
  Apply obtains runtime, runner and storage custody before publishing any unfinished
  public record or private completion. An already committed publication is read
  back; database admission and file replacement are never repeated. A completed
  running instance is read back without starting it again. For an unfinished
  prior-running instance, explicit repair requires an idle exact task and fresh
  runner, runtime and exclusive storage custody. It binds new exclusive listeners
  at the saved Shell origin; a busy origin refuses repair instead of choosing a
  different port. Only then may it perform one verified continuation through the
  existing named-pipe handoff. Private records never recreate old process handles.
  The installer-only file-recovery routine can now reconcile a retained publication
  journal against the exact NTFS directory and entry-file identities. Only the two
  layouts adjacent to its last flushed attempt are admitted; the routine continues
  proven unfinished moves without overwriting destinations or clearing the startup
  hold. A previously archived file journal is read back before finishing its pending
  receipt. Changed objects, contradictory progress and concurrent custody refuse.
  Native fault checks cover this bounded file phase. Ordinary-account pending
  inspection now binds the original private request, inventory, storage delta and
  backup requirement to that exact protected reservation. During the gap between
  directory moves it reads the parent and reservation under native custody; an
  existing unsafe application never counts as absence. Parent identity and access
  checks remain stable across legitimate child moves. Normal startup/completion
  readers still require the application. This read-only inspection proves no
  exclusive runtime/storage custody or archive validity. The explicit installer
  `repair` entry now binds the original request and authenticated payload while
  using a fresh worker, native channel and temporary task. Every original account
  must acquire fresh runtime/storage custody and verify its retained required
  backup before the native file journal may continue. Before any recorded move,
  a complete native checkpoint can also admit explicit recovery of an incomplete
  required backup. The ordinary account holds and rechecks that checkpoint, the
  original roots and entry images, unchanged private selection/storage, an idle
  exact task and fresh runtime/storage custody. The existing backup recovery
  contract preserves uncertain capture evidence and uses a separately recorded
  destination when a new capture is needed. Missing, partial or advanced journals
  cannot authorize this path; once file moves begin, the retained required backup
  must already verify. Repair cannot cancel the original hold or replay stop.
  Storage continuation remains adapter-owned: an already admitted binding is read back; a pending admission
  requires canonical proof of an untouched prior state or committed completion.
  Only then do private selection, native file completion, public registration
  and previously-running service continuation use their existing ordered phases.
  Old uncertain tasks and retained outputs are not overwritten or removed by
  repair. Missing/contradictory file journals still refuse; a post-file-completion
  repair uses the separate private recovery route. The connected entry passes a
  disposable native stopped-instance rehearsal after interrupted file publication,
  including real SQLite admission, private/public completion and preservation of
  the earlier unconfirmed task. Release admission is substituted and the ordinary
  peer is launched manually on the hosted runner; this does not establish the full
  password-free running-instance installer repair. Post-completion recovery also
  passes native custody and real Core/Shell checks with substituted release
  admission and task dispatch. The Windows desktop exposes the existing inspected,
  confirmed repair action; ordinary Open/Start still cannot clear an update hold.
  The ordinary participant now composes required selected-adapter backups before
  file replacement and schema admission; code-only updates need no database archive.
  Missing recovery prerequisites still fail at preflight. This implementation has
  focused evidence, not a qualified Windows schema-changing lifecycle. A successful
  admission reply grants no registration change, restart or native completion. Only after
  every account confirms admission may the coordinator request private release
  selection publication. The ordinary participant retains its exact reservation
  and private locks, records the attempted phase, then uses the existing private
  registration journal and publication interface. Windows checks the unchanged
  native Task Scheduler definition; it never substitutes a POSIX startup file or
  republishes the task. A selected reply leaves public records and both private
  and native startup holds intact. Uncertain/partial selection cannot repeat,
  cancel or become completion. After every private selection confirms, native
  file completion rechecks the installed and retained entry objects, archives the
  replacement journal under the update ID, then renames the exact pending record
  to a protected completion receipt without overwrite. Readers that prevent
  renaming, changed entries and receipt collisions leave completion unavailable;
  uncertain completion never retries. The old application remains blocked, while
  private journals still block affected instance startup. Native file completion
  does not clear private journals or start instances. After file completion, the
  coordinator releases the frozen public inventory once. Each retained ordinary
  participant rechecks its original public subset, current private selection,
  selected-storage custody and exact protected completion receipt before its own
  public-record compare-and-swap. Foreign/missing receipts, changed records and
  uncertain replies cannot authorize retry or another participant's publication.
  A published reply still retains private startup exclusion. Stopped-instance
  completion requires the exact active public record, selected storage binding,
  unchanged idle startup task and live private custody before completing its
  journal. After every public publication, the coordinator may release the old
  and replacement entry-image gates once; uncertain release never repeats.
  The running-instance continuation starts only the original exact Scheduler task,
  once, using a separate private named-pipe endpoint with the same verified-peer
  boundary. It binds the original request, selected journal and protected file
  completion. The updater retains exclusive storage while the receiver reserves
  admission, then yields storage and its private runtime/runner locks. The receiver
  acquires its own locks before reopening admission and adopts copies of the exact
  retained listeners. Only supervisor readiness completes its private journal.
  Losing the observer after durable completion cannot stop or replay the new service;
  earlier uncertainty retains the incomplete journal. Final readiness refreshes
  its reply's I/O window only within the original operation deadline. The real
  two-account code-only update passed. A schema-changing update preserved its
  required backup, storage identity and origin, then completed through explicit
  readback after a missed final reply. A clean acknowledgement and the new
  interrupted continuation still need their corrected integrated rehearsals.
  Full simultaneous multi-account private execution remains unproven.
  The native installer payload verifier accepts inert inputs only from a protected
  shared staging tree. It binds native Authenticode and owner-pinned certificates
  to the exact signed catalog, closed manifest, release selection and complete
  archive/installer hashes. Retained read handles protect those bytes through use;
  an earlier verification observation does not authorize a reopened download path.
  Hashing streams the archive with bounded memory. The borrowed archive handle
  conveys no extraction, candidate execution, replacement or private-data authority.
  The first-install operation reserves an absent application before materializing
  any files, creates and freezes a fresh empty consumer inventory, and authenticates
  the candidate before archiving its initial reservation. Existing applications,
  inventories, pending attempts and completion receipts are never overwritten or
  adopted. Initial completion rejects an update/staging reservation. Failures
  retain files and pending or completion evidence for inspection without replay;
  interrupted materialization remains blocked from ordinary native startup.
  No candidate entrypoint, private database, user task or browser authority is
  opened or created. The native installer command derives its adjacent payload
  from its own image and consumes only explicit release coordinates, signer pins,
  application path and request ID. It composes those same native owners for first
  installation and normal update, with no arbitrary command or private database
  argument. It requests cooperative cancellation only before reservation; later
  uncertainty retains evidence without replay or forceful termination. The generated
  PowerShell bootstrap embeds owner-selected release coordinates and certificate
  pins. It streams HTTPS or supplied local inputs into a fresh protected Program
  Files workspace, refuses redirects and incomplete/oversized files, and retains
  verifier handles through native installer execution. The initial script remains
  a trust input; downloaded metadata cannot supply a command or signing policy.
  An observation deadline does not terminate or retry the native process. Only
  confirmed native completion permits cleanup of the bootstrap's acquisition
  files. Ancestor directory handles permit child writes while denying ancestor
  deletion/relocation, matching the native namespace owner; payload file handles
  still deny both writes and deletion. This permits native receipt publication
  when the application sits directly in Program Files.
  Explicit removal authenticates and holds the selected manifest, catalog
  and installer without acquiring the archive. Its observation is scoped to the
  installer and cannot authorize candidate installation or payload use. The
  bootstrap requires the full payload scope for install/update/repair and the
  installer scope for removal. The direct installer can read the original request
  ID from a recognized interrupted update. Repair requires that ID and the
  original pinned payload. For an earlier official x64 release, Windows must
  verify the timestamped signature of its original bootstrap under a currently
  allowed publisher. Only its literal release coordinates, size, hash and
  intersecting publisher pins are read. The native coordinator validates the
  reservation and file journal. When a user confirms both builds or supplies `-Resume`, a newer
  direct update can follow only after confirmed completion, a cleared reservation
  and a match with the original worker's distribution. It gets a new request ID.
  Chocolatey recipes
  embed these same pinned inputs and invoke
  the bootstrap for each lifecycle action; application files remain outside the
  package recipe directory. No before-modify script deletes the installed app.
  Generated-script checks pass against a real interrupted native publication with
  no consumers, including refusal of a different original request without changing
  its hold or application. Full running-instance bootstrap/Chocolatey repair remains
  integration work.
  Native certificate validation may use OS network retrieval and has no application
  hard deadline. A separate installer-only materializer consumes that held archive
  through a fixed embedded worker and the Windows framework ZIP reader. It creates
  only a fresh administrator-owned directory, rejects ambiguous/escaping names and
  special entries, streams file contents and checks the complete resulting tree.
  Existing destinations are never merged or overwritten. Child access is prepared
  with fresh protected descriptors; the native parent admits the root's shared
  read-only profile only after worker settlement and unchanged payload custody.
  A failed attempt retains its uncommitted root; it never retries into that root.
  The worker inherits only explicit handles and a native environment. Its process
  job may terminate only this new extraction worker, never a Core or update owner.
  This is data materialization, not a sandbox or candidate execution authorization.
  The native candidate owner admits only its own fresh materialization, never an
  existing caller-selected tree. It checks both Branespace entrypoint signatures
  against the payload's captured publisher policy, the selected compatibility hash
  and x64 executable headers. It retains the candidate namespace, entrypoints,
  interpreter image and compatibility record through use. Editing caller selection
  buffers cannot replace the captured policy. A live candidate conveys no private
  instance, storage-admission or file-replacement authority, and does not qualify
  the runtime or release. Complete Chocolatey and running-instance installation/
  update workflows remain integration work; these components are not release
  qualification.
- ADR-162's accepted application update discovery boundary admits explicit native
  checks of an installation-owner-configured HTTPS advisory index. The index
  supplies no commands, alternate origin, signer policy or installation ownership.
  Staging/production and private distributions remain separate; checking transmits
  no private instance/account/database information and grants no installation
  authority. Linux package preparation and archive inspection require any
  configured distribution to match the native APT/DEB or DNF/RPM owner,
  application release and package revision. Configuration is explicit and
  cannot replace different policy; it performs no acquisition or installation.
  Distribution-specific Linux packages also bind the locally observed distribution
  and release to the protected application, the advisory endpoint and the exact
  native package in that feed. Ubuntu and enterprise Linux packages at the same
  application version and architecture can require different native ABIs.
  APT/DNF hooks can additionally constrain an explicit transaction to a closed
  reviewed offer: manager, package name/version, authenticated package digest,
  staged compatibility-record digest and installed distribution-policy digest.
  A mismatch is refused before any private owner preparation; this constraint
  cannot authorize removal or a new installation. It neither supplies repository
  trust nor bypasses native authentication. The Linux desktop rechecks the exact
  proposal and launches the protected native command through Xterm and pkexec.
  The OS broker owns administrator authorization. No instance path, inherited
  application lease or credential environment reaches that command. Its closed
  arguments select fixed APT/DNF operations; it waits for the exact desktop
  process to leave, rechecks protected policy, refreshes signed metadata and
  delegates private-owner coordination to the installed native package hooks.
  It does not load application Python as root. The progress window retains the
  manager result, including refusal or uncertainty, without automatic replay.
  Dispatch confirmation is not installation completion. Real broker denial and
  approval, native manager updates and window behavior have focused disposable
  coverage. The combined ordinary-user desktop-to-running-Core/Shell update,
  subsequent login and data-preserving removal passed on Debian and Fedora.
  Advisory replies, confirmation, authorization outcome and application release
  admission were explicit fixture inputs; this is not release qualification.
  The macOS direct-install desktop uses the same authenticated native package
  bootstrap for a root-owned `/Applications/Branespace.app`. Its sealed resources
  supply the privileged program; the advisory index supplies none of that code.
  After ordinary-account acquisition it pins the candidate helper and image,
  rechecks the installed distribution, and dispatches the system AppleScript
  authorization broker with a cleared environment and closed inherited file
  descriptors. The broker owns credential entry. The desktop exits; the existing
  bootstrap captures and re-verifies the app/helper under root custody before
  native owner coordination. It rechecks the old distribution immediately before
  apply and never retries an uncertain operation. Success or explicit broker
  cancellation reopens the installed window; other outcomes show a closed notice.
  This path excludes Homebrew-owned and ordinary-user-owned shared applications.
  Local shell and AppleScript branch tests use explicit OS-authentication and
  native-effect substitutions; the complete privileged GUI path remains R&D and
  still requires a disposable integrated rehearsal.
  Windows protected distribution inputs additionally contain the
  owner's bounded certificate SHA-256 allowlist; the same configuration digest
  binds these pins to each proposal. Missing pins fail before network access,
  and changing them invalidates a previously observed proposal. Advisory data
  cannot add or replace this policy. Failed checks cannot report up-to-date status. Explicit Update binds
  the accepted version/revision/compatibility to the native authenticated candidate
  before service disruption, retaining normal-update custody and uncertainty.
  The Windows desktop dispatches only its protected installed updater through
  the native elevation broker. It rechecks the proposal before dispatch, carries
  no instance path, and clears inherited desktop startup hooks/credentials before
  Tk or worker startup. The updater additionally binds the exact reviewed manifest
  and candidate distribution policy before invoking the existing native installer.
  Launch confirmation is not installation completion; cancellation or uncertainty
  never implicitly retries. The desktop checks that the live installer is outside
  its own launcher job, including nested jobs. A limited broker handle can be
  compared with that job's process handles. An unrelated job does not prevent
  installation. A confirmed handoff releases the desktop even when a read-only
  status request is outstanding.
  A compromised index can omit releases or advertise stale signed releases; it
  provides no cryptographic freshness or rollback guarantee. Opening the app does
  not check automatically. Scheduled checks and unattended installation are outside
  this boundary, and the browser receives no new installation authority.
- The installed Chocolatey updater admits the exact reviewed signed recipe through
  its fixed bundled NuGet verifier before executing any recipe. The existing
  payload verifier and distribution-policy check precede manager dispatch. The
  local NTFS manager tree must remain administrator-controlled; no PATH discovery,
  ACL repair, dependencies or remembered package arguments are used. The recipe
  receives only two process-local payload/application paths and reauthenticates
  those inputs through the native bootstrap. Exact package inventory and installed
  distribution readback are required for success. A nonzero or uncertain manager
  outcome is retained without automatic replay. This is focused R&D, not evidence
  of a qualified running-instance Chocolatey release.
- The x64 graphical Setup selects the existing package owner from recognized
  release labels at the default installation path. A fresh installation uses
  direct delivery. The signed Setup binds the exact download bytes and publisher.
  The direct route checks the Windows signatures and invokes the native installer,
  which verifies its adjacent catalog and payload before applying any changes.
  The managed route verifies the signed recipe with the pinned NuGet verifier,
  runs the protected Chocolatey installation, and checks its inventory. Both
  routes check the final distribution label. Pending transactions are retained.
- Personal desktop login startup wraps the existing installed supervisor as the
  same OS user. Registration pins one prepared installation and exact release;
  automatic startup neither issues browser pairing nor initializes storage.
  Known failures and exhausted recovery stop for explicit attention. Registration,
  retry accounting and bounded status are private local operational files, never
  credentials or canonical domain truth. Removing the service retains user data.
  A completed supervisor stop clears only the outer crash-attempt history after
  child settlement. Abrupt process loss retains that history; startup/cleanup
  failures and exhausted child recovery still require explicit attention.
  Linux registration owns one empty, private per-unit `10-timeout-abort.conf`
  mask so Fedora's global abort-on-stop-timeout override cannot replace the
  unit's explicit terminate policy. It adds no command or setting and changes no
  global OS file. Exact native readback admits only that owned empty mask;
  other drop-ins, unsafe files and changed bytes remain refused. Unregistration
  removes the owned mask along with the stopped unit.
  Standalone re-registration binds old/new selections at unchanged paths and
  retains storage-checked review; it grants no file replacement or download trust.
  The accepted normal update boundary below coordinates these existing owners
  without requiring a separate routine Resume or storage-maintain command.
  A separate explicit native operation may replace a trusted local app for one
  registered personal instance. It binds inspected file bytes and registration,
  refuses shared registrations or unknown active consumers, verifies staging
  before settled shutdown, and holds runtime/startup custody through atomic
  exchange. The previous bundle and private intent/receipt remain available;
  interrupted exchange is inspected before continuing, never blindly repeated.
  Download trust, package-manager ownership, multi-instance updates and database
  rollback are outside that local replacement profile.
- The approved normal update boundary (ADR-162/175, 2026-10-16) binds the exact
  candidate, installation owner, affected consumers and previous running state.
  ADR-162's 2026-10-26 stock-Homebrew exception permits settled removal before
  full candidate inspection through an operation-bound native handoff. Private
  selections remain with their ordinary-account owner; temporary tickets alone
  grant no authority. Candidate authentication and exact storage admission still
  precede database mutation and restart. Old-package rollback callbacks cannot replay
  maintenance or revive a consumed/uncertain handoff. Known-safe restoration
  needs positive proof; otherwise the hold survives reboot for explicit native
  repair. This accepted boundary authorizes implementation, not a shipped cask.
  Same-user coordinators fence intake and prove work settlement; busy/unreachable
  consumers postpone before file mutation. Forceful shutdown is not readiness.
  The owning manager alone replaces package files. Native shared/exclusive custody
  and a protected pending record exclude starts through unpack, hook gaps and
  reboot. Only verified completion or explicit repair releases a failed hold.
  Minimal consumer records carry no credentials, private content or commands;
  privileged hooks do not load candidate Python to inspect private homes.
  The Linux native participant channel verifies its local root parent before
  loading ordinary-account Python. It accepts only bounded public update facts
  and fixed phase commands, binds replies to the complete request, and never
  repeats a phase after an uncertain reply. The UID handoff drops inherited
  installer descriptors as well as privileges; private exceptions stay private.
  The all-account native coordinator records the exact public request in a private
  root-owned journal before coordination. It prepares every account before any
  stop, retains the file hold through private admission, then confirms private
  completion separately from the public file receipt. An uncertain phase
  invalidates the live transaction and preserves its progress; retained records
  never authorize an automatic retry. The coordinator itself
  is a private native helper outside the replaced application, never root Python.
  Explicit native coordinator repair can rejoin that original request while its
  pending file hold remains. It locks the retained root journal and exact original
  public inventory, verifies both the staged and installed candidate bytes, and
  reacquires the exact pending guard before contacting any account. A restoration
  phase retains that custody while the installation owner restores partial files;
  private owners join only after the exact installed candidate verifies. The
  coordinator does not itself replace files. Each root-peer-verified
  ordinary-account participant validates
  its retained private plan and acquires actual runtime/storage custody. Existing
  canonical database receipts distinguish known uncommitted code-only admission
  from committed admission needing publication; unavailable proof retains the
  hold without replay. File completion still follows all private publications.
  The native RPM staging adapter copies the manager-selected package into a new
  protected workspace, checks its complete digest and exact package identity,
  and uses RPM's native reader to verify and extract the application without
  executing package scripts. It rejects unrelated paths, hard links, privileged
  modes and escaping links; failed staging remains private. The caller must
  authenticate that digest through the package manager's configured trust.
  This adapter alone grants no repository, release or ordinary-user execution
  authority. The R&D DNF5 integration is now an RPM-owned native library loaded
  through fixed installed configuration. It requires a signed configured
  repository, package signatures and the selected whole-package digest before
  staging; ordinary-user release admission remains with the native coordinator.
  It retains that coordinator through RPM replacement and verifies the installed
  RPM identity, application and both fixed integration files before completion.
  Because DNF also invokes its post hook after RPM failure, completion requires
  one fresh successful native history record with the exact transaction packages
  and actions. The ordinary native DNF transaction lock spans both callbacks;
  disabled or unprotected history is refused before contacting instance owners.
  Failed or uncertain work preserves the holds. An explicit DNF retry or reinstall
  can recover the original unfinished update: its closed pending record identifies
  the retained candidate, and its captured whole RPM must match the package now
  authenticated by the signed repository. Restoration keeps the original journal,
  inventory and native hold through RPM replacement, without repeating private
  prepare/stop. Changed or unavailable evidence refuses replacement. If native
  file completion already occurred, DNF directs unfinished owners to the existing
  private desktop repair instead of suggesting an inapplicable reinstall. Healthy
  reinstall uses a new update identity and the same owner settlement and native
  holds, even when the release bytes are unchanged. Downgrade remains refused.
  DNF removal first starts a root-peer-verified ordinary-account participant for
  each registered UID. All accounts prepare before any retirement. Each retains
  its private registration/operator custody, fences live intake and proves native
  work settlement; stopped consumers require native stopped-state and runtime-lock
  proof. No signal substitutes for settlement. The parent releases its public
  inventory lease before ordinary-account registration CAS, avoiding a lock cycle.
  Each owner retires its exact startup definitions and records while preserving
  its database and physical files. Lost replies are not replayed, and partial
  retirement retains its private progress and public retirement records.
  DNF's terminal removal phase then requires a fresh empty frozen consumer registry
  and exclusive native executable leases before RPM can remove files. New or
  unsettled consumers postpone; the earlier scan never authorizes deletion.
  A distinct removal intent binds the manager,
  installed package coordinates and inventory. Its durable startup hold survives
  a failed transaction; an explicit retry may resume only that exact removal.
  Completion additionally requires fresh successful native DNF history, absence
  from the RPM database, absent fixed integration files and absent application,
  while retaining the unchanged empty inventory. Unrecognized remaining files
  are not deleted to force completion. Root never opens private homes. If RPM
  removed the hook but completion is uncertain, its hold remains for explicit
  repair; ordinary reinstall is not asserted to recover that state. Automatic
  recovery of a partially retired account is not implemented by this removal
  path. A lost final owner acknowledgement with an actually empty registry still
  fails that attempt; only a new explicit removal may use fresh empty-inventory
  proof. For interrupted private startup retirement, the affected ordinary account
  can use the existing desktop action, Finish disabling background startup. It
  rechecks the exact selection and stopped native definition, finishes private and
  public registration removal, and preserves instance data. This also handles a
  removed unit file with an unconfirmed native reload. A later explicit package
  removal must still acquire fresh empty-inventory and file custody; the desktop
  action grants no package-file replacement or removal authority.
  The R&D RPM builder includes the hook and native loader dependencies derived
  from its exact ELF bytes. Independent package inspection pins the hook digest
  and verifies those dependencies without loading the library. Its postinstall
  script initializes the consumer registry only on first install; the update
  coordinator owns existing registrations. Disposable installed-hook tests do not
  qualify releases, other DNF versions or running services.
  On `centos/10` for arm64 and x86_64 and `rhel/10.3` for x86_64, the
  protected production DNF4 route uses the separately signed `branespace-dnf4-transaction` RPM, pinned to the
  application's version, release and architecture. Its distro Python module,
  checked-hash interpreter caches and native library are fixed package files.
  The adapter checks the host distribution and architecture against the
  installed selection and the selected, signed update candidate before the
  existing native coordinator contacts ordinary accounts. DNF4 releases its writer lock and
  unloads erased plugins before its post-transaction callback. The helper
  therefore survives application removal and must reacquire DNF and RPM
  custody, verify the exact successful native history, current RPM generation
  and installed file identities before releasing a hold. Failed, changed or
  unavailable evidence leaves explicit recovery in control. Optional later
  helper removal requires fresh absence of the application and its command
  and desktop entry, settled native journals and an empty consumer inventory.
  If native removal left a recovery intent, its protected completion receipt
  must match. This helper never opens a private home or starts a service.
  The internal APT bridge retains the same native coordinator and ordinary-user
  custody between separate pre-install and success-only post-invoke hooks. It binds the
  original apt/apt-get process with a pidfd, verifies the bounded native hook
  ancestry (including APT's post-hook fork), and accepts completion only from
  that manager's root hook through a private local socket. It drops inherited
  installer descriptors and retains no independent daemon service. Read-only
  hold observations keep the existing owner sessions alive during replacement;
  failed observations invalidate the live transaction without replay. Manager
  exit or a missing hook closes temporary participants while preserving pending
  recovery state. A read-only socket observation identifies whether a post-hook
  belongs to that live manager; it grants no completion to unrelated APT work.
  The separate installed hook now composes authentication, inert staging, this
  bridge and native dpkg readback. The bridge alone grants none of that authority.
  The separate native DEB stager now captures exact package bytes and coordinates
  in a protected workspace without executing maintainer scripts. It uses
  libarchive's streaming AR/tar readers, including full ustar paths, and APT's
  control-record reader. It rejects unsupported formats, unrelated paths,
  duplicate entries, hard links, escaping links and privileged modes. The optional
  native hook and its fixed APT configuration must appear together. Archive
  preparation binds the native distribution and release to the control record
  and signed package index. The hook records its build target and checks that
  same distribution and release before staging an update. Package inspection
  also checks the hook's native APT loader dependency for that target.
  Staging is inert and grants no trust by itself. Its separate APT authentication
  component uses the manager's effective v3 hook configuration and exact selected
  coordinates. Cache records only locate inputs: the component captures scoped
  owner-protected keys and InRelease, invokes APT's native signature verifier,
  checks signed and native expiry, and binds the index hash and exact package
  record to the complete DEB digest. Global keys, implicit trust and disabled
  verification are refused. The original DEB pathname also remains protected by
  the installation owner because dpkg later reopens it. Effective configuration
  may contain credentials and is never logged or retained. This component does
  not refresh repositories or turn a required refresh failure into success.
  Actual pre-hook tests authenticate and stage before dpkg, including a native
  repository download. The package-owned native hook now requires ordinary
  current-root APT/dpkg operation, then holds all registered owners through the
  existing coordinator. Before completion it verifies the exact installed dpkg
  name/version/architecture/configured status and the retained hook/configuration
  bytes. Completion is wired only to `APT::Install::Post-Invoke-Success`:
  dpkg's unconditional post hook also runs on failure, when an old installation
  could still match identical reinstall bytes. Root does not inspect private homes
  or execute candidate Python.
  Explicit retry/reinstall authenticates the incoming DEB again and requires the
  original retained package and application digests. It restores the original
  pending update rather than repeating private preparation. Because bridge cleanup
  after manager exit is asynchronous, restoration first waits on that actual
  root peer's pidfd; it sends no phase command or signal. After exclusive native
  restoration, only a same-inode, root-owned, unserved stale socket can be removed.
  Failed or uncertain transactions retain their holds. Healthy reinstall uses a
  new update identity while retaining the exact private selections and shared
  release registrations. It still settles every owner and holds package files
  throughout replacement. APT removal uses the same ordinary-account retirement
  and fresh empty-inventory/native file guard as DNF. Before contacting private
  owners, the bridge retains its native callback executable in a fixed root-private
  directory under `/usr/libexec/<package>-apt-retirement`; dpkg will remove the
  installed hook. Executability is checked before private owner retirement. The
  transient socket stays under `/run`, which may be mounted `noexec`. The success
  callback prefers the installed update hook while it exists, so a leftover removal callback
  cannot hide update completion. After removal it uses the retained callback,
  admitted only by the original live APT manager. Completion requires native dpkg
  absence or the exact removed package's configuration-only state, absent fixed
  integration and application files, and the unchanged empty inventory. Native
  status readback requires a protected unchanged dpkg database; query failure is
  never interpreted as package absence. The bridge removes only its own unchanged
  callback and never deletes unrecognized application files. Failed removal keeps
  the exact durable intent for an explicit matching retry. Interrupted private
  retirement uses that same explicit ordinary-account desktop action; both package
  managers provide its guidance. Automatic cross-account repair, downgrade and
  repair of partially installed or damaged packages remain separate work.
  For interrupted terminal removal, both managers first retain the native command
  outside the application, in a fixed root-private directory under
  `/var/lib/<package>/package-removal-recovery`, and persist the exact content-free
  removal intent. An administrator can explicitly invoke that retained command
  with `--branespace-finish-package-removal` after the application and hook are gone.
  It does not load Python, inspect instance homes, replay package operations or
  delete remaining files. It requires the exact pending intent, the original empty
  consumer inventory, and current native package absence (or dpkg's exact removed
  configuration-only state) with absent integration/application files. It retains
  APT/dpkg frontend/backend transaction locks or modern RPM's existing transaction
  lock through verification and completion, blocking a concurrent reinstall.
  Native database absence, query failure, busy locks or changed records preserve
  the hold; they never count as package absence. The RPM readback requires the
  existing supported SQLite rpmdb. Its `--nosignature` option applies only to the
  installed-database query, avoiding RPM 6.0's key-import write-lock side effect;
  package acquisition and signature requirements are unchanged. Success uses the
  existing immutable native completion receipt before clearing the exact hold.
  One private helper and intent remain available across reboot and are replaced
  only by a later explicit removal with no pending transaction. This is native
  package custody, not a second instance datastore or a background service.
  The R&D DEB builder installs both fixed integration files, derives native
  dependencies with dpkg-shlibdeps, and initializes the registry only on first
  install. Independent inspection pins the hook digest, checks its ELF architecture,
  derives its dependencies without executing it and verifies exact control metadata.
  The signed repository index preserves those inspected dependencies. Disposable
  tests do not qualify other APT versions, running services or release artifacts.
  Linux's native package file guard publishes completion as a root-owned,
  read-only receipt containing only the bound public application/update
  coordinates and digests. An ordinary instance owner can verify that exact
  receipt and installed bytes, but cannot begin, resume or complete the package
  guard. A pending marker invalidates completion readback. This file-custody
  proof grants no database, private-registration or service-restart authority.
  A same-user package completion also binds the original full public inventory
  and its exact private subset, admitted storage, and selected private journal.
  After native file completion it advances only that owner's release digest
  through the existing native compare-and-swap. Unknown or partial publication
  retains the private hold; an exact already-committed publication is only read back.
  Native service continuation requires the advanced public registration before
  it may report the private update complete.
  Explicit same-user repair can now finish that private tail after an exact native
  completion receipt. Each participant retains the original bounded public
  inventory privately; repair revalidates its digest, original private subset,
  installed release, helper bytes, admitted storage and per-instance journals.
  Inspection and application are bound by an exact review digest. Already-completed
  instances are read back; unfinished stopped instances stay stopped. A previously
  running instance still requires its original retained or recoverable native
  holder, never a reconstructed PID or lock. Repair cannot repeat storage
  maintenance, replace package files, clear a root pending hold or complete the
  root coordinator journal. Earlier interrupted phases require separate recovery.
  The Linux desktop exposes this bounded repair without giving ordinary Open,
  storage review or background-startup controls authority to clear its hold.
  Exact compatible admission for the selected provider/store is delegated by
  the update action, using existing exclusion and canonical receipts after known
  forward-maintenance and backup/recovery prerequisites. Other maintenance,
  incompatible changes and uncertain outcomes require guided recovery; no replay,
  fallback database or schema downgrade is authorized. Restart only previously
  running instances, preserving origins, bindings and data. Uninstall retires
  startup registrations before application removal and keeps private data.
  This approved implementation boundary is not evidence of a qualified updater.
  Successful native Personal setup or Open records the selected workspace for
  future, explicitly authorized installation updates under the same OS user.
  Update participation alone cannot create a login job or start a stopped Core.
  A shared installer receives only the ordinary participant's protected coordinates.
- The approved Windows native-control boundary requires local-only named pipes with protected
  explicit current-user DACLs, remote-client rejection and first-instance exclusion.
  Each endpoint verifies its connected peer before authority-bearing data; clients
  confer no impersonation authority. Pipe names and caller-supplied PIDs are not
  credentials. A busy pipe may wait only before connection, within the original
  deadline, using the native availability wait. Descriptor/peer rejection and
  any already-dispatched request never enter that connection retry.
  Closed operations and bounded frames/I/O require cancellation and
  handle cleanup; an uncertain mutation is never automatically retried. Failure
  grants no HTTP fallback, broader ACL, elevation or new pairing/service authority.
  Same-user native compromise and host administrators retain the existing exclusions.
- Shared application inputs on macOS/Linux may belong to the current user or
  root and be publicly readable; they must not be group/world writable. Dedicated
  application readers reject foreign owners, indirect paths and special files.
  On macOS the standard `/Applications` ancestor may retain its OS-default
  `root:admin` group-write mode. This admits the existing host-administrator
  boundary, never group/world-writable application files or directories inside
  the bundle. Other non-sticky writable ancestors remain refused by the reader.
  The native macOS command can publish the same minimal, UID-owned package
  consumer records as Linux before loading Python. Native package initialization
  remains root-only. Read-only package inspection drops permanently to the
  registered OS account before opening private registrations. It clears inherited
  descriptors and environment, derives the home from native account metadata,
  and returns only a digest of the public request. The macOS parent refuses a
  multithreaded fork and bounds child observation/cleanup. Read-only macOS
  candidate preflight retains both native application leases and the public
  inventory, fingerprints root-owned candidate bytes before and after inspection,
  and checks release/runtime, private registrations and selected storage under
  the ordinary UID. Archive authentication remains the installer's responsibility.
  Neither inspection grants shutdown, storage maintenance or package replacement
  authority. The R&D macOS update/repair transport now also runs each participant
  under its ordinary UID. Before Python loads, its fixed native CLI entry requires
  one Unix stream endpoint on stdin/stdout and a root peer whose kernel-reported
  PID is its actual parent; the Python entry independently checks that same peer.
  The native parent rejects multithreaded coordination, clears inherited authority
  in the child, and retains candidate leases and the public request binding. Only
  the participant opens private registrations and selected storage. Package file
  holds and completion remain root-owned; an ordinary account can only observe an
  exact completed, root-owned read-only receipt. Package reinstall may bind equal
  old/new release digests; a direct exchange still requires distinct digests.
  The macOS native launcher also exposes the shared transaction coordinator only
  through a private root-owned helper outside both application trees. It retains
  the exact public inventory and installer request across prepare, stop, publish
  and completion. Its journal reuses the already-validated parent descriptor;
  Darwin journal writes request a device flush after atomic publication. Explicit
  repair can rejoin only that retained request and pending replacement hold.
  With intact old files, repair reconciles every private backup before returning
  file-replacement custody. A completed archive needs its independent retained
  receipt and fresh verification; a missing archive directory proves capture never
  began. Explicit pre-replacement repair may record a separate capture identity
  when the current output has no retained completion proof. It rechecks the original
  database/schema under exclusive custody, preserves every prior identity and path,
  and attempts one new selected-adapter capture. An error does not start another
  attempt; no earlier unknown outcome becomes success or failure. Malformed proof,
  changed custody and a damaged retained archive still refuse recovery. Normal
  startup and repeated backup commands cannot select this repair path. Equal-byte
  reinstalls use each participant's actual stopped/backed-up state. No backup
  acknowledgement grants restoration, database downgrade or uncertain-effect replay.
  Registration retirement uses the same native peer checks and prepares every
  owner before any retirement. After work settlement and retained runtime custody,
  launchd unloads the exact saved job before its definition is removed; systemd
  retains its stopped-state, disable and reload checks. An unverified native stop
  prevents that account's registration removal; instance data is retained. The
  native retirement helper returns only the registration outcome: an installer
  must still freeze a fresh empty inventory under its file-removal guard. The
  retirement command itself never deletes application or instance files. The
  separate macOS native removal entry retains a root-private recovery helper and
  exact removal record outside the app, then requires that empty inventory and
  exclusive file custody before deleting only the admitted application tree.
  The tree walk rejects foreign-owned, writable, special, hardlinked or mounted
  inputs; it does not follow symlinks into private data. An interrupted deletion
  retains its pending hold. Explicit completion checks application absence and
  the unchanged inventory; it never deletes remaining files or claims that
  Homebrew has removed its separate receipt. Recovery-record publication precedes
  a new durable hold, so failure to retain repair coordinates cannot strand a new
  hold. Only root's package helper admits the standard root:admin `/Applications`
  ancestor; ordinary update helpers retain their existing checks.
  The installer-side native manager connection also builds for macOS, selecting
  the Homebrew owner protocol and bundle CLI path. It checks root and
  single-threaded authority again immediately before creating its coordinator
  channel, retains close-on-exec sockets, and uses Darwin metadata/flush calls.
  This connection does not authenticate a download or replace application files.
  The separate R&D macOS replacement entry consumes an already authenticated,
  root-owned candidate for the Homebrew owner protocol. Before asking owners to
  stop, it requires separate installed/staging trees on the same filesystem,
  copies into a new sibling, preserves extended attributes including quarantine,
  and verifies and flushes the copy. Writable, ACL-bearing, privileged, hardlinked
  and unsupported entries are refused. After all-owner exclusion, native atomic
  exchange retains the previous bundle and leaves the original candidate intact.
  Explicit repair inspects the exact old/new tree pair before deciding whether
  exchange is still necessary; it never reverses an observed exchange or clears
  an unproven pending hold. A separate native staging entry now checks an already
  captured root-owned app against the installer's explicit team, release/build,
  architecture, OS interval and compatibility-record pins. It requires intact
  Developer ID code/resources and a fresh Gatekeeper verdict naming notarization,
  copies only into a new protected candidate coordinate, then verifies the copy
  again. System verifiers have a clean environment, closed inherited descriptors,
  bounded output/waits and owned-child cleanup; candidate code is never executed
  by staging. A separate native image entry captures a caller-supplied local DMG
  into a new protected file, using streaming size/digest verification and source
  identity checks before parsing the image. It flushes the captured bytes, then
  requires the pinned Developer ID image identity and Gatekeeper notarization,
  and verifies the retained bytes again. Existing outputs, links, special files,
  writable/ACL-bearing output parents and changed inputs are refused. Failed or
  uncertain captures remain private and are not silently reused or removed.
  A separate native image-preparation entry reauthenticates those exact bytes,
  mounts at a new protected coordinate read-only with on-disk owners ignored,
  and checks the typed OS mount result plus the actual mount flags/device/owner.
  It verifies the selected app before and after copying, then confirms detachment
  before returning the candidate digest. It never force-detaches; a failed or
  unconfirmed attach/detach retains its coordinate for inspection. App validation
  or copying failure detaches only a still-confirmed exact mount. Image capture
  itself does not mount or execute anything. Ordinary-account capture, real
  read-only copy/detach, signed-but-unnotarized refusal and a real notarized fixture
  through capture/preparation have passed. The fixture's wrong application pin
  was rejected with no candidate and a confirmed detach; existing candidates
  cannot be reused. Downloading and installer elevation remain to be composed;
  privileged image preparation and offline acceptance have not been rehearsed.
  A native first-install entry consumes that retained candidate, requires an
  absent application and no retained registration/update/removal state, and
  prepares the full replacement before initializing an empty consumer inventory.
  With the inventory frozen, exclusive native publication makes the complete app
  visible without overwriting any existing entry. An uncertain publication is
  never reversed or automatically retried. This entry neither loads candidate
  Python nor creates an instance, database, browser binding or startup entry;
  interrupted initial installation and reinstall after removal still require
  inspection rather than treating an absent app as proof of a new installation.
  Ordinary-account file, verification-policy and refusal checks have run.
  Privileged first-install, replacement, cancellation and explicit repair now pass
  the 15 disposable root-to-user lifecycle checks on both macOS arm64 and x86_64.
  Those fixtures use synthetic application admission; they do not qualify a signed
  release or establish Homebrew upgrade behavior. Full retirement/removal and
  release-receipt rehearsals remain separate.
  The stock Homebrew handoff uses only supported declarative temp hooks. A
  root-owned reference inside that operation's private temp directory is bound
  to the directory's identity, canonical-path digest and initiating ordinary
  parent's OS PID/start identity. A retained reference alone cannot authorize
  another command or revive an uninstalled service. Protected native records
  contain public consumer coordinates; exact home selections stay in private
  account journals. The first candidate is retained before private inspection
  or maintenance. An old rollback hook can only acknowledge an already-proven
  old-release restoration; it cannot initiate one. Restoration verifies each
  old database with the old runtime and preserves the first candidate binding.
  Private startup fences survive registration removal and file completion until
  the exact account's restoration is ready. Existing storage admission, backup
  and canonical-receipt repair own all database behavior. The retained native
  Finish update command works outside the removed application. Source and
  focused checks do not qualify a privileged, signed Homebrew deployment.
  Private instance/service readers keep current-user custody. Reading the inert
  plugin catalogue grants no installation, activation or permission. Exact
  interpreter, release, compatibility and storage checks remain; root ownership
  grants no download trust, release qualification or in-app package replacement.
- The approved macOS application acquisition profile authenticates the selected
  release before running candidate code: exact bytes/coordinates, the pinned
  Apple Developer ID team and application, code/resource integrity and Gatekeeper
  acceptance. HTTPS and the bootstrap script are initial trust inputs; same-source
  checksums do not protect against replacement of the script. No verification
  failure may disable platform checks or fall back to an unsigned candidate.
  Application signing/storage remain separate from plugin Registry authority.
  Acquisition grants no installation ownership, pairing, service or migration
  authority and promises no automatic channel freshness or rollback prevention.
  Developer ID signing, notarization and public delivery remain unqualified.
- Linux application acquisition uses owner-controlled OpenPGP signing separate
  from Cloudflare and plugin Registry signing. Staging and production pin distinct
  keys and feeds; disposable keys cannot authorize production. The HTTPS bootstrap
  is initial trust and pins the channel fingerprint before native installation of
  an explicit version. APT uses repository-scoped Signed-By, signed expiry and
  native hash/signature checks; DNF requires metadata and package signatures.
  Failed refresh stops acquisition without stale-cache success or disabled checks.
  Repository eligibility is limited to Branespace names; immutable packages and
  indexes precede their signed catalog. Workers receive no signing keys. Native
  managers own files/dependencies, without granting instance, database, startup,
  pairing, maintenance or plugin authority. Initial-bootstrap/signer compromise
  and rollback prevention remain outside this profile. Qualification is separate.
- New versioned Shell release records bind closed OS/ABI support profiles to
  exact artifact bytes. Qualification-host observations do not widen support;
  legacy records retain exact-host admission. Unknown fields, unsupported CPU,
  OS, libc or native service requirements fail closed without data mutation,
  artifact substitution or storage fallback. Browser support is separately
  declared; this changes neither pairing proof nor same-origin authority.
- Prepared personal runtimes supply pinned public CA roots explicitly to the
  application and its clean-exec Python children. TLS verification and hostname
  checks remain enabled; explicit connection CA configuration takes precedence.
  This is not macOS Keychain integration or permission to contact an endpoint.
  The CA bundle follows distribution updates, not an automatic runtime download.
- An installed home uses one stable `127.0.0.1` Shell Origin and may pair
  several browser profiles independently. Each profile keeps one
  non-extractable ECDSA P-256 private key in origin-scoped IndexedDB; Core stores
  only the canonical public SPKI and event-backed binding lifecycle. Initial
  registration requires an explicit trusted launch and dual proof over the same
  Core-generated one-use bytes. Later renewal needs no old bearer, but requires
  exact Origin, proxy-validated Host, an active binding, and a fresh one-use
  signature before Core returns the current process bearer plus a new
  binding-proven presenter. Ordinary open never mints authority. Revocation
  immediately denies binding-derived authority, challenges and pairing. Only
  preliminary host-only observations have ADR-162’s two-second cross-process
  allowance; local revocation fences them through settlement. However,
  the current shared bearer cannot retroactively identify or terminate an
  ordinary command already admitted solely by that bearer. Non-extractability
  prevents key export, not same-origin use by compromised Shell code, and plain
  loopback HTTP does not authenticate an absent Core against a malicious
  same-user native process able to impersonate the exact origin.
- The explicit fixed-origin Vite development launch uses the same durable
  browser binding and exact Origin/proxy-validated Host checks. Home metadata
  pins its selected origin; a different origin fails closed. The fixed-origin
  development launcher retains the Core listener and supervises only controlled
  Core replacement; Vite remains externally owned. Unexpected child exit or
  failed replacement stops that launch without replay. Saved onboarding
  readiness and an expired v1 reattachment credential grant no browser access.
- An installed or explicit fixed-origin development supervised Core may request
  one controlled runtime-generation rollover subject to ADR-040's agent-activity
  admission gate: authenticated
  HTTP plugin lifecycle commands refuse before effects while this Core has
  admitted or durable pending agent work. The check and complete mutation share
  a process-local gate with new submissions/Run starts. Refusals neither retry
  work nor request restart; they release the exact Shell hold. This is not a
  cross-process lock against concurrent CLI administration. For ordinary runtime
  reconciliation, Core requests rollover only after an authenticated plugin lifecycle command has durably
  succeeded and its host-owned result requires process reconciliation. The
  request is one-shot and occurs only after durable lifecycle success, when
  outer response handling returns or fails. No supported plugin or lifecycle
  contract exposes the requester, shutdown mechanism, exit status, or a
  supervisor handle; installed in-process plugin code remains trusted and
  unsandboxed as stated above. The supervised Uvicorn adapter consumes the
  internal graceful-exit latch, sets its drain signal and `should_exit`, and
  uses the existing shutdown path to fence new Agentic and computer work.
  Installed launches settle live custody before the supervisor replaces the
  whole Core/Shell child pair on retained listeners. Development uses the same
  settlement path but replaces only Core, retaining its listener and leaving
  Vite externally owned. A planned rollover never retries or rolls back the
  lifecycle command or a possibly performed effect, and uncertainty remains
  `outcome_unknown`. If request cancellation arrives after synchronous
  lifecycle dispatch, the HTTP route lets the command settle, arms rollover
  for an eligible durable success, and then restores cancellation; rejection
  or failure does not arm rollover. Before a supervised lifecycle request, the
  Shell arms a local hold against the current non-secret Core-generation
  identity. The hold is atomically persisted before dispatch with one random
  owner and the exact binding, installation, Origin, supervisor lifetime,
  operation, and submitted source/lifecycle identity; reload, page disposal,
  and a sibling tab cannot erase or replace it. Stable public Shell facades
  reject direct lifecycle calls; the reconciliation controller alone rechecks
  the captured generation and dispatches one exact raw-session operation after
  the arm commits. The initiating page's reconciliation controller locks every
  protected stable command facade. A sibling lifecycle arm is atomically
  excluded. After invalidation, custody-aware renewal keeps a sibling in
  `RECONNECTING` with commands locked for one finite recovery-attempt budget.
  Exhaustion preserves `RECONNECTING` and the command lock and publishes a persistent explicit `Reload
  page` action without unlocking. Successful recovery clears that guidance and
  refreshes current projections. A sibling non-lifecycle request admitted
  before Core begins shutdown stays bound to the immutable old mounted
  generation and settles under its existing contract. This is not an
  Origin-global admission cutoff. An ambiguous response never retries the mutation;
  neither does a lost or installed-only manual-restart response. The initiating
  page remains locked until a different renewed authority generation and a
  runtime inspection carrying that exact same generation identity prove the
  requested activation-matched state; truncated absence evidence is
  insufficient.
  Renewal and inspection attempts have individual deadlines; retries are
  bounded and fail closed. If an ambiguous response produces no different
  runtime generation, the Shell does not replay the command or offer an
  ineffective verification loop; it stays locked and requires a full
  Branespace process restart. Page reload is not acknowledgment and cannot
  discharge the held operation. The same mounted runtime remains unverified.
  Each supervisor-owned runtime lifetime has a random non-secret UUID that stays
  stable across automatic child-pair rollovers and changes on an outer launch
  or a confirmed operator restart. For a validated current authority result, `supervisor_lifetime_id`,
  not Core `generation_id`, is the exact discriminator between a same-supervisor
  child-pair rollover and a full Branespace restart. Only a different
  supervisor-owned runtime lifetime may
  atomically replace the exact stale hold with a durable pending recovery
  notice. Current active binding custody, exact Origin, hold, held-lifetime, and
  held-generation identities fence the transition; historical binding and
  installation identities remain evidence so an explicit re-pair does not
  permanently brick the Origin. Authority may restore, but the neutral notice
  survives reload or navigation until explicit exact UI dismissal; it is never
  consumed automatically and does not claim that the earlier command or
  requested state was verified.
  Plain unsupervised Core reports a manual restart rather than pretending that
  managed reconnection exists. Supervised development uses the same exact
  generation verification and durable reconciliation hold as installed Core.
  This is not generic runtime reload or plugin-controlled restart authority.
- ADR-175/013/164's 2026-10-25 record-preparation amendment permits an authenticated
  exact Web activation to admit a separate pending native handoff before activation
  success. This does not report successful activation or grant generic maintenance.
  Admission reserves idle custody before responding, exempting only the initiating
  HTTP response; all other finite HTTP work, workers and agents must settle. After
  response handling, proven shutdown ends the old generation and releases shared
  storage custody. A supported native supervisor acquires exclusive maintenance,
  revalidates the exact instance/history, plugin source/artifact/declarations and
  preserved HTTP actor/Origin authority, then
  invokes shared adapter preparation and activation rules once. It never substitutes
  CLI authority. The current custody transition is supported for POSIX installed and
  fixed-origin source launches; unsupported hosts, including Windows, and unsupervised
  Web refuse before effects with an actionable maintenance path. Durable activation
  outcome and exact new-runtime verification are required for success; lost delivery,
  failed preparation and ambiguous settlement never authorize
  automatic retry or rollback. Native schema intent and partial outcomes remain with
  the selected adapter. No plugin-controlled restart, generic DDL or online exception
  is introduced; ordinary runtime credentials retain no schema-changing authority.
- For an admitted update, the supervisor serves progress while Core is offline.
  The Shell binds a random credential to that update and its original origin.
  Stop and Resume also require the current attempt or resume identifier. The
  native desktop's Open action can issue a short-lived, single-use handoff to
  a fresh browser for the same retained update. The first-party page removes
  the fragment before exchanging it. The native recovery files retain only
  credential verifiers. Opening the page reads status. Resuming requires an
  explicit action and checks the original approval, release, storage identity,
  exclusive custody and journal before any further database effects. Stop
  takes effect at an adapter checkpoint, after the current statement settles.
- System → Restart is a fixed, authenticated operator command with explicit
  confirmation and an exact expected Core generation. It reuses graceful
  shutdown and settlement; it cannot force termination, repair storage, select
  a process, or replay work. Duplicate requests coalesce per Core generation.
  After old-child settlement a distinct host-only exit status starts a new
  runtime lifetime on retained listeners. This changes `supervisor_lifetime_id`
  for hold recovery; automatic plugin rollover and crash recovery do not.
  The bridge can renew binding authority for this operation during a lifecycle
  hold, but cannot expose ordinary commands or erase that hold. It reloads only
  after authenticated proof of a new generation and lifetime, never retries the
  restart command automatically, and reports an unverified timeout honestly.
  A fully unresponsive Core or an unsupervised launch needs native recovery.
- Computer-resource providers can perform approved actions with the current
  user's authority. Cancellation cannot guarantee that an already dispatched
  external effect has stopped, and uncertain effects must not be retried
  automatically.
- Computer-delegation ceilings govern permitted computer actions and authority
  expiry, independently of any engine's strategy or settings. Core checks the
  current policy at preparation, delegation creation and future computer-action
  admission. Tightening a ceiling can deny further actions under a retained
  envelope; it does not edit that envelope, undo an admitted effect, or prevent
  its settlement. Raising a ceiling never expands existing authority. Policy
  replacement and durable authority admission use the same transaction fence.
- The Agent Run model-round policy applies to the function-tool execution
  profiles. Preparation seals its exact snapshot into the reviewed plan, and
  Job creation captures it in canonical metadata. Each later model admission
  checks both that captured limit and current policy before creating its Move.
  Raising policy cannot expand a prepared run; tightening it does not undo an
  admitted call or its settlement. Historical Jobs without this capture retain
  their original 33-round meaning. The worker receives a read-only budget
  projection for planning; plugin preferences confer no authority. Published
  model request size and tool-exchange bounds remain independent.
- A saved Agent Profile retains only an opaque host-derived
  `computer_selection_id` for its exact provider-plugin, provider, and
  provider-owned logical resource. That id is configuration, not authority.
  The provider resource id must stay stable for the same logical selectable
  resource and change when that identity changes. Every Run resolves the
  selection to one ready current binding and then uses a fresh generation-local
  `resource_reference`, plan, and approval. Direct computer APIs never accept
  the stable selection id, a stale reference, or a legacy alias, and
  safe-descriptor or sole-resource similarity never substitutes a provider.
- In a durable agent conversation, only the current submitted user turn is the
  operative goal. Earlier conversation, Memory, accepted artifacts, workspace
  custody, and tool evidence may provide context but must not independently
  trigger continuation, repetition, mutation, copying, publication, or another
  effect.
- ADR-147's conversation-v1 packages retain their first-published exact
  component/package digests and non-empty unpadded prior-message text. They are
  never widened in place and are historical-only. ADR-123's separate generic
  sequential/contextual v1 packages remain live and byte-exact for their
  already-admitted CLI/HTTP callers. New ordinary conversations selected
  through current family-v5 Profiles use only ADR-148's exact additive
  `agent.run.sequential.conversation_tools_trusted_host.v4` and
  `agent.run.sequential.conversation_contextual_tools_trusted_host.v5`
  profiles with their corresponding request-schema-v2/v3 identities. The
  contextual request carries no artifact bytes; Core retains the exact
  accepted blocks in private challenge-affine custody for every contextual
  model callback. Generic sequential requests retain empty metadata and are
  never substituted. The current identities add only exact `image.generate.v2`
  and `web.search.v1` bindings. Conversation v1, tool-capable v2/v3,
  contextual v4, and preset families v2/v3 are
  immutable historical coordinates outside live registration and new binding. A historical
  validator is exact, read-only, and non-authorizing; it cannot qualify a
  provider, make a preset available, prepare or dispatch a Run, consume a
  grant, or retry an effect. Preset family v4 is exact legacy state: it may
  migrate once only from ADR-163's durable exact lineage while no nonterminal
  turn retains that revision. An already accepted v4 turn may use the same
  narrow proof only to finish; v4 cannot be chosen for a new submission.
  Metadata, workspace paths, available tools,
  accepted artifacts, and search evidence are context and custody facts, not
  effect authority.
- Provider selection is a data-egress decision. Cloud model providers receive
  the request data sent to them, while a genuinely local provider can keep that
  path local.
- Native image generation and Web search are separate high-risk capabilities,
  not hidden `model.infer` tools. Each requires its own persistent, revocable,
  exact provider/model/egress/connection grant; onboarding and model authority
  never substitute. A Web-search provider may be independently selected from a
  local or cloud leaf-model provider; that separation does not let either
  plugin call the other or inherit its grant. Generated image bytes remain
  Run-scoped until successful
  bounded artifact publication. Search answers, titles, and URLs are untrusted
  external evidence and grant no browser, network, computer, instruction, or
  truth authority. A provider or Agent must not automatically retry either
  operation when external dispatch or custody is uncertain.
- Native-tool compatibility discovery is separate from execution authority.
  Account-visible models with unknown support cannot be bound on catalog
  membership alone. An explicit trusted-local check may send one fixed synthetic
  request to the displayed exact model/account and incur charges. It sends no
  profile or conversation content and grants no Agent permission. The kernel
  admits the exact registered high-risk effect against a consumed one-use
  operation; the credential context validates the captured connection binding.
  Metadata-only event/brane receipts survive restart for unchanged connection,
  release and contract identities. A duplicate or unsettled operation never
  dispatches again. Provider output is validated then discarded, and a timeout,
  access failure or rate limit proves no incompatibility. Catalog/cache refresh
  does not renew or revoke permission. A compatibility receipt records observed
  behavior, not a guarantee about later provider-side alias or entitlement changes.
- A trusted-Shell Agentic profile still needs its exact, persistent, revocable
  leaf-model authorization. The loopback bearer admits the bounded command but
  is not model-egress permission. Profile selection and onboarding do not grant
  authority, and authorization never submits or automatically retries a Run.
- An ordinary durable-session profile additionally needs its own exact,
  persistent, revocable conversation-context disclosure grant for the selected
  agent, model destination, execution profile, binding, and closed history
  selection. Current text selection v2 covers bounded submitted text from completed,
  failed, and cancelled turns, completed assistant text, and the exact artifact inputs
  accepted for a contextual turn. The leaf-model and context grants are
  conjunctive: neither substitutes for the other. Older completed-only grants
  cannot authorize the broader selection; fresh exact authorization is required.
  Unfinished assistant output and outcome-unknown turns remain excluded, and
  remembering a request never authorizes repeating an uncertain effect. The trusted Shell includes
  bounded exact attachments accepted by earlier completed turns and generated
  output artifacts by default, deduplicated by exact version, and exposes a
  disposable per-next-turn exclusion on transcript cards. Pending composer
  chips are unsent files only. If the bounded Shell projection remains
  incomplete, no prior conversation artifact is sent; pending unsent files
  remain available. Capacity-omitted versions cannot be manually promoted.
  The versioned context scope includes the closed artifact-selection-contract
  digest, so the broader default cannot reuse an earlier narrower grant;
  revoking context disclosure leaves the independently reusable leaf-model
  grant unchanged.
- Function-tool context-disclosure v5 requires explicit new review of exact
  host-derived Memory intent, including prospective Recall and selected external
  query embedding. Historical v3/v4 grants remain immutable and never authorize
  v5. Fresh equivalent recipient/configuration semantics may reuse an unrevoked
  v5 grant after retention, internal revision or A→B→A; stale prepared operations
  and revoked grants never revive. Exact Memory bindings, child authority and
  invocation checks remain live. Empty Recall sends no input and performs no
  semantic or embedding call; there is no automatic grant or effect retry.
- Saved Memory items remain private to their exact provider and corpus. The
  trusted local Memory manager may expose only its bounded, no-store inventory
  and exact-revision logical-forget commands; Core and the Shell must not query
  the provider's private schema. Search text, proposition text, item and scope
  ids, cursors, vectors, and scores stay out of URLs, logs, Core events, traces,
  status, diagnostics, and release evidence. **Forget** removes one exact item
  from active recall and revectorization but is not physical deletion or
  forensic erasure; backups, snapshots, SQLite remnants, exported copies, and
  provider copies remain outside that claim.
- Registry probing and catalog browsing are explicit network-egress decisions.
  Opening or refreshing Plugins Manager requests a bounded catalog read for each
  enabled source. Its search filters those results locally.
  Core validates and performs those reads, including to operator-approved
  private or loopback destinations; it does not claim DNS pinning or complete
  SSRF containment. Under ADR-176, HTTPS package acquisition requires a separate
  explicitly confirmed TUF bootstrap root. Core verifies signed metadata,
  freshness, monotonic versions, exact target bytes and canonical ZIP contents;
  it binds local receipts to canonical events in the selected database. Source
  changes and restored histories fence in-flight admission. Downloads neither
  enable plugins nor grant their capabilities. Private signing keys never enter
  the Core home, source configuration, logs or acquisition evidence.
  Registry community submissions require separate publisher membership and exact
  release admission. A validated declarative profile may be automatically approved;
  executable or sensitive plugins require human review. Scanner results do not
  prove hostile-code containment. Root authority stays offline and a separately
  custodied release signer rechecks current exact approval. Package profile V2
  admits a bounded SPDX identifier; the Registry owns its explicit license policy.
- Secrets are references, not ordinary settings. They must remain in a
  supported external secret source and out of logs, prompts, URLs, telemetry,
  fixtures, snapshots, and release evidence.
  On Windows the OS vault uses current-user DPAPI and a private local NTFS
  directory outside the workspace. Each encrypted record is bound to its
  case-sensitive reference. Reading or removing a database startup credential
  also requires its exact ownership claim.
- A plugin-selected external domain-record authority is a high-risk remote
  data-egress and mutation boundary, not ordinary local plugin storage. The
  selected remote service is the sole canonical record store for that mode;
  Core creates no local record mirror, dual-write, synchronization path, or
  silent local fallback. Use requires an exact current plugin release, runtime,
  declaration set, scoped grant, bound default connection, and operation-scoped
  secret resolution. Ambiguous remote mutation outcomes remain
  `outcome_unknown` and must never be automatically retried. Switching modes
  exposes a distinct dataset and does not copy or delete either dataset.
- A selected plugin-local domain-record authority is a distinct high-risk,
  same-plugin, `local_runtime` / `local_process` boundary. The host custodies
  its migration-current private database, while the provider alone owns its
  logical append-only record and brane truth. It has no connection, secret, or
  network authority and exposes no path, raw SQLite handle, general SQL service,
  or cross-plugin access. The contract package alone cannot dispatch work:
  record operations and ready authority-local relevance remain unavailable
  until their exact narrow runtime contexts are implemented. Mode switching
  creates no mirror, synchronization, migration, or fallback.
- Relevance declarations are inert and grant no corpus read, indexing, model,
  connection, or query-disclosure authority. Host-local semantic projections
  may index only material admitted from the selected canonical authority;
  external-authoritative corpora remain beside that authority and are not
  silently mirrored into a client index. Sending query text, image material,
  or a derived query vector to a relevance or embedding provider requires the
  exact destination-, purpose-, mode-, and provider-scoped authority; storage
  selection and working credentials never substitute. Per-authority coverage,
  freshness, and failures remain explicit, and zero results mean “no match”
  only when every expected authority proves complete current coverage.
  Relevance ranks and vectors are sensitive replaceable projection data, not
  canonical relations, universal confidence, presentation access, or Agent
  context authority. Multimodal material uses its separate exact embedding
  contract and grant; the text-only `model.embed.v1` scope is never widened.
- The owner-approved ADR-175 storage correction requires one selected database
  for instance-owned relational data, including logically private Memory and
  relevance records. Physical artifact bytes remain separately stored files.
  Existing split-store implementations do not yet satisfy this boundary. Moving
  data must preserve exact identities, current grants, tombstones and unresolved
  effect receipts; it grants no cross-plugin SQL, model disclosure or replay.
  Database backups still do not include physical files, vaults or independent
  history-admission custody unless those domains are explicitly captured too.
- The owner-approved personal recovery amendment (ADR-175/162, 2026-10-18) permits
  selected-database backup and explicit same-instance restoration under personal
  native ownership without managed enrollment. Database, referenced files and required
  non-secret configuration are separately verified and bound. External plugin stores,
  vaults and the independent recovery anchor retain separate custody. Exclusive
  maintenance, complete current-tail/deletion preservation and exact new-history
  publication remain mandatory; unknown replacement is never retried. A normal update
  may capture its required recovery point but cannot restore it automatically.
  Prior-history browser registrations cannot renew access or consume current-history
  active-binding quota. The native owner uses ordinary fresh trusted-launch pairing;
  neither restoration nor an old registration replay creates browser authority.
  Historical turn, pending-input, routing and occurrence facts grant no current mutation or dispatch:
  current-history selection and capacity preserve prior states without replay. Resuming a
  restored schedule captures new recurring intent under ordinary current permissions.
- The approved SQL Server storage boundary (ADR-175, 2026-10-22) requires a dedicated
  database per Core instance. ID and unrelated applications use separate databases.
  Native whole-database backup/restore must retain exact instance identity, media and
  recovery custody. Separately provisioned maintenance authority covers only that
  database and its explicit recovery workspace; ordinary runtime gains no DDL or
  backup authority, and Branespace grants no server-wide create/restore privileges.
  The schema-scoped bulk-copy implementation is not evidence for this native route.
  Native media may use an explicitly admitted, DBA-provisioned directory shared
  by Core and the SQL Server service, with existing system administrators inside
  that trust boundary. The adapter verifies access and exact operation-file custody;
  Branespace creates no sharing service/mount or broad SQL grants and does not repair
  existing directory permissions. Stream bounded chunks into the private final
  archive; recovery anchors remain private. Missing custody refuses backup, and
  uncertain native operations retain media/records without automatic replay.
- The approved forward-recovery boundary (ADR-175, 2026-10-22) permits an earlier
  backup only through a trusted adapter's exact supported route to the selected
  artifact/schema. Original archives remain immutable; historical catalogs and
  transformations come from trusted code, not archive-supplied SQL. Native recovery
  workspace is not another instance store. Canonical restoration binds original
  and prepared fingerprints and retained current admission without fabricated
  admission events, renumbered history, downgrade or effect replay. Unknown or
  partial replacement stays closed. This authorizes implementation; it does not
  claim any adapter transition already works or relax the update preflight gate.
- ADR-175's bounded online vector provisioning exception uses only the selected
  trusted adapter and separate operator credentials. Ordinary runtime and feature
  plugins retain no DDL authority. Exact space/generation scope, adapter-chosen
  identifiers, durable intent and verified native catalog reconciliation are
  required; queries cannot trigger provisioning. General maintenance excludes
  these operations too. Interrupted DDL, lease expiry and object-name existence
  do not establish success or authorize replay. This accepted boundary does not
  assert that every adapter already implements or qualifies it.
- Current split-store host-local relevance recovery assumes the exact migration-current
  provider-private projection database remains intact. Deleting, replacing,
  restoring, or rolling back that database can destroy dispatch and receipt
  proof; recovery across such storage rollback is unsupported, and Branespace
  must not claim that an uncertain model effect can then be reconciled
  automatically.
- Proven host-local non-dispatch closure requires the exact current operation
  never to have dispatched, exact completed receipts for every earlier dispatch
  in that generation, and no unresolved operation or effect. Before reporting
  proof, the provider atomically persists a terminal tombstone excluding late
  entry. Missing durable evidence is not proof of absence. Preserve completed
  receipts, history, and checkpoint; never replay the closed operation or revive
  a revoked grant. Successors require fresh identities and current authority.
  A fresh authorized generation may recompute confirmed embedding work, but
  cannot replay the exact closed operation or an uncertain effect. Prospective live custody may prove
  no provider entry only after acknowledged child settlement and complete worker
  retirement; preserve historical dispatch bookkeeping in the terminal tombstone.
  Generic failures, lost cleanup and restart cannot supply that proof, and old
  `effect_unresolved` terminals remain immutable.
- ADR-161 permits one automatic unfinished-index retirement per source since
  successful promotion for the same currently authorized local embedding target.
  A durable allowance and exact content-free provider retirement proof fence races
  and restart; source, model and maintenance grants are checked fresh. Unknown
  effects remain unknown. A successor has new identities and current authority;
  external recipients, changed targets and repeated failures require operator review.
- A bundled provider manager may inspect only whether one exact declared
  required credential is configured and may submit a replacement through the
  trusted local command boundary. It receives no connection id, secret ref,
  vault, stored value, generic transport, or provider runtime object. Automatic
  default creation is limited to an activated connection type with valid empty
  settings and exactly that one required secret; unusable defaults and
  read-only refs fail closed. Secret-bearing idempotency contains no value
  derivative, and uncertain or replayed effects are not retried automatically.
  After a proven credential mutation, the response may expose only a sanitized
  `completed`, `not_applicable`, or `required` managed-profile follow-up state.
  Follow-up failure leaves the credential proven configured, exposes no preset,
  provider, connection, secret, ref, or diagnostic identity, and does not
  authorize an automatic credential retry or caller/plugin profile mutation.
  A legacy family-v4 Profile may move once to current family v5 through a
  canonical compare-and-swap event only when its reference resolves exactly in
  the current mount, or when canonical ADR-146 managed-reference lineage and
  fully revalidated canonical `kernel.job.created` binding(s) for that same
  reference unanimously prove one exact provider/plugin/resource tuple. Neither
  historical fact alone nor a current singleton suffices, and no nonterminal
  turn may retain that profile revision. The transition
  preserves unrelated selections; an exact default pointer refreshes in the
  same transaction. Missing, stale, incompatible, ambiguous, or partial state
  receives no mutation, substitution, fallback, or authority and instead
  requires one explicit computer reselection. Ordinary v5 restart resolution
  never rewrites the Profile or rotates its revision. A separate one-time event
  may rename only the exact deterministic managed default's exact legacy
  `Standard agent — {same model}` name; it never adopts or renames a custom
  Profile. An exact no-op may return unchanged, but every mutating family-v5
  replacement, whether managed reconciliation or a trusted user edit, must in
  its compare-and-swap transaction prove that no nonterminal durable turn
  retains the exact current revision. This fence applies equally to every
  Profile; conflict performs no mutation.
- An explicit Agent profile edit may add tools to a current family-v5 preset
  under ADR-159's fresh selection and nonterminal-turn fences. The same identity
  and shared Agent default survive the atomic replacement. This grants no tool
  authority, rewrites no prior Run, and is never a startup migration. A customized
  onboarding profile is no longer eligible for automatic managed reconciliation.
- Prepared Profile configuration may be reused within its exact mounted release
  while selected canonical dependencies remain unchanged. Change-back,
  incomplete invalidation evidence and generation loss invalidate retained
  preparation. Source edits outside the lifecycle leave the loaded release in
  use; new code loading and worker launch still verify pinned bytes. These
  configuration facts never cache active permission, credential-use authority,
  catalog readiness extensions or per-Run resource custody. Revocation and
  exact grant matching remain live checks at execution boundaries.
- Complete catalog evidence must be fresh through new Agent Run admission;
  equivalence covers each selected tool's full definition, including description.
  Unselected tool changes do not invalidate a Profile; selected change-back stays
  quarantined. Legacy differing catalogs without per-tool evidence fail closed.
  The admitted
  Run retains its exact selected definitions and observation lineage within its
  original approved finite lifetime; catalog age alone does not shorten an
  invocation or its settlement. No issued Run or operation is extended. Per-call
  grants, revocation, current source/credential/recipient authority, operation
  deadlines and observed-mismatch quarantine remain binding. This accepts an
  unobserved remote change remaining undetected through that original Run lease;
  MCP supplies no atomic schema precondition. No per-call rediscovery is added.
- ADR-159's optional typed-tool execution context is invocation-bound, revocable
  and limited to declared, sealed host services. Business arguments cannot
  select services, caller identities, credentials or source authority. Tool
  grants do not replace the selected service's current permissions. Provider
  effect acknowledgements are contract claims within the installed-plugin trust
  model, not independent proof or code containment; host-observed effects remain
  authoritative and post-dispatch uncertainty forbids automatic replay. The
  canonical record adapter reuses existing CRUD, source guards and revision
  checks. The generic tool SDK interprets no SQL or plugin business grammar.
- Managed startup reconciliation may rebind an unchanged Memory settings
  document from an older immutable plugin release only after proving the exact
  deterministic managed default, current inference and embedding default
  revisions, identical complete selector values, and the exact activated
  settings schema. Missing, different, custom, ambiguous, or uninspectable
  state fails closed; the rebind grants no model, Memory, computer, or tool
  authority and performs no provider effect.
  Compiled System Modules retain exact backend dependencies and narrow
  host-authored facades; installing a plugin does not add frontend bytes to
  that same-realm trust class or grant Shell authority. Activated declarations
  also drive generic host-owned module settings and credential forms. Custom
  plugin managers use the separate verified sandboxed-view lane.
- The local Notification Center is shared by the installation's authorized
  browser profiles. Read and dismiss affect attention only; neither grants
  authority, resolves a failure, nor repeats an effect. Notification text is
  inert plain text. Initial plugin publication is limited to a bounded,
  host-attributed lifecycle callback with an exact runtime release; its publisher
  is revoked when the callback ends or times out. No publisher is exposed on
  model or Memory invocation contexts, and notifications are not an alternate
  channel for filtered model responses, secrets, or private provider content.
  Opt-in browser-local desktop alerts disclose only fixed host-authored state
  labels, never conversation titles, request contents, output, or tool arguments.
  Browser permission and a local preference enable presentation only. Clicking
  navigates to the local view; it grants no approval and changes no inbox state.
- Operational reporting may retain bounded host code locations, closed error
  families, an opaque operation reference and report digest in a private negative marker; never exception
  messages, credentials or operation contents. An authorized local operator may
  explicitly acknowledge an exact historical coverage gap after canonical audit
  and existing owner reconciliation. Its brane/event is bound to selected history
  and never resolves a failure, settles an unknown effect or authorizes replay.
  The marker remains; later gaps cannot borrow the old acknowledgement. Current
  corrupt, unreadable or pending reporting still withholds complete status.
- An activated plugin may separately declare an ADR-153 sandboxed application
  view backed by exact verified local JavaScript and optional CSS. Before any
  v1/v2 byte executes, host-owned UI requires memory-only consent bound to the
  exact plugin release, declaration, runtime-artifact and individual asset
  digests, and same-manifest record types and query/read scopes. The frame gets
  no bearer, generic transport, direct record writer, or destructive
  confirmation; create, update, and logical delete open trusted host-owned
  forms. The additive v2 profile permits only finitely declared same-plugin
  operations through exact capability references and runtime sidecars. The host
  checks bounded request/response schemas, current release and live policy;
  effects require separate host confirmation. Private Memory contracts retain
  typed custody and provider-private idempotency outside the generic ledger.
  Frames cannot supply action identities or credential inputs. Post-dispatch
  uncertainty never triggers automatic replay. In v1/v2, close, refresh,
  currentness drift, or revocation ends the exact-instance grant.
- ADR-153's additive v3 contextual profile binds verified installed view code
  to one host-selected record. Its memory-only consent covers an exact renderer
  and conversation; each subject still requires independent current source
  authority. The frame receives no conversation text, vectors, authority handles
  or connection references. `context.read` reads only its bound subject;
  type-wide record query/read and `present_*` methods are unavailable on v3.
  A separately declared `propose_update` accepts a bounded full-document draft
  and expected revision, never a target, action identity or approval. Trusted
  review and existing schema, authority and compare-and-set checks precede any
  write. Declared `plugin.operation` calls retain their exact contracts and
  policy; renderer consent approves no effect. Host-private expected-authority
  guards prevent a changed dataset from substituting a matching record identity.
  Revocation, conversation disposal, refresh, release drift or authority loss
  invalidate access. Rank refresh alone does not retarget an open editor, and
  closing its frame does not cancel an already dispatched effect. This profile
  admits neither newly generated executable assets nor remote view URLs and
  does not strengthen the iframe containment claims below.
- ADR-153 v7 permits a verified local preview frame to receive one immutable,
  type-matched file from its displayed conversation. The trusted host checks
  the exact active renderer, private turn, attachment or acquisition proof,
  size and content identity. Choosing Text disposes the frame. Only the
  presentation preference persists in the browser. The plugin receives no
  path, conversation transcript, file handle, workspace capability or model
  permission. Installed frame code remains inside the documented trust limit.
- ADR-153 v4 views may consume one declared, bounded presentation snapshot from
  a successfully settled, secretless local typed tool. Only that opt-in field is
  retained as a content object with canonical invocation/conversation provenance;
  raw tool transcripts remain ephemeral. Failed or uncertain calls release no
  snapshot. Capture failures cannot change settlement or justify retry. Discovery
  carries no result data. Eligible v4 particles automatically present their
  exact captured result using verified installed assets. Revoke automatic view
  closes the frame, fences pending reads and saves a browser-local per-particle
  opt-out; explicit opening is then required. This preference is not a durable
  grant. Unreadable preferences disable automatic opening, and failed preference
  saves are reported. A newer activated release of the same continuously installed
  plugin can present an older snapshot under the identical v4 declaration and
  tool-result contract. Core verifies the original activation, the in-place
  update and the same local source or registry receipts. Uninstalling the plugin
  breaks that continuity. Current renderer release and
  original successful invocation/capture provenance are checked again on read;
  reading history does not prepare a live tool or reuse its grants. Ordinary
  settings saves do not invalidate core-local source identity. A later source
  selection cannot retarget a retained result. The frame can read only its assigned
  historical snapshot and appearance. A v4 read may also request display
  labels for the private record revisions already identified in that snapshot.
  Core verifies the originating local record-read scope, record declaration,
  ownership, immutable version, lifecycle event and content before releasing a
  label. Frames supply no record selectors and have no record query or mutation methods.
  This local profile does not retain remote results or expand iframe containment.
- ADR-153 views may opt in to closed host appearance updates on their existing
  mount-bound port. These contain effective theme values only, grant no settings
  or data access, and stop on teardown; a theme change does not recreate a view
  or renew its authority.
- An ADR-153 frame is an authority reduction, not malicious-code containment.
  It uses an opaque origin, exactly `sandbox="allow-scripts"`, a closed
  `MessagePort`, and a child CSP with no connection, frame, form, or
  remote-script source. The parent adds only `frame-src 'self'`; its script
  policy gains no nonce, hash, `blob:`, `data:`, or `unsafe-eval`. A fixed,
  non-fallback, release-owned child document has a separate policy with no
  script origin or scheme. Its host-only bootstrap proves itself over a
  challenge/control port before receiving browser-verified plugin bytes and a
  separate application port. Child-only `unsafe-inline` and `unsafe-eval`
  permit those already-arbitrary local bytes to run but do not authorize an
  external script source. Even so, code receiving released record data can
  attempt to encode it in a self-navigation URL before host teardown, render
  misleading UI inside its frame, or consume the browser main thread. Do not
  claim network-proof confidentiality, process isolation, or availability, and
  do not install or authorize an unreviewed view for sensitive records.
- An ADR-153 v6 app document gets a fresh private conversation when the person opens
  the chat from that app window. The presenter checks the current document and
  browser activation. Showing or focusing the chat grants no sharing authority.
  Core checks the presenter, mount, document epoch, release and conversation
  before live sharing review or acceptance. The signed review covers that window’s
  recipients. The document’s closure retires its live tools. Recorded recipient
  protections continue to apply to history that contains app data.
- ADR-153 v5 workspace apps may declare human-directed physical-file actions.
  The trusted Shell requires a fresh user action for every open, save or export;
  plugin requests and view consent cannot approve filesystem effects. File
  handles remain mount-bound Shell memory, never backend paths or plugin-owned
  handles. Immutable Blob snapshots travel only over the closed browser port;
  no artifact/database copy is required. Native write close proves saving;
  browser download handoff proves only that downloading started. Teardown and
  late failure never imply rollback or authorize automatic retry.
  Other profiles deny workers. Explicitly admitted v5 worker hosts allow local
  blob workers under the same opaque/network restrictions. Verified worker
  hosts retire their bootstrap's external-script hash allowance before any
  plugin byte executes; later DOM removal cannot loosen that applied policy.
  Packaged worker
  resources have exact release provenance, but arbitrary plugin code can also
  create local/nested workers; there is no hard CPU/RAM/GPU or worker-count
  containment. Frame retirement ends that interactive execution; detached
  background jobs and shared/service workers remain outside this profile.
- Optional contextual-tools v2 Runs can acquire a selected computer file only
  through a separately declared critical acquisition capability. A trusted
  one-use read review binds the exact path/resource/release; a second review
  binds the acquired immutable version and exact model destination. Neither
  directory listing, command approval nor initial attachment consent authorizes
  this new disclosure. Canonical metadata survives the Run; live approval and
  custody do not survive restart. Lost dispatch/settlement is never replayed.
  Native reading rejects symlinks, special files and detected replacement, but
  does not provide filesystem isolation from malicious same-user processes.
- Browser and CLI artifact import stores exact selected bytes in the local
  Branespace home. Import alone grants no Agent, computer resource, plugin, or
  model provider access and performs no content safety scan. The current
  text-only Agent profile must not inline, materialize, or transmit an imported
  artifact.
- Local homes and snapshots remain sensitive. Branespace does not currently
  claim application-level encryption at rest, forensic erasure, protection
  from host compromise, or isolation from malicious same-user software.

- Embedding compatibility compares complete provider-declared semantics while
  separately validating current executable integrity. Historical artifact
  provenance must be reconstructed from successful activation and verified
  stages; a model name or dimension count alone is insufficient. Providers own
  correct semantic revisioning when their embedding behavior changes.
- An external Memory rebuild requires explicit local-owner consent bound to the
  collection and previewed target binding. Its durable Job authorization and
  exact model grant fence every batch and promotion. Provider-owned source
  restrictions still apply; credentials remain invocation-scoped and uncertain
  dispatched batches are never automatically repeated.


Do not install hostile or unreviewed plugins. Use a dedicated operating-system
account or machine when stronger separation from other local data is required.
Operational and recovery details belong in the versioned
[release runbooks](../docs/release/README.md).


### Pending conversation inputs

The local trusted Shell may enqueue bounded object-backed operator intent.
Queue admission is not a grant, an approval or an accepted turn. Promotion uses
the existing ordinary, function-tool or routing owner and revalidates captured
Profile revisions, grants, presenter and Run controls. Failure, cancellation,
uncertain admission or an interrupted handoff pauses further work for review;
held handoffs are never automatically replayed. Pending inputs cannot widen
execution authority, and the browser does not own their execution lifecycle.

Supported function-tool Runs may consume exact-turn operator updates at a later
model boundary. These are labelled user context with separate content-free
lineage, never Engine instructions, tool results or approval evidence. Existing
model disclosure checks still apply. In-flight tool operations are not interrupted
or retrospectively authorized. The same-user trusted-host limitations remain.

### Prompt-owned preparation proofs

Under the owner-approved 2026-11-16 ADR-175/159/160 amendment, one prompt may
reuse facts and validated derivations only with complete local mutation coverage
and a fresh protected database change counter excluding another process's write.
Without that proof, Core reads again. Elapsed time alone does not invalidate the
proof; credential, consent and catalog deadlines still bind. Human waits,
rollback and prompt completion discard observations. No message text or
permission decision is retained across prompts.

Every irreversible effect or disclosure reads its direct grant, consent,
binding, turn state and cancellation fresh. Under the owner-approved 2026-11-18
ADR-175 amendment, native transaction identity/mutation checks run at visit entry
and exit, after indivisible owned write commands or fragments, and before and
after callbacks outside the adapter. Arbitrary callbacks cannot interleave a fixed write.
Only fixed adapter-owned reads on an untouched connection omit intermediate
probes. One counter read may serve an unchanged read segment within a visit only
under proven isolation/currentness; otherwise fresh reads remain. Writes or
callbacks end that segment, not the visit. Schema, trigger and privilege
structure is validated at startup/physical-open/owned-maintenance, not per prompt.
Supported structural changes invalidate and re-audit pooled connections; the fresh
existing schema-current revision detects maintenance by another Core and retires
stale transports. Privileged out-of-band changes require close/restart. Ordinary foreign data
writes remain detected. Lost/unknown native state fails closed;
rollback-sensitive witnesses and confirmed cleanup remain required.
Custody/path checks and public plugin edges remain unchanged; writers check the
rows they change in their own transaction. Preliminary browser pairing retains
ADR-162's separate two-second bound, and session issuance reads fresh facts.
The ten-second shared wake reconciliation is a fallback, not a change proof.
Unknown outcomes never permit automatic retry.
