# Web Shell UX conventions

These are the product and presentation conventions agreed during the Web Shell
redesign. Use them when extending or repairing the interface. They describe the
desired experience, not proof that every screen or state already conforms.

The [Vision](../../../../../docs/vision/VISION.md), repository
[instructions](../../../../../AGENTS.md), and current Accepted decisions in the
[ADR register](../../../../../docs/adr/README.md) govern ownership and behavior.
This guide does not change contracts, permission rules, or architecture. The
[UIKit migration log](../../../../../docs/development/web-shell-uikit-integration.md)
contains historical implementation notes; later decisions here replace earlier
visual treatments in that log.

## Design approach

- Keep the interface compact, quiet, and legible. Prefer a label and value to a
  decorative panel. Avoid panels inside panels, repeated headings, and excessive
  padding. Give important actions and warnings enough breathing room.
- Use progressive disclosure for secondary detail. Keep the primary choice or
  action immediately understandable; put supporting facts in a detail dialog,
  accordion, or tooltip according to their importance.
- Speak to the user about their task. Internal explanations such as “Browser
  state is a disposable projection” belong in developer documentation. Messages
  such as “The Core projection is unavailable or invalid” are not useful recovery
  instructions and must not become a generic fallback for unrelated failures.
- Show real state. Unknown is not zero, loading is not failure, and unavailable
  is not healthy. Do not invent metrics, progress, durations, or success.
- Fix shared visual defects in the shared component or recipe. Do not accumulate
  per-screen patches for circular buttons, disclosure padding, or popup clipping.
  Keep explicitly requested exceptions local to their owning surface.
- Preserve keyboard operation, accessible names, focus visibility, readable
  contrast, touch access, and reduced-motion preferences while reducing clutter.

## Canonical components and ownership

Use the repository's SolidJS/UIKit implementation through
[`@brane-uikit`](../entry/index.ts). Load the ordered
[`@brane-uikit/styles.css`](../entry/styles.css) once in the owning document.
Some exports are ready compositions; others retain Kobalte's API and need their
existing `br-*` class recipes. Inspect a working local example before composing
one. Do not introduce another UI framework or copy the demonstration app into
the Shell.

| Need | Shared presentation |
| --- | --- |
| Menus and nested menus | `DropdownMenu`, including System, + View, profile selection, and item actions |
| Section navigation | `Tabs`; nested tabs when sections represent different things, such as Plugins and Skills |
| Small mutually exclusive filter | `SegmentedControl`, such as All / Installed / Available |
| Numeric input | `NumberField` with a label and decrement/increment triggers; bounds come from the owning schema |
| Key/value facts | `UiKeyValueTable` in [UiPrimitives](../../host/ui/UiPrimitives.tsx) |
| Secondary disclosure | `Accordion` or `Collapsible` with the shared trigger treatment |
| Warning or actionable failure | `UiAlert` and the shared alert styling |
| Asynchronous action | `UiAsyncButton` or the equivalent shared button loading state |
| Status emphasis | `Badge`, with semantic tones and text |
| Measured operation progress | `Progress` with meaningful textual status |
| Charts | UIKit `AreaChart` / `PieChart`, their labels, legends, tooltips, and options recipes |
| Dialog | `DialogWindow`, or `createDialogController` for an imperative owner |

`UiKeyValueTable` is a shared semantic table composition; Kobalte does not supply
a table primitive. Standardization means reusing the right composition, not
claiming every element is a Kobalte primitive. Existing imperative surfaces
should use the shared adapters and clean up their bindings on disposal.

## Buttons, icons, and tooltips

- Main actions such as Authorize, Install, Edit, and the wizard's next/final
  action use the primary filled treatment. Destructive row actions use a quiet
  red treatment, normally without a fill; Delete must not dominate Edit.
- Prefer compact icon buttons for table utilities and item actions. Give them
  an accessible name and a tooltip. Use the shared icon component, not text
  glyphs whose baselines make centering inconsistent.
- Circular buttons must have equal dimensions, centered icons, and protection
  against flex stretching or shrinking. A large border radius cannot turn an
  unequal rectangle into a circle. Apply the same rule to close, info, refresh,
  attach, submit, and ellipsis buttons.
- Disclosure triggers need comfortable padding after their caption, including
  on hover. Correct the component once so the fix propagates.
- Tooltips and popup menus must escape clipping containers and appear above the
  correct overlay. Use the shared portal/overlay ownership; increasing z-index
  alone cannot escape `overflow: hidden`. Check near viewport edges and inside
  nested dialogs. Tooltips also work on keyboard focus.
- An info tooltip can explain supplementary context. Do not hide a failure,
  required consent, or the only recovery action inside one.

## Dialogs and wizards

Conversation approvals use the shared compact `UiApprovalPanel`: the current
request, one-time approval, and Deny actions lead. **Allow for this request**
covers one reviewed tool and source or an exact command and working directory.
**Allow all for this request** lists the selected MCP tools on one connection
and identifies tools that may make changes. On a reviewed folder it covers directory
listings and local file reads. Edits and sending file contents to a model each
require independent approval. Both request choices expire with the prompt.
Computer commands and working directories stay
visible. A bounded scroll area shows tool arguments and the destination.
Show **Always allow for this conversation** for one tool and **Allow all for
this conversation** for the listed MCP tools when Core offers them. Explain
that these choices cover later messages with this Profile, including possible
writes. One revoke withdraws the group approval. Keep the Profile choice, fingerprint
and expiry in **Approval details**. Opening it grants nothing.
Status-read failures identify the affected
check and offer read-only recovery; they are not additional approval requests.
Retire setup observation after verified handoff to operation observers, and keep
independent pending reviews and uncertain decisions truthful.

Shell modal dialogs share the Kobalte dialog frame, spacing,
keyboard handling, and circular close control. About and All Settings differ
in size and content, not in their basic interaction language.

An installed app opens its document’s conversation from its own menu. Show it
in a modeless window over the app, with a compact title and the shared circular
close control. Keep the editor interactive. Support dragging and resizing within
the workspace and remember placement per app view type. Closing hides the chat.

Place header utilities immediately before the close button. All Settings has
its refresh icon there, with a tooltip. Do not create another toolbar row for
one utility. Keep header height modest and give the content the available space.
Long content scrolls without clipping actions or overlays. Preserve correct
focus return when a menu opens a dialog and when nested dialogs close.

PDF previews open fitted to the available width, with the page scrolling inside
the dialog. Keep zoom out, the current percentage, zoom in and Fit to width in
the header using shared icon buttons and tooltips. Manual zoom survives page
navigation; reopening starts at fit to width, which follows window resizing.

Profile access review keeps Review, Allow permissions, and return actions in the
shared dialog footer, outside the scrolling permission list. Show the current
review/allow/completion step and one primary next action. Keep exact destinations,
risks, Run limits and consent disclosures visible; use standard disclosures for
existing grants, remembered approvals and profile metadata. An uncertain change
keeps its warning and explicit review action visible and never shows completion.
When a profile’s enabled provider has a newer local release and its runtime
is unavailable, show the installed and available versions and open that plugin’s
update from the profile. Resume access checks when the provider becomes available.
In Basic Inference and native Agent profile details, **Text and selected files**
reviews both ordinary text messages and messages with selected files. Preselect
it when the destination model reports image input support. Use **Text** when
support is absent or unknown. Keep the operator's choice while they review
that profile revision, and honor any scope required by the calling review. Show each
conversation permission separately; one explicit Allow action checks and grants
the missing scopes, confirming each outcome before continuing. An existing
file-message permission alone never appears to cover ordinary text. Review and
Allow actions remain in the fixed footer when opened directly from Settings too.

Tool repair continues in the same guided review after **Save and review
permissions**. Show the changed selections against the saved profile, group them
by connection or integration, and collapse unchanged selections. Comparison
metadata describes differences; it never authorizes a replacement. A confirmed
save proceeds to one permission inspection for that exact saved revision, with
the existing explicit Allow action. A failed inspection preserves the successful
save and offers review again; an uncertain save never advances to approval.
Return to the originating conversation, router or update setup without sending
the draft. In the routing editor, list changed destination profiles and their current
models together. The primary action on the Destinations step applies those versions
to the draft, preserving the routing descriptions and fallback. Only the final save
changes the router. Missing destinations require an explicit edit.

The profile editor's **Tools & connections** step presents saved MCP connections
in a searchable table with sign-in status, tool-list status, selected-tool counts
and row actions. **Load tools** operates on the explicitly checked connections:
reuse current lists or load missing/expired lists through existing exact grants.
Account sign-in and credential refresh remain connection-owned and shared across
profiles. Opening the editor only reads local status; it never starts discovery
or sign-in. Failed connections retain their own actionable status while other
selected connections finish loading. Unknown results are not retried by the batch.

When repairing a profile, look up its saved image and web-search models using
the provider’s local metadata and current compatibility receipts. Show the
specific tool and model that needs attention in the footer, with a direct
action to review it. Browsing other models and running a billable compatibility
check are explicit actions.

When setup starts in Connections, keep discovery progress in the primary
action and show a current failure once, beside that action. Put older failures
in a disclosure. A current catalog shows the tool count and offers a Run
Profile choice. Carry the account and source into that profile’s tools step.
Return to the same connection when the user leaves the guided profile review.

Connection setup opened from a profile uses a shared dialog, preserving the profile draft
and returning focus to the originating row. A ready account and saved connection
method advance directly to tool access. The dialog's fixed footer returns to the
profile or uses the current list; neither action selects tools or grants their
execution permissions. Renew an expired temporary check under an existing grant
when the user explicitly requests discovery; changed or missing permissions still
require review. Keep unchanged tool selections and explicitly review changed ones.

Wizard warnings belong near the bottom, centered horizontally, above Back/Next
with balanced margins. They remain readable without being interleaved with the
step's form fields. While the final action runs, show a circular spinner in
that button. A separate top-of-dialog linear loading bar is unnecessary.

File/image previews use a compact header containing the filename and available
actions next to Close. Remove the footer when its actions fit there. Put format,
size, dimensions, and supplementary description in an info tooltip; keep the
full filename accessible if its visible text is truncated. Allow a responsive
header arrangement on small screens. Give the image or document most of the
space without overflowing the viewport.

## System menu and main session tabs

The normal System menu order is:

1. Notification Center.
2. Modules submenu, then a separator.
3. Settings submenu, then Themes submenu.
4. Separator, Operational status, separator, Restart, separator, About.

Restart opens a standard confirmation dialog with Cancel initially focused. It
explains interrupted work, paused queues, and unsent text before one authenticated
restart request. Show a waiting state while verifying the replacement runtime;
reload only after proof. A lost response never causes automatic command retry.
Keep this recovery control available while normal workspace commands are locked.

The Settings submenu starts with All settings, then a separator and the settings
destinations. After those destinations: separator, Archived conversations,
spatial toggle, safe-mode toggle, separator, Onboarding Wizard. Preserve
contextual recovery actions when applicable. Do not add a “Workspace” heading
to System or a “Built in” heading to the + View menu.

Notification Center opens a standard scrollable dialog with Notifications and
Ongoing work tabs. Notifications are a durable local inbox, not transient toasts
or an event log. Opening the dialog does not mark notices read. Read and dismiss
are explicit actions; dismissed notices remain available in history. These
actions never approve an operation or resolve an operational failure.
Successful Agent replies appear directly in the conversation and leave the
inbox and its unread count alone.
Routine index updates are internal maintenance and do not publish inbox notices.
Their progress and completion remain in existing owner records and inspection;
failures needing attention still use operational reporting. Avoid success messages
that ask users to attend to ordinary upkeep of the semantic world.

Unread notices use the standard neutral Kobalte `Badge` on both the System
button and its Notification Center item; hide the badge when the known count is
zero. Keep it separate from the red operational-issue count. Observe the global
unread count while the page is visible, even with the dialog closed; refresh on
focus and after attention changes. Closed-dialog polling must not fetch ongoing
work or replace retained history pages. Keep a last-known count labelled as such
when a read fails, and clear it when its authority is replaced.

Offer an explicit Enable desktop alerts action in Notification Center. Request
browser permission only from that click; keep a browser-local off switch and
show blocked, unsupported, and delivery-error states honestly. Use generic
host-authored text for new approval waits and failed, cancelled, or uncertain turns, never
conversation titles or contents. Clicking an alert opens its existing view for
review and performs no decision. Coalesce repeated observations, close resolved
approval alerts, and do not replay historical completions. Explain that the page
must remain running and browser or OS settings can delay or suppress delivery.
Background conversation views continue bounded read-only routing confirmation,
title refresh, and approval discovery without requiring activation; they do not
hold transcript streams open. Switching views never repeats a submission.
After three consecutive unsuccessful routing receipt checks, the composer keeps
the draft and offers **Check again** to look up the original request.

Ongoing work presents the states reported by existing task owners. Show known
source-revision counts for indexing and indeterminate progress when the owner
has no count. Do not invent percentages, ETAs, or proof that a recorded job is
still executing. Preserve uncertain outcomes. Refresh while the dialog is open
and visible; retain rows during refresh, reject stale responses, and distinguish
unavailable or stale information from an empty result. Notification counts do
not contribute to the operational-failure badge or change Normal/Alternate law.

Operational status belongs in System. The System button counts undismissed
issues. Its Operational status item shows a red icon while any need attention.
Dismissal hides the issue from the default list. Dismissing the last warning
clears the count and the red icon. A confirmed healthy status shows a green
check. An unavailable status, or an incomplete report with no issues needing
attention, shows an amber warning.
Remember exact dismissed revisions in this browser for the connected Core
history, including after reload. Show dismissed keeps them inspectable and
restorable. New or updated issues need attention again. The dialog distinguishes
attention and dismissed counts; the underlying unresolved total and Normal/Alternate
status still describe recovery, independently of dismissal. Reuse the existing
status check and projection revision; unchanged checks do not rescan all pages.
An unavailable status must not imply a healthy result.
An unacknowledged reporting gap remains an actionable notice with explicit review.
Once Core confirms its acknowledgement, replace the banner with collapsed Reporting
history. Keep the historical limitation, audit details and diagnostic copy action
available there, and explain that no further action is needed for that notice.
Derive this presentation from the existing durable acknowledgement so it survives
reload without a second dismissal preference or extra requests. New gaps still
require review; acknowledging old coverage never resolves current operational issues.
The status window's info tooltip can briefly explain its purpose and Airbus
fly-by-wire inspiration. Avoid generic warnings that every installed plugin
has not been tested. Normal law concerns the defined operational projection;
it is not a claim that every installation check or possible action will pass.

Main session tabs are an intentional exception to standard Tabs styling:

- Use Kobalte Tabs, but remove both the long list underline and selected-tab
  underline in this toolbar only.
- Put the compact circular ellipsis control inside the tab container on the
  right, with appropriate internal margins. The title remains readable.
- On devices with a fine pointer and hover, collapse the control's occupied
  width completely when idle. Reveal it and grow the tab naturally on hover,
  keyboard focus, or while its menu is open. Do not leave an empty right gap.
- On touch, small, or non-hover devices, keep the control visible and omit the
  dynamic width effect. Respect reduced motion on every device.
- Use `DropdownMenu` for its menu. Do not show a “Session options” tooltip on
  this particular control; retain its accessible name.
- Show the active conversation's archive shortcut beside Archive: **⇧⌘A** on
  macOS, **Ctrl+Shift+A** on Windows/Linux. The shortcut archives immediately
  through the ordinary session command and selects the next view; history stays
  restorable. Ignore key repeats, composition input, open dialogs/menus, and
  unavailable command authority. Menu-driven archiving retains confirmation.

Other Tabs retain the standard UIKit treatment.

## Settings content and plugin boundaries

Use one consistent presentation across Registries, Plugins, Connections,
Browsers, Data Authority, Permissions, Profiles, and module settings.

- Counts such as “Registry sources: 1” are plain text, below the data table and
  aligned to the right. Remove decorative leading table icons when they add no
  information. Row utilities are circular icon buttons with tooltips.
- Detail dialogs present facts in the shared key/value grid. Editing forms do
  not need an extra filled rectangular panel around their contents. Connection
  add/edit flows follow the same wizard conventions as onboarding.
- Separate Plugins and Skills with Tabs. Use a SegmentedControl for plugin
  availability filters. Keep plugin cards compact; the whole card opens details
  with an accessible equivalent, and the title is a regular label. The card's
  ellipsis menu remains a separate action and does not accidentally open details.
- A card Core verified stays quiet. Any other card shows its status as one
  toned badge, without a dot, in a footer on its bottom edge and, where the
  lifecycle allows, its next step as a small button on the right that the menu
  also offers, so badges and buttons line up along a row. A coloured status also
  tints the card's border evenly; a disabled card reads as switched off (dashed
  and flat, grey icon, neutral badge). Unknown is never quiet; a failed runtime
  load reads “Failed to load”. Release differences keep exact versions and
  **Replace release**; never call them updates. Their card step is **Review**,
  which opens details, because replacing a release can leave the plugin disabled.
- Order cards A to Z. **Release changes** and **Needs attention** lead; a group
  heading counts the whole group, and the plain plugin group drops its heading
  when it is the only one. Search covers names, descriptions and status labels;
  its count shows only while searching. Empty filters say so when Core could
  not report which plugins are installed or could not read every source.
- Shared contract packages are not installable: Available omits them and says
  when a search matches one; All lists them last under **Shared contracts**.
- Opening Plugins Manager or refreshing its list reads the enabled registries.
  **All** lists each plugin once across local and published entries. **Installed**
  follows local lifecycle records. **Available** shows uninstalled plugins from
  both sources. Search filters this list locally. If several registries offer
  one plugin, show their separate releases and let the user choose a source.
  Review the signing root and install directly in the plugin details. For an installed desktop
  starter model provider, the official release details show the bundled and proposed
  versions. **Replace release** confirms the source change and leaves the new release
  inactive. A change to the reviewed source or installed release requires a fresh review.
- On wide screens the plugin toolbar is one row: filter, search, **Update all
  (N)** and **Resume update setup** only when there is something to do, and a ⋯
  menu for rare tools (**Check for updates**, **Check all setup**) paired with
  the info button.
- Plugin cards omit internal contract namespaces. Reuse the same cards in the
  registry catalog. Support declared plugin icons/artwork through the admitted
  resource boundary, not arbitrary remote loads or unverified markup.
- Plugin details read as a page: status chip and version in the header,
  previous/next through the visible order, and an Installed › Enabled ›
  Activated › Running track with screen-reader states. Show Core's explanation
  only when the plugin needs the owner or is a shared contract package, About
  only with a description or registry summary, and artwork only when declared. **Adds to Branespace** lists settings, connection
  types, contract capabilities and skills, each opening its owning section.
  Exact lifecycle facts sit in a Technical details accordion. On a plugin's page
  the registry listing starts collapsed (the registry browser opens it); its publisher,
  verification and trust values read as the registry's claims, never checked
  against installed files.
- The onboarding review prioritizes the selected default inference and
  embedding models. Put all selected providers in a compact collapsible
  sub-table below. Render `Provider (model-id)` on one line where space permits;
  the parenthesized model can use the secondary monospace treatment. Avoid
  confusing labels such as “Inference profile” for an additional provider.
  When Core offers **Chat only** on a personal Windows account, explain why
  computer access is unavailable and let the user choose the four-step flow.
  Review one inference model and its Basic Profile permissions. Show **Ready
  for chat** after Core confirms those grants, including on reopen.
- Capability contracts use one summary row per capability. Open its distinct
  contract variants in a detail dialog rather than expanding grouped rows in
  the main table. Show the identifiers or properties that distinguish variants.
  Applicable policy actions belong to the contract that owns them.

The Shell renders plugin-declared settings schemas and owner-described policy
metadata. It must not contain provider/engine-specific field lists, defaults,
or business rules. Plugin implementation defaults and user overrides belong to
plugin configuration; kernel policy belongs to its owning capability and remains
authoritative in the backend. A policy editor is not a plugin preferences form.
Do not restore the redundant All Settings → Settings tab or a compiled Agentic
Engine settings screen. System → Modules is the generic entry to declared
plugin settings. Custom plugin views retain their separate verified boundary.

## Plugin updates and finishing setup

**Update all** presents one confirmation listing the exact available source
releases and each plugin's installed-to-new version. Include the actions needed
to preserve its prior enabled and active state; do not enable a previously
disabled plugin. Registry announcements alone are not installable source
material. Source or lifecycle drift requires a fresh review.

Restore activation from Core's successful activation history for the enabled
installed release. A newly discovered source version makes current-source
activation false even before installation; that flag and mounted runtime state
cannot substitute for the installed release's history. The reviewed batch still
activates and verifies the new release through the normal lifecycle commands.

Run the approved lifecycle actions sequentially through the existing command
controls. Each action retains its own reconciliation hold and exact generation
verification before the next action starts. Stop on a rejection or uncertain
outcome, preserve completed results, and offer the existing inspection/recovery
action. For accepted offline database preparation, display the native phase
and completed preparation steps when the adapter reports a total. The migration
has no elapsed-time cutoff. **Stop update** asks the native owner to stop at a
safe database step and stops the rest of the batch. **Resume update** requires
an explicit click and the current recovery receipt. Reloading a paired browser
restores these controls for its exact held operation. If Core has already
returned with the release installed and inactive, open its activation review.
If the reviewed release or database changed, show the current plugin for a
fresh review. A completed preparation ends progress polling. The separate
generation and mounted-release checks determine whether activation succeeded.
If verification is interrupted, checking again only reads the current state.
Once the exact operation is verified, offer
**Continue updates** for outstanding steps in the same review. Recheck the
reviewed releases and their current states before sending the next command.
Do not replay a mutation, roll back completed updates, or treat page
reload as permission to continue. This composes the existing
[lifecycle commands](../../../../../docs/adr/decisions/surfaces/ADR-016-inbound-surfaces-http-managed-and-channels.md)
and [runtime reconciliation](../../../../../docs/adr/decisions/surfaces/ADR-018-supervised-runtime-generations-onboarding-and-packaging.md).

**Review update changes** opens directly on the affected profiles, connections,
settings and permissions. Group rows by owner and show the model or recipient,
data sharing, risk and current access. Mark items that are already current.
Preselect eligible changes and leave previously revoked access unchecked.
Keep one primary action in the footer. When a saved choice cannot be reused,
show the reason beside the owner and the required action in the footer.
Show **Done** only when no blocked owner needs attention. Close after approval
when Core confirms that the selected setup is complete.

**Approve selected changes** applies the displayed changes in sequence through
their existing owners. Keep the progress bar, active item and completed count
visible below the dialog header while the review details scroll. Reuse saved
settings only against their reviewed revision and release.
For a changed connection definition, show the provider, the settings and defaults,
and the names of retained credential references. Offer to keep the saved values
when they fit the new definition. Core rechecks both definitions and the saved
connection in the same write transaction. Missing credentials or required values
open the connection editor.
For a tool profile, show the saved tools, model, any catalog read and gateway
access to renew. Include the fixed request and cost of each compatibility
check. Opening or refreshing the dialog only reads local state.
For a verified gateway release change, show the connection, credential use,
catalog read, tool recipients, model and context access in this review. A single
approval can renew that selection, read the catalog once, save the same tools
and renew matching profile and routing access. Recheck the new owner reviews
against the original choices and exact saved versions. Stop for changed access
or an uncertain result. Credential entry and fresh sign-in remain separate.
Match each saved tool to its current definition on the same provider and account.
Show the updated tool by name. Keep removed tools and changes to declared access
unchecked, and offer a way to choose a replacement. If a catalog read reveals
a different definition, show it before saving. For a description change with
the same tool identity, schema, policy and recipient, leave the profile unchecked.
Once selected, its approval can renew the displayed access and affected routers.
A composer that detects changed
destination tools opens this review for the affected plugin, including after a reload.
Give each affected routing profile its own checkbox. Show its saved destinations
by name and model, including the fallback. The same approval can save a router
with the versions selected in this review and allow its listed routing and
context permissions. Apply selected destination updates first. Preserve the
router's destination order, descriptions and fallback. A missing destination
needs a choice in the routing editor. Destination permissions have their own
review items.
When a tool's scope changes, save the approved selection first and show the
agent and router permissions for the new revision together in the same dialog.
Show configuration and sign-in issues in their rows with a single footer action.
A repair that reveals new access opens a fresh review in the same dialog.
Show its exact scope for approval and preserve the user’s deselections.

Include a separate choice for each affected index whose owner reports a required
rebuild. Show the source, embedding destination, any external usage, and the
number of source updates when the owner supplies it. The same approval starts
the selected background jobs after their access is ready. Show the owner’s
stage and reported progress. Skip current indexes and show existing jobs in
progress. Keep a deferred rebuild with its update when access becomes available.
A changed target needs a fresh review. Keep an update pending while an affected
index owner is unavailable.

Keep review handles and selection in memory only. Preserve partial results and
stop on changed or expired review, authority replacement, rejection or uncertain
outcome. Cancellation stops future requests after the current request settles;
it does not undo completed access. Never replay a command or resume after
reconnection, dialog reopening or page reload. Checking current setup remains a
read-only action and does not infer permission from completed plugin updates.

Keep **Resume update setup** separate from the explicit **Check all setup**
action. Remember verified updated plugin IDs in browser-local storage scoped to
the Shell origin and Core home, including when the user chooses **Later** or
reloads. This is a disposable navigation hint, never cached readiness or approval.
If a reviewed removal drops a plugin's last tool from a profile, keep that
profile's ID with the update hint until Core verifies its current permissions.
An absent hint must not silently turn an update review into a full setup scan.
An activated plugin's **Review update setup** action also permits checking an
earlier update whose browser hint is unavailable. Show required reviews first
and unavailable checks separately; unavailable checks are not requests for more
permission. Connection review must make retained credential references clear
without claiming that a referenced secret has been verified in the vault.

## Overview, health, and recovery

Overview should show useful facts and standard charts, without developer-facing
projection commentary. Daily token consumption uses an AreaChart, initially
covering 30 days, with period selection through the chart-options treatment.
Only show consumption actually reported by providers through native statistics;
missing reporting is not zero usage and these figures are not a billing promise.
Tooltips explain labels and units without turning the page into a manual.

Health uses the shared key/value presentation. Failures have a red badge, not
just a red word. Warnings use the standard alert and identify the affected
plugin/check and the actionable cause. Put “Operational status (N issues)” next
to Refresh node health, outside the warning. Count operational issues from their
own projection; do not assume that count equals failed health checks. Recovery
links should open the relevant item or sub-tab, not leave users to search.

Permission, setup, indexing readiness, and operational failure are distinct
states. Do not send users to approve a nonexistent pending request when a route,
plugin release, or index generation is unavailable. Routine refresh must not
flash a warning or overwrite a newer result with a stale response. After a
successful permission change, refresh dependent state so users do not need a
full-page reload. Retain drafts and selections through recoverable read errors.

Reindexing is an explicit operation with a time/usage explanation, standard
progress, and useful textual status. Offer it wherever the user changes the
embedding target through supported flows. Once it finishes, a pre-start “Later”
action becomes “Close”. An uncertain external outcome must remain uncertain;
never silently retry an embedding call. An explicit discard-and-rebuild action
preserves failure history and explains that a new attempt may repeat model work.

## Conversation and composer

- Keep the composer compact. Remove the redundant “Profile ready.” label. Start
  with two visible text lines and grow with actual content, including wrapping,
  up to eight lines before scrolling. Minimize the gap above the bottom controls.
- Attach is on the left, followed by the Kobalte profile dropdown; Submit is on
  the right. Their icons are precisely centered in circular controls.
- Pasting files or images into the composer uses the same local import, limits,
  previews, and profile checks as Attach. Only browser-provided file payloads
  are imported; accompanying clipboard names/URLs do not become prompt text.
  Ordinary text paste remains native. Do not read the clipboard in the
  background, fetch pasted image URLs, or treat local path text as file access.
- Put contextual warnings immediately above the relevant composer, centered
  horizontally. Include the primary recovery action inside the warning and
  navigate to the correct settings sub-tab. A plain error label is insufficient.
- Routine tool-catalog expiry stays quiet. Send uses its existing tool check,
  with compact “Checking tools…” feedback while preparing. Show the attention
  panel for required permissions, changed tools, required inputs or failed
  preparation; an expired read must not erase an unresolved problem. Loading,
  typing and idle time add no discovery or polling, and Send reuses any pending
  permission read instead of starting a duplicate.
- Profile authorization uses one collapsible “Authorization required” panel
  containing the explanation and a primary filled authorization action. Avoid
  a second nested panel. Authorizing must not imply submitting a conversation.
- Message metadata and actions are small, quiet, unfilled, and close to the
  message. Reveal them on hover/focus while retaining touch access. Show time,
  model, token usage, and other useful facts only when actually available.
- Replace the repetitive successful “State completed” label with
  `Worked for <duration>` derived from the job. Clicking it reveals the real activity history.
  Failure, interruption, and uncertain outcomes must still be communicated.
- Show the job's reported model-token total beside its elapsed-time label, with
  input/output counts and call coverage inside the same disclosure. Partial
  reporting uses `+ tokens`; missing usage is unavailable, never a fabricated
  zero. Running totals say “so far”. These are observed inference tokens across
  the job's model calls, not monetary cost or unrelated routing/embedding usage.
- Keep tool outcomes in that same header and disclosure. The collapsed row shows
  concise tool counts or an explicit uncertain/unavailable/refresh-needed state;
  use a quiet warning accent with text for unsuccessful or unresolved activity.
  Expanding the header reveals token details, tool receipts and their read-only
  refresh/pagination controls, then the activity timeline. Avoid a second tool
  disclosure or a nested card. Preserve expansion and keyboard focus through
  background refreshes; omit verified empty completed tool activity.
- In a new empty conversation, center the composer vertically and horizontally.
  Enter the spatial arrangement only after a first turn and real semantic
  particles are available; animate the composer toward the bottom right. Do not
  override an explicit disabled/safe-mode preference or repeatedly move the
  composer as background reads refresh.
- Returning to an open view retains its loaded Profile, conversation and semantic
  particles. Revalidate changed projections in the background without replaying
  loading skeletons. Retained stale particles must be visibly labelled and have
  their navigation, actions and media fenced until current results arrive.
- Generic failures of optional related-item reads use a quiet info icon, never
  a composer alert. Place it in the related-card footer when that footer is visible,
  otherwise at the left of the related-items panel; the conversation owner keeps
  a composer-adjacent fallback when the spatial enhancement is absent. Its tooltip
  names the affected lane, for example “Related records unavailable”. Clicking
  opens the standard dialog with the current explanation and an explicit refresh
  for that lane only. Disable refresh while it is pending. Keep the failure
  inspectable through refresh without treating it as a new failure or recovery.
  The five-second presentation grace remains: recovery before it ends produces
  no icon, and an unannounced old failure stays quiet during its replacement read.
  Track conversations and records independently and discard view-owned timers
  on disposal. Known permission, source setup and indexing problems remain
  immediately actionable warnings. Presentation never authorizes another request.
- Distinguish incomplete coverage from a failed check. Exact owner-reported
  query contention, indexing in progress, or proved source refresh pending
  belongs in the spatial Related disclosure or related-card footer, with an
  explicit refresh action. Routine updates never add a status strip or an empty
  result count at or above the composer, including with no results or collapsed
  particles. Keep successful sources visible and preserve incomplete coverage
  without claiming it is complete. A mixed response does not permit
  automatic repetition of its already dispatched queries. Generic query failures
  use the quiet details control and explicit refresh; offer Review indexing
  only when an owner-defined indexing problem actually requires attention.

## Themes, assets, and verification

Use theme tokens and the existing theme owner, including for portals. “A touch
of glass” enables a visible blur on dialog backdrops as well as the intended
translucent surfaces. Glass-off keeps the ordinary non-blurred treatment. Keep
scrim dimming distinct from panel translucency, and maintain legibility in every
skin. Diagnose ownership and clipping before introducing a skin-specific patch.

The base light of the full spatial scene comes from `--spatial-hologram`,
which each skin sets through `--br-spatial-hologram` and which falls back to
the accent. Role tints still tell user from assistant branes, but each skin
sets them through `--br-spatial-user` and `--br-spatial-assistant` as soft
members of the hologram's family. `--spatial-attention` marks approval waits,
tool beads, the live hand and cancellation. The globe, idle rings, glows
and ordinals use the hologram color. Selecting a satellite lights its path
and both ends in warm ivory. A separate cyan path follows hover. The light
skin uses darker tones for both so the routes remain visible. The active
paths stay sharp from end to end as the surrounding scene goes out of focus.
Semantic links thin with depth beyond the end the eye is on, so distant
relations read as hairlines. Decorative
scene furniture (the globe shell, rings, glows and link pulses) is named
`spatial-atmosphere:*`, is never pickable, never depends on semantic results,
and must never be mistaken for a semantic particle. The full scene is never
dead-still: when no other motion requests a frame, a bounded heartbeat
(about 30 fps) keeps the globe turning and the rings precessing. It pauses
while the document or the pane is hidden, never runs under reduced motion,
and the reader overlay keeps the older rule that a still scene requests no
frames. Light behaves like light: on the WebGPU backend a bloom pass makes
the few "hot" materials (live run rings, an active provider's glow, the globe
core) shine while ordinary lines stay crisp, and on dark skins exponential
fog fades far elements toward the backdrop (light skins get no fog: additive
light cannot fade toward white without vanishing); the WebGL fallback renders
the same scene without bloom. Rings are closed `THREE.Line` strips, because the WebGPU
renderer rejects `LineLoop`. Card dimensions, CSS3D transforms, picking and
layout radii are owned by the scene modules and are not restyled.

Three data-bearing layers sit beside the decoration and show only facts the
Agentic view already holds, reduced through the same-realm spatial seam
(`getTurnFacts`, `getProviderBodies`): no prompt text, tool arguments,
results, secrets or context selection cross it.

- **Provider bodies** place every provider bound to the current Profile by
  Core's `dataEgressClass`: `none`/`local_process` ride the orrery ring,
  `local_network`/`user_owned_remote` take the middle orbit, and external
  providers hang overhead on a tether. The facts come from the run authority
  inspection or, for a Tool Profile, from the grant review the composer
  already holds joined with the saved profile's provider identity. Labels
  state Core's egress class, authority state and (when reported) provider
  class verbatim; nothing is inferred from a plugin name or endpoint. A
  tether pulses only while a live turn is bound to that provider.
- **Provenance threads** appear on hover or selection: a reply to its prompt,
  the message to the provider that produced it, and one amber bead per tool
  attempt the browser observed. They never claim which earlier messages the
  model saw, because that selection is not a fact the Shell holds.
- **The frame loop draws on demand.** The full scene heartbeats at thirty
  frames a second for ambient motion only while someone is there: it pauses
  while the page or pane is hidden, never runs under reduced motion, and
  after ninety seconds without pointer, wheel or key input it rests, with the
  idle orbit resting too, so a scene nobody is looking at costs nothing. The
  next input, or the page coming back into view, wakes it.
- **Run gyroscopes** ring the live result card while Core reports a turn as
  queued or running; this is the one layer allowed to keep the frame loop
  alive on its own. The rings spin and their axes precess; a ticked reticle
  advances one notch per observed tool event; a scan line crosses the card
  being worked on; a beam with a travelling pulse joins the card to the
  provider body serving the turn, and a bare mono readout shows the time
  elapsed since Core started it. Waiting for an approval turns the outer
  ring amber, and `outcome_unknown` freezes into a single dashed ring that
  stays until Core settles the turn. Reduced motion keeps every ring still.
  Panes carry a slow scan band and a faint brightness waver in CSS, so
  projected light never looks perfectly steady; both stop under reduced
  motion.
- **HUD callouts** snap a bracket reticle onto the hovered, else selected,
  card. Hovering a card or a related particle also leads a line to a compact
  telemetry plate, smaller than the card it annotates, its body solid so the
  lines crossing the scene stay behind it, one mono line per fact and no
  title: position and state (`03 · PROMPT · COMPLETED`), pairing
  and turn timing (`→ 04 · TURN 9.2 S · 15:39`, or `TURN 0:45 LIVE`), the
  provider route with its egress class, tool attempts by name and outcome,
  outputs (artifacts, attachments, approval waits, failure codes), and how
  many related particles anchor to the message with the strongest score and
  its source. A particle's plate states its kind, source, similarity and
  anchoring messages, and what it carries. A selection alone shows only the
  bracket, because the inspector owns the details; a line with nothing to
  say is left out, and nothing on the plate is inferred.
- **Related-brane callouts** bring ranked results to the thing you hover.
  The rail uses the side of the card with room and keeps the plates inside
  the viewport, clear of the inspector. When space runs out, an overflow
  control advances through the remaining results. Each plate lifts off from its brane, deep in the
  scene, and glides to its slot in a third of a second, strongest first,
  keeping a thin tether to the brane's corner so the relation stays visible
  in depth; once the last plate has landed the tethers settle to a faint
  trace, since the lit relation edges already draw the same connections.
  Reduced motion shows the stack in place with its traces. Each plate is a
  target: a hover survives a short grace so the pointer can cross the gap
  from the brane to the rail, hovering a plate keeps the stack, rests the
  other plates and brightens its tether, and a click selects the brane it
  stands for exactly as clicking that brane in the scene would. A
  plate has two lines: the score with the message's ordinal and role
  (`0.93 · 02 · YOU`) or with the particle's kind and source
  (`0.85 · RESPONSE · SIMPLE CRM`), then the brane's own lead line. They are
  hover-only like the telemetry plate, and every line is the brane's own
  text or a projection fact. Both plates show detail by their size on
  screen: narrower than about 170 px they keep their first two lines, wider
  than about 210 px the related plates add the brane's own telemetry, with
  the gap between so a drifting camera never makes them flicker.
- **Kind symbology.** A particle's card carries a glyph before its eyebrow
  in its own colour: a point for a message, a square for a module's record,
  a ring for another source. Shape carries the class so colour stays free
  for role and attention, and the bracket reticle on a record wears a tick
  off its top-right corner, the cue that it opens a native dialog. Hovering
  a record also threads it to the module card it came from, the way a reply
  threads to its provider.
- **Source focus.** Opening a source shows up to eight items at a time.
  Beneath the compass, the list shows the source title and the text of each
  message, with its speaker on a separate line. Long text wraps and the list
  scrolls. Page controls appear when the loaded group spans multiple pages.
  On the last page, “Load more related items” appears when more results can be fetched. New results join
  the group without reordering surviving items. Existing source bearings
  stay stable as sources arrive. Opening an item pins its inspector while
  the pointer moves. Closing the inspector returns to that source page and
  restores the viewing angle, pan and zoom.
- **Targeting keys.** In a focused source, Left and Right move through its
  items. Page Up and Page Down move between pages. Enter opens the target.
  Escape steps back from the item to its source, then to the overview.
  Typing fields and modifier chords keep their ordinary behavior.
- **Orbit ticks.** Every cluster ring carries a tick at each of its branes'
  bearings, and the shell wears a degree scale in the horizontal plane, a
  longer tick every thirty degrees with zero toward +Z, which is where the
  readout's azimuth reads 000°. Both are drawn from positions the layout
  already holds and stay still while the rings turn.
- **Refresh flicker.** When a projection update rebuilds a tile's words or a
  particle's card, it flickers once and settles, so change is visible
  without ambient noise. Off under reduced motion.
- **Arrival ripples.** A message that has just landed in the scene spreads
  one ring from its card that grows and dies away. It answers only a real
  arrival, a primary the projection did not hold a moment ago; the first
  projection is the baseline, and nothing spreads without animation.
- **Scene controls.** The scene opens in the sphere layout. The upper-right
  toolbar has an exit icon to return to the conversation and a plus icon
  to open New record when record creation is available. Both buttons have
  accessible names and show their labels on hover or keyboard focus.
- **Interactive previews.** Selecting a message or record opens its available
  plugin card in the lower-right inspector. The card stays mounted in its
  original host, preserving chart filters and the camera position in 3D scenes.
  Expand opens the card full-screen. Escape returns from expansion to the
  inspector, then to the selected source. A native record preview keeps a
  visual tether to its record particle while it is open.
- **Lines build themselves.** The HUD leader, the related stack's rail and
  the instrument tether draw in from their origin over the same beat as the
  plate or view they belong to, segment by segment, and a stack tether grows
  out of its plate as the plate flies. Without animation every line is
  complete on its first frame. Instrument text, the readout, lamps, eyebrows,
  tiles and the canvas plates, takes one token, `--spatial-instrument-font`,
  which every skin points at B612, the open cockpit-screen face, self-hosted
  from the public folder with its licence beside it and the system mono
  stack behind it; the readout keeps tabular figures so its numbers hold
  still. The renderer waits briefly for the face before its first plates.
- **The annunciator.** Under the readout, one lamp per subsystem state Core
  reports, in a fixed order: `INDEX`, `GRANT`, `SRC`, `APPR`, `PROV`, `OUTC`.
  Off lamps are dim outlines; work in progress is lit in the hologram
  colour; only a state that needs a person is caution, in the scene's amber,
  and the compass ring takes the master caution with it. Each lamp's tooltip
  is the plain sentence behind it, and none of them infers a cause: the
  provider lamp reads the latest turn's own failure code, the outcome lamp a
  turn Core left unknown.
- **Index sweep.** While Core reports relevance work still pending for the
  view, a radar sweep turns around the globe and the readout says
  `indexing`; both stop the moment Core reports the work settled. The sweep
  never says what will be found, only that looking is still in progress.
- **The instrument frame** makes the scene read as a console rather than a
  picture. A readout in the top-left corner shows the camera's bearing around
  the orbit pivot (azimuth, elevation and distance, with a compass needle)
  and the counts of visible messages and related particles. The source counts
  include the current conversation, each distinct saved conversation represented
  by a related message, and each module represented by a matching record.
  Closing a workspace tab does not remove its saved conversation from related
  results. The renderer publishes the readout only when a displayed value changes and
  clears it in the reader; it is `aria-hidden` because it changes with every
  orbit step and repeats counts the reader and the Related dock already
  expose. Around the globe a billboarded chronometer dial carries one tick
  per rendered message in reading order (longer for replies, the newest lit);
  while Core reports a live turn a sweep hand runs from the newest tick on
  real elapsed time, one revolution per minute. Both are facts, never
  atmosphere: the dial is empty when there are no messages and the hand
  disappears when the turn settles.
- **Rack focus and lens texture** are the scene's optics, WebGPU only. Rack
  focus follows what the HUD frames (the hovered particle or card, else the
  selected card). A pinned satellite keeps its own focus region while the
  pointer moves to another target. The focus and
  every brane related to it (relations by similarity, plus the pairing
  prompt or reply) each project a soft screen-space island from their live
  footprints, and only what lies outside every island dissolves into a
  half-resolution blur. The CSS3D cards soften by the same falloff through
  `--spatial-focus-blur`, so the DOM and GPU layers read as one image, while
  the HUD and the callouts render in their own overlay pass composited after
  the optics and never blur. The scene is transparent and most of its light
  writes no depth, so a depth-based pass could not tell a link at the card's
  distance from the backdrop; the islands are projected from footprints
  instead and rack in or out over a third of a second (instantly under
  reduced motion). On dark skins a lens texture adds a faint chromatic
  fringe toward the edges, horizontal streaks drawn out of hot light, and
  static scanlines three device pixels apart; light skins keep a clean
  image, as with fog. WebGL renders without any of it.
- **Reactive particles** answer the pointer. Selecting a related particle
  holds its direct links and marks both ends. Hovering a different particle
  or message lights its own direct links while the selection stays visible.
  Where routes share an endpoint or an edge, the selected color wins.
  A scan pulse travels along hovered links when motion is enabled. Every
  semantic edge and provenance thread leaves as a lifted arc, perpendicular to its
  chord in the screen plane and bulging toward the camera's up, so links read
  as trajectories and crossings separate in height; an edge carries its
  similarity as light, the strongest full and the weakest under half. A
  bracket reticle
  snaps onto the hovered particle from slightly outside and holds, and stays
  on the selected particle while the inspector is open. Every edge and pulse
  is a real relation from the projection; nothing is drawn for a particle
  without one. Reduced motion keeps the lit edge and the reticle but shows no
  pulse and no snap. Entering the scene clears any preview the reader still
  held under the pointer, so it opens with nothing lit; a selection made in
  the reader is a deliberate act and stays. The Related dock item glows in step through the same
  hover state.

Message cards in the scene are glanceable tiles, not reading surfaces. A
tile carries no role label: the role is a glyph and a color (and stays in
the accessible name), a mono strip holds ordinal and clock time, and the
first phrase of the message itself is the visual title, with the rest
beneath it. A short message is a query strip lit from its leading edge, a
message that is essentially an image leads with the image, and everything
else is a pane; tile heights follow their content and feed the layout as
measured footprints. A prompt docks onto the top edge of the reply Core
produced for it, so one turn reads as one tile; the pairing follows the
turn facts alone and a prompt without a durable reply stays on its own.
Reading happens in the inspector: who and when in a
mono eyebrow with the role's glyph, the picture first when the message is
one, one headline that the body never repeats, Core's facts about the
message and its turn as chips, a one-line note on why a related item is
here (the relevance provider and a compact conversation id, never a raw
UUID row), and one action bar. A thumbnail, or a file row beneath the text,
opens the conversation's own file preview dialog for that exact artifact —
the same dialog, renderers and download path the reader uses, reached
through the surface seam under the media lane's freshness fence; a related
message's file opens from its own conversation without leaving the scene.
For files acquired during a run, the current reply also offers “Preview
acquired file” or “Preview acquired files.” The conversation opens its
viewer at the first eligible file from that turn. Closing it returns to the
spatial view. “Show in conversation” opens the reply in the reader.
Selecting an assistant reply in the current conversation also brings its
existing interactive card into the lower-right inspector. When a turn has
several cards, the chooser identifies its tool results and files. The
inspector reuses the conversation's card, including its current filters,
file face and access controls. Selecting a user message with an attached
file can show its existing file card when the attachment version matches.
Returning to the source leaves the plugin's frame in place. Hovering shows
the message excerpt. A selected record with an available interactive view
offers “Open interactive view” and uses the same access review as the reader.
Excerpts are plain words everywhere: markdown syntax is stripped before any
tile, pane, dock item or panel shows them. In the full scene a click selects and reads a
particle in place; leaving the scene for its conversation ("Open
conversation" for a related message, "Show in conversation" for a current
one) is the inspector's one explicit action, never a side effect of a click.
The Related list is a horizontal dock of compact items linked to their
particles, so hovering on either side previews the same thing.

The non-spatial related cards use one continuous theme surface. Message and
record cards lead with their content: a compact toolbar on the card's top edge
holds the size menu and a 28-pixel UIKit/Kobalte ellipsis menu; it appears on
hover or keyboard focus, stays while either menu is open, and always shows on
touch screens. Its buttons stay opaque on hover, so the card's edge never shows
through them. Their bottom row pairs the card's kind with quick usefulness
feedback, and messages echo the conversation: replies carry the Branespace mark,
the person's own messages carry no label and take the user-bubble fill, and
records keep their type name. The card face carries no age or score: the
ellipsis menu ends with a quiet note, which also describes the menu, stating
when the message was written or the record updated and the strongest declared
cosine score rounded down to two decimals, as in "Written 7 days ago ·
Relevance 0.83", so a card stays visible at the relevance cutoff its score
reads. The note is worked out as the menu opens, so its age is current. A card
reached by several relations states the strongest score among them, compared
exactly. A card without complete cosine evidence states no score, and an
unreadable time, or one more than a minute ahead, states no age. Interactive
app cards keep their titled header with
the same size and ellipsis menus. When two or more interactive cards are
visible, a six-dot grip beside Card size moves a card to another card’s slot.
Drag onto the destination card, select the two grips in turn, or use the arrow
keys on a focused grip. Escape cancels a pending move. The browser remembers
the order for that conversation. Moving a card keeps its chosen size, mounted
interface, and current preview face. Message text, thumbnails and file tiles sit
directly on that surface without inset background panels, in both light and
dark skins. Keep the content preview readable without repeating its lead: the
lead runs into the rest of the excerpt as one paragraph under one clamp, and it
may run on to its sentence or clause end (up to 160 characters) rather than stop
mid-phrase; with no such end it backs off a dangling word such as "of". A
stale or updating card keeps its label as a small chip on the top edge. Cards
fade in when they appear or return after filtering, but only where the browser
can move cards without re-inserting them, so reordering never replays it;
reduced motion turns it off.
Clicking a message's text opens its source conversation at that exact
message. Thumbnails and file tiles are separate keyboard-accessible buttons:
they open the existing file preview dialog in place, without navigating, and
return focus when closed. Message menus offer the same actions. Safe-raster
thumbnails lead image-bearing cards and preserve the whole image at a fixed,
bounded height, so the grid can measure cards before images load. A card's
only image narrows to its own width and its only file becomes a compact named
chip; several attachments share equal columns as compact named tiles, with
content loaded only on explicit preview. Related
user attachments require Core-proved first appearance; inherited
or unproved context images are omitted. Menus close when a card is hidden,
removed, stale, or its workspace becomes inactive. Interactive app cards use the
same menu for expansion, closing and access revocation, retain their frames,
and fit the consent preview to its content before opening an interface.
Beside every card's ellipsis menu, a size menu offers Compact, Regular, Tall,
Wide and Large for message, image, record and interactive app cards, each with
a small footprint glyph. Compact keeps one line and a small thumbnail; Tall
shows the whole excerpt and gives images and frames more height (a wide image
grows only as far as its column allows); Wide and Large span the reader panel's
columns, and Large also adds the height. The ellipsis menu repeats the same
choices in a Size submenu. On message and record cards a corner grip, shown on
hover, resizes the card live as the pointer moves, snapping between the sizes:
where the grid has two columns, across a third of its width changes columns, and
each full 56 pixels down or up changes the height one step (Wide and Large have
no Compact height). The grid reflows around the card and scrolls to keep it in
view. A pill names the size it shows; releasing the pointer anywhere keeps it
and never opens the card, and Escape, leaving the window, or moving back to the
start leaves the card exactly as it was, including following the Compact cards
switch. A Ctrl+click never starts a drag, and no context menu opens during one.
The grip is
pointer-only; keyboards use the size menu. App cards have no grip, because their
frame would take the drag. A size applies in place: it keeps content and
frames mounted and preserves card order. Each card retains its own size while
filtering or reordering the grid. Fullscreen expansion retains that choice when
collapsed; the size menu and the Size submenu are available only in the inline
non-spatial presentation.

The reader's related-card grid uses a compact left rail for entering spatial
mode, creating records, revealing feedback-hidden items, and adjusting relevance.
Its buttons and a short relevance slider sit together in one floating pill,
drawn once behind ghost buttons and sized to the controls that are present; no
divider line separates the rail from the cards. In the
dedicated grid the pill also holds a Compact cards switch: it shows every card
without a chosen size as Compact, app cards included, and their size menus say
so; a chosen size, Regular included, keeps its own. Like the relevance
threshold, the switch is local to the view.
Its New record action uses the shared UIKit/Kobalte dropdown: a plus-icon trigger
and one compact top-level item per plugin with current create declarations.
Each plugin opens a submenu containing its own create actions. Group by plugin
identity and display the installed plugin name; reuse the Shell's loaded inventory.
Both menu levels use portalled popups bounded to the viewport and standard hover,
keyboard and focus behavior. Selecting an action opens the existing create form;
closing it returns focus to the New record trigger.
The rail remains visible in empty, loading, and manually collapsed states.
Its top Show/Hide particles toggle returns the card area's space to the conversation
without discarding loaded cards, mini-app state, or the local relevance threshold.
Showing particles restores automatic presentation; hiding them stays local to the
view through background refreshes and spatial-mode round trips. Before the first
real results, the toggle explains that particles will appear automatically.
Only actionable recovery controls belong above the composer while the particle
field is collapsed. Routine indexing and source updates remain in the related-items
presentation and never add a composer strip.
The related-items info button stays in the left rail directly below the relevance
slider, including while the particle field is collapsed. Its tooltip and details
dialog remain available without adding a row above the composer.
A compact circular indicator reports active relevance work, with a status tooltip
available on hover and keyboard focus. Use indeterminate progress while the owner
does not supply numeric completion; do not invent a percentage.
Controls have accessible names and tooltips. At the bottom of the cards, keep one
compact, left-aligned footer: a short result count, a details control, and small
refresh/load-more icon buttons only when those actions apply. Hide exhausted
pagination instead of showing a disabled “all shown” button; return focus to the
count when the final load-more control disappears. Keep an inline “Incomplete”
label while source checks remain pending. The details control opens a UIKit dialog
with the full loaded/matching counts, unscored-item explanation and pending-source
coverage. Opening details does not initiate reads or refreshes.
The UIKit/Kobalte **Minimum relevance** slider is
vertical, increases upward, and exposes its current value in a tooltip on hover
or keyboard focus. It starts at **0.64**, is local to that view, and
filters loaded cards immediately without querying, reloading, or changing Agent
context. Only explicitly declared cosine evidence qualifies; ordinal ranks and
feedback-adjusted priorities are not cosine values. Retain cards with missing or
unqualified contributions and state their count in the footer's details. With several
qualified contributions, retain a card if any reaches the cutoff; never average
scores or reorder results. Preserve the slider and explicit loading of more
results when no loaded card matches. This filter does not alter the full spatial
scene or the provider's whole-conversation matching scope.

Confirmed **Strong** negative feedback hides that exact related item in the
assessed conversation until the feedback changes or is undone. Show a compact
**Hidden by feedback (N)** control to reveal hidden items and their existing
feedback controls. This is separate from the Minimum cosine filter and provider
rank: weaker negatives lower priority according to the provider, while the
strong visibility choice is local to that conversation and target version.
Do not hide from optimistic, stale or uncertain feedback. Preserve the existing
items and their order when temporarily revealing them; never turn a hide into
deletion or Agent-context selection.

Apply this feedback visibility in both the reader's related cards and the full
scene's related particles and dock. An independently opened interactive view
stays open until explicitly closed; hiding its suggestion does not discard a
draft or change its source authority.

Plugin-owned interactive views belong in the Related area beside semantic
cards. Keep opened views in stable containers so ranking refreshes, filtering
and expansion cannot reload their frames or discard local controls and drafts.
The trusted host owns the title, attribution, consent, expansion, close and
revocation controls; the plugin owns the chart, table or workflow inside the
frame. Existing CRUD card actions remain available. Opening a view does not
approve a mutation, and a report card must state
snapshot and partial-result coverage rather than imply live or complete data.
For a related type whose only reading interface is contextual, the Shell may
offer the highest-ranked visible candidate directly as a trusted consent card.
It reads no record and loads no executable view before the existing renderer
consent. Offer at most one automatically, respect the three-view limit, do not
steal focus, and remember explicit dismissal for that conversation. Feedback
visibility applies before making the offer.

Completed tool-result views use the same stable Related region. Their offers
come from exact completed tool provenance in the selected conversation, so a
semantic cutoff must not hide them. Show only a small capture datetime beside
the card title, without a separate attribution row or routine footer caption.
Keep loading, failure and unsaved-preference statuses visible when applicable.
Open eligible verified result views automatically, and describe retained
rows as a snapshot. Grouping, filtering and sorting are local interactions.
Respect the shared three-open-view limit. Close releases the renderer and leaves
a compact particle with an explicit Open action. **Revoke automatic view** closes
that particle's frame and saves a browser-local opt-out for its conversation and
result. The old **Allow and open interactive view** button then opens it manually;
**Enable automatic view** restores automatic opening. Do not remount a closed or
failed view on polling, steal focus, or load frames before feedback is known.
Use the existing contextual feedback controls and
shared Hidden by feedback reveal/undo mechanism for these immutable results. A
confirmed Strong negative hides the result and closes its read-only renderer;
revealing it restores the card without automatically reopening the frame.
The original captured binding and the exact current renderer scope every mount.
A compatible update automatically displays the same captured rows in the
updated chart while respecting the particle's existing opt-out. Ordinary
settings saves preserve the snapshot; changing today's selected source cannot
retarget its captured rows. A renderer release change destroys the old frame;
the per-particle opt-out survives it. Unreadable browser preferences require
manual opening; report an unsaved preference while applying it on this page.
Live record views reconcile actual source authority and permissions on refresh,
preserving frames and drafts when only a settings revision changes. Existing
record cards and CRUD controls keep their own semantics.

Use the canonical [brand assets](../../../../../shell/web/README.md#brand-assets)
and preserve their proportions and original colors.

For a change, check the affected real interface and the smallest relevant tests:
normal, empty, loading, failed, disabled, and recovered states as applicable.
Check keyboard focus, narrow/touch layouts, tooltip clipping, and relevant
theme/glass settings. Test motion preferences when animation changes. Verify
that rendering and opening a dialog do not initiate effects or grant authority.
Do not turn a minor visual change into a release-qualification run.

Useful implementation starting points:

- [DialogWindow](../components/overlays/dialog/dialog-window.tsx) and
  [imperative dialog owner](../components/overlays/dialog/dialog-controller.tsx).
- [Shared Shell controls](../../host/ui/UiPrimitives.tsx) and
  [imperative tooltip adapter](../../host/ui/tooltipOverlay.ts).
- [Composer](../components/conversation/message-composer.tsx),
  [profile read warning](../../modules/agentic/profiles/ProfileLoadNotice.tsx), and
  [System menu](../../host/app/SystemMenu.tsx).
- [Schema-driven module form](../../host/system/modules/ModuleSettingsForm.tsx)
  and [indexing dialog](../../host/indexing/IndexingDialog.tsx).

The original local UIKit examples under `dev/scratch_pads/brane_uikit` can be
useful design references when present, particularly charts and disclosure. They
are optional references, not a runtime dependency or a replacement for this
repository's shared components and current contracts.


### Prompt queue and current-job updates

While a conversation works, the composer stays writable. Send adds a prompt to
compact rows directly above the composer, without a heading or outer card.
Each row shows its order, a single-line prompt preview, concise state, an Edit
icon for pending prompts, and an Info icon. Info opens the shared UIKit dialog
with full text, current status, Move earlier/later, Remove and Pause/Resume
actions when applicable. Editing expands only that row. Paused-queue recovery
and failures remain visible outside the dialog. Core retains up to 16 pending inputs;
leaving the view does not stop their handoff. A Core restart pauses pending
work for review; Resume refreshes its trusted presenter before later admission.
Each prompt captures its exact Profile, Run controls and attachment versions.
Pause affects future handoffs; a starting turn may
already have been admitted. Rows show starting/running state and leave the queue
when their turns complete. Failed, cancelled or uncertain work pauses the queue
for explicit review, including routing that ends before a turn exists. A delayed
routing receipt preserves a follow-up draft and any newly pasted files.
When Core's queue is available, a routed prompt enters the same durable stack
even while idle. Its queue acknowledgement clears the composer before routing
finishes. Queue progress refreshes the canonical conversation and reconnects its
turn stream, including when a queued turn finishes between reads; no manual page
refresh is required. Unchanged queue reads leave the transcript in place.
Held inputs offer Copy to composer and Remove; Resume never
replays a held input.

**Steer current job** appears only when Core reports a supported active function-
tool contract, including the actual executable target of a router. It accepts
text updates for the next model call; newly attached files use the later-turn
queue. Updates are ordinary user context and cannot approve a tool, change the
Run budget or interrupt a tool already in flight. A late update remains held for
review if no later model call consumes it. Basic Inference and unsupported loops
offer queueing only. Pending content is durable intent, not a fabricated tool
result or an accepted conversation turn.
