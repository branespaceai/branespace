# UIKit integration (R&D)

For current presentation conventions, read the
[Web Shell UX guide](../../shell/web/src/brane_uikit/docs/web-shell-ux.md).
This migration log retains historical implementation notes and checks; those
checks are not fresh verification or release qualification of the current tree.

Canonical source: `shell/web/src/brane_uikit`, adopted from the supplied branespace UIKit
0.2.0 source project. Its `entry/index.ts` and ordered `entry/styles.css` are
available as `@brane-uikit` and `@brane-uikit/styles.css`. Internal imports stay
relative. Lab bootstrap, examples, preferences and simulated behavior are excluded.

Presentation depends on UIKit, which depends on SolidJS/Kobalte/browser APIs.
Controllers still depend on the existing Shell contracts. No Python, HTTP or
plugin contract changes are part of this migration. Independent plugin frames
retain their verified assets and their own document styles.

## Migration inventory

Every row includes loading, empty, disabled, error and conditional states.
Existing stable DOM hooks are retained when controllers or spatial consumers
use them; CSS class names alone do not confer application authority.

| Area / presentation owner | UIKit composition | Contracts to retain | Retire |
| --- | --- | --- | --- |
| Bootstrap, recovery, developer console (`bootstrap`, `host/app`) | Document theme, alerts, controls | Fragment erasure, pairing, authority locks, diagnostics | Global reset and legacy palettes |
| Product frame and System menu (`host/app/SurfaceHost`) | Matte surfaces, buttons, menu recipes | Selected views, shortcuts, theme persistence, no remount | Glows, background grid, theme overrides |
| Workspace tabs, navigation, archive, rename (`host/workspace`) | Tabs, buttons, dialog/menu recipes | View lifetime, selection, rename/archive recovery | Independent control skins |
| System overview/health/operational status (`host/system/status`, `host/operational`) | Cards, badges, alerts, progress | Actual counts, explicit unknown/failure and recovery | Neon dashboard materials |
| Plugins, registries, skills (`host/system/plugins`, `skills`) | Cards, fields, menu/dialog controls | Exact release actions, idempotency, uncertainty | Duplicate card and action appearance |
| Profiles, Memory, settings (`host/system/profiles`, `memory`, `settings`) | Fields, choices, dialogs | Drafts, exact revision saves, defaults, permissions | Legacy field/selection recipes |
| Connections, OAuth, browser pairing, permissions, record authorities | Fields, alerts, review dialogs | Separate consent, safe values, lifecycle locks | Independent form skins |
| Onboarding and registry setup (`host/onboarding`) | Steps, fields, actions | Real probe/apply flow, secrets custody, recovery | Setup palette and button variants |
| Shared generated forms (`host/system/modules`, `recordPresentations`) | Native UIKit field recipes | Schema values, validation, host-owned writes | Generated native control appearance |
| Hosted modules and plugin consent (`host/pluginViews`, `system/composition`) | Host frame, consent and status recipes | Isolation, port/disposal and verified-byte boundary | Shell frame skin only; retain plugin CSS |
| Conversation composer/messages (`modules/agentic`) | UIKit conversation recipes | DOM ownership, draft/send/stop/IME, real files, Markdown, streaming, copy, provenance | Competing message and composer skin |
| Conversation approvals/artifact viewers/skills/tools | Dialogs, fields, alerts, badges | One-use approvals, cancellation, attachment processing | Ad hoc popup/control appearance |
| Spatial workspace, HUD, related cards (`modules/spatial`) | Token-driven chrome and controls | Renderer, coordinates, picking, resize, message/artifact IDs | Literal palette and DOM control skins |
| Shared async controls, notifications, tooltips (`host/ui`) | UIKit recipes with existing lifecycle | Error semantics, focus return, clipping, cleanup | Duplicate appearance; retain shared DOM behavior where needed |

## Baseline

- Clean working tree before changes.
- `npm --prefix shell/web run typecheck`: passed.
- Focused interaction baseline: 11 files / 109 tests passed.
- `npm --prefix shell/web run build`: passed; existing >500 kB chunk warnings.
- Source structure: no mixed directories, >15-entry directories or >1,000-line
  source files under `src` before changes.
- Existing lab on port 5173 was inspected separately. Actual Shell baseline is
  served through `serving/server.mjs` on port 4174 with a disposable Core home.

## Ownership

The document owns `.br-uikit` so portals inherit the same theme. The Shell owns
initial preference loading and persistence. UIKit never reads storage. The
existing `branespace.shell.theme.v1` slot now stores appearance; dark migrates to
Lunar and light/Windows 98 to Pearl. System follows the OS. Both densities,
optional glass and reduced motion are available in the existing System menu.

`index.html` links the single ordered stylesheet before any eager or lazy feature
CSS can register `br.layout`. A stylesheet import in the deferred bootstrap was
insufficient: Vite could load feature CSS first and reverse layer precedence.
Shell CSS now owns geometry, scrolling, spatial coordinates and domain state in
`br.layout`, consuming UIKit tokens directly. `themes.css`, `product-surface.css`,
legacy palette variables and the unscoped Highlight.js theme are removed.

SolidJS remains at 1.9.13 and is deduplicated. Only the approved Kobalte 0.13.14
dependency was added. Existing imperative controllers retain their DOM ownership:
the conversation uses UIKit message/composer recipes and its shortcut helper,
without replacing real imports, streaming or the 16,384-character shell limit.
Native file pickers and printing remain browser-owned. Shell windows now use
the shared Kobalte `DialogWindow`; caller-owned action and cancellation rules
remain intact. The dialog standardization below supersedes the historical
native-dialog implementation notes in earlier migration entries.

Host-discovered UIKit corrections live in the canonical tree: native select,
choice, range and dialog recipes; explicit notice tones; native ARIA-selected
tabs (including forced colors); hidden-state precedence; and a slightly darker
Pearl muted-text token to reach 4.5:1 on its text surfaces. The obsolete SVG
`focusable` prop was removed for host Solid typings. Shell fixes include readable
menu glyphs in forced colors, touch/IME/repeat-safe send shortcuts and refreshing
pending attachment chips after removal in a selected conversation.

Production-path testing also exposed a pre-existing proxy omission. The Node
server now authors `Branespace-Shell-Host` after exact single-Host validation,
as required by [ADR-017](../adr/decisions/surfaces/ADR-017-web-shell-topology-proxy-and-browser-binding.md), replacing any caller-supplied claim. A real loopback
proxy test covers forwarding, spoof rejection and serving assets.

The `shell/web` build root contains only reviewed build metadata and child
directories; integration notes live in `docs/development`. Source directories
keep files or directories, at most 15 children and 1,000 lines.

## Validation and remaining runtime coverage

This is R&D integration evidence, not release qualification. All inventory areas
use the canonical presentation boundary. No backend or independent plugin source
was changed; no commit, push, release artifact or compatibility repin was made.

- `npm --prefix shell/web run typecheck`: passed.
- `npm --prefix shell/web run build`: passed, including host dependency checking.
  The main bootstrap chunk is about 994.6 kB / 246.2 kB gzip (baseline 984.5 /
  245.8 kB). Existing large-chunk warnings remain.
- `npm --prefix shell/web run test:interaction`: 181 files / 1,831 tests passed.
  This includes controllers, streaming/cancellation, attachments, previews,
  permissions, generated forms, view hosts, renderer geometry and proxy checks.
  Vite reports a missing source map in the installed TypeScript dependency;
  it does not fail the suite.
- `git diff --check` and a source tree audit: passed. The one canonical UIKit
  contains 79 files; no source directory or file exceeds the structural limits.

Actual Chrome review used the production server on port 4174 and a disposable
Core home on port 8776, not a simulated backend. It covered:

- Final fresh-tab load: 26 observed asset responses, no failed assets or network
  failures, and no console warnings/errors. This excludes the deliberate offline
  failure check described below.
- Lunar, Pearl, Eclipse; compact/comfortable; glass on/off; preference reload;
  theme changes preserving the current view and imported files.
- Desktop and 390 × 844 layouts; actual Chrome 200% zoom; keyboard Escape/focus
  return; nested dialogs; body-mounted menus; reduced motion, higher contrast
  and forced colors. Temporary browser overrides were reset after review.
- Plugin catalog/search, empty search, details and a real local skill creation;
  profile purpose choices, native category selection and cancelling a draft;
  empty/disabled Connections, permissions, profiles and onboarding states.
- Real two-file local import, progress/disabled controls, and removal of one
  pending file while preserving local artifact storage. The stale-chip defect
  was reproduced in a failing test before its correction. Opening a second
  conversation and returning to the first preserved its pending attachments.
- A deliberately offline settings read, semantic error and reconnect notice,
  recovery to real Core data, and preservation of the open view.
- Real spatial canvas initialization, sphere/helix switching and return to the
  DOM reader. This empty test home has no conversation-derived spatial objects.

The disposable source catalog lacks the Agentic Engine, model, computer, memory
and relevance provider runtimes; there is no saved run profile. Live model
send/stop/streaming, output preview/copy, populated spatial picking, tool
multiselection and provider-dependent configuration/consent flows therefore
remain unverified against real providers. Their existing interaction tests pass;
they are not substitutes for those live acceptance checks. No model credentials
or private user data were used. The existing browser-native rename prompt also
stalled Chrome automation; no successful live rename is claimed.

## Onboarding follow-up

The wizard now uses an icon-only close control, a title with frosted help, and
sequential Back/Next navigation without the progress sidebar. The info tooltips
explicitly opt into glass while respecting reduced-transparency, high-contrast,
and forced-color preferences. Missing local sources
and action errors use shared notices with recovery guidance.

Next checks the selected registry and presents its exact identity before a
separate confirmation saves it and advances. Existing enabled sources continue
directly. Changing the choice invalidates prior readiness; an uncertain write
refetches Core state without automatically replaying the mutation.

Focused verification: 82 tests in eight files passed, as did the Web Shell
build and typecheck. Chrome testing against a disposable home on Core port 8777
and Shell port 5174 confirmed registry persistence and advancement to inference,
plus desktop/mobile layout and keyboard help. Supplying the nested
`agentic_computer_resource_local/plugins` catalog removed the missing computer
provider warning. No provider credentials were entered and setup was not
completed on the user's home. The developer launch instructions now include
that required source root.

Commands and outcomes for this follow-up:

```sh
npm --prefix shell/web run test:interaction -- src/host/onboarding src/host/system/plugins/RegistryManager.interaction.test.tsx src/host/ui/UiPrimitives.interaction.test.tsx src/styles/foundation/tooltip-overlay-contract.test.ts src/host/appearance
npm --prefix shell/web run build
.venv/bin/python tools/repository/architecture_guard.py --check
git diff --check
```

All passed. Existing bundle-size and source-size warnings remain. The full
product suites and release qualification were not run for this bounded follow-up.
Chrome also confirmed the requested tooltip uses an 18px backdrop blur and
becomes opaque under reduced-transparency emulation; temporary overrides were
cleared and the isolated test servers were stopped.

### Inference provider table

The inference step uses a semantic table with UIKit checkboxes and expandable
provider rows. Each checked provider retains its own transient connection and
model draft. One selected provider is the initial default; the review step lists
all selected models. The explanatory note is part of the ordinary description.
Required fields use asterisks and inline errors, including URL and model
compatibility validation. Model selection uses the UIKit searchable combobox,
with its popup mounted inside the native dialog's top layer. Provider catalogs
retain their account-availability and adapter-compatibility classifications.

Finishing prepares additional connections through the existing Core operation,
applies the inference/embedding defaults once, and saves additional exact models
as model-only inference profiles through the existing preset contract. An exact
existing profile is reused. Embeddings can share any checked provider's connection.
Secrets remain transient and are cleared before writes; an uncertain result stops
the sequence and refreshes authoritative state without an automatic retry.
Failures after the default is saved are reported as partial completion.

R&D verification for this change:

```sh
npm --prefix shell/web run test:interaction -- src/host/onboarding src/bridge/onboarding/onboardingClient.test.ts
npm --prefix shell/web run build
.venv/bin/python -m unittest tests.integration.onboarding.test_multiple_inference_providers tests.integration.onboarding.test_first_run_runtime_expansion.FirstRunRuntimeExpansionTests.test_blank_http_node_prepares_openai_and_lists_models_without_restart tests.integration.onboarding.test_first_run_runtime_expansion.FirstRunRuntimeExpansionTests.test_blank_http_node_prepares_ollama_and_discovers_models_without_restart
.venv/bin/ruff check tests/integration/onboarding/test_multiple_inference_providers.py
.venv/bin/python tools/repository/test_tiers.py validate
.venv/bin/python tools/repository/architecture_guard.py --check
git diff --check
```

The 61 Shell interaction/bridge tests, three disposable Core HTTP integration
tests, build/typecheck, Ruff, test inventory validation, and repository checks passed. The integration test
saved both providers and exact profiles while preserving the selected initial
default in SQLite. Its model service and secret vault are test fixtures; it does
not contact cloud model services. The loopback fixture required execution outside
the filesystem/network sandbox. Chrome checks covered desktop and 390px layouts,
multiple selection, expand/collapse, inline errors, dropdown search, empty results,
and Escape dismissal. Viewport emulation was cleared afterward. No credentials
were entered or setup applied on the user's home. Live cloud account discovery,
real model execution, full product suites, and release qualification were not run.
Existing bundle-size and source-size warnings remain.

### Registry table and modal close

Found onboarding registries use the shared inventory table presentation with
Registry, Endpoint, Priority, Status, and Actions columns. The Actions menu keeps
the existing edit, enable/disable, browse, and confirmed removal operations.
Menus remain inside the native modal's top layer, outside the scrolling table;
the Actions column stays visible while the table scrolls on narrow screens.
Unused registry-card styles are removed.

Backdrop clicks leave onboarding open. Both the close icon and Escape request a
separate modal confirmation. Continue setup, or Escape within that confirmation,
returns to the current step with focus and drafts preserved. Confirmed closure
clears transient secrets. In-flight operations still prevent closing.

Focused R&D checks:

```sh
npm --prefix shell/web run test:interaction -- src/host/onboarding src/host/system/plugins/RegistryManager.interaction.test.tsx src/host/ui/UiPrimitives.interaction.test.tsx
npm --prefix shell/web run build
.venv/bin/python tools/repository/architecture_guard.py --check
git diff --check
```

All 88 interaction tests across seven files and the build/typecheck passed.
Architecture and diff checks passed, with bundle-size and source-size
warnings. Chrome checks against the running local app covered desktop and 390px
layouts, row menus, backdrop clicks on both dialogs, Escape, focus return,
confirmed closure, and reopening setup. Viewport emulation was cleared afterward.
No registry changes, credentials, or setup completion were submitted on the
user's home. Full product suites and release qualification were not run.

### Registry dropdown and catalog dialog

Onboarding registry rows omit the decorative source icon. Their action menu uses
the UIKit's Kobalte `DropdownMenu`, with read-only registry metadata in a Details
submenu. Both popups remain in the native dialog's top layer; the submenu can
overlap its anchor to remain visible on narrow screens. Menu Escape returns to
the row without requesting onboarding closure.

Browse catalog opens the shared registry catalog dialog used by Settings. Search,
loading, recoverable errors, and empty results stay inside that dialog. Closing
aborts pending catalog reads, ignores stale responses, returns focus to the row,
and preserves any unfinished inline registry edit. Catalog failures do not block
registry readiness. The UIKit menu separator also resets the native horizontal
rule border so Kobalte separators use the intended subtle color.

Focused R&D verification:

```sh
npm --prefix shell/web run test:interaction -- src/host/onboarding src/host/system/plugins/RegistryManager.interaction.test.tsx src/host/ui/UiPrimitives.interaction.test.tsx
npm --prefix shell/web run build
.venv/bin/python tools/repository/architecture_guard.py --check
git diff --check
```

All 93 interaction tests across seven files, build/typecheck, and repository
checks passed. Bundle-size and source-size warnings remain. Chrome checks against
the running local app covered desktop and 390px layouts, keyboard submenu
navigation, catalog search and empty results, Escape, and focus return. The real
local registry returned ten catalog entries; searching for Ollama returned one.
Viewport emulation was cleared afterward. No registry mutations, credentials, or
setup completion were submitted on the user's home. Full product suites and
release qualification were not run.

### Registry editor checkbox sizing

The registry editor's full-width input rule now targets `.br-input`, preserving
the UIKit checkbox's 16px size. Onboarding places its enabled checkbox on a
full-width row below display name and priority, matching the Settings editor.
Chrome verification confirmed the label stays inside the panel at desktop and
390px widths, label clicks toggle the checkbox, and Space toggles it back. The
original enabled state and normal viewport were restored without saving.

Focused R&D checks:

```sh
npm --prefix shell/web run test:interaction -- src/host/system/plugins/RegistryManager.interaction.test.tsx src/host/onboarding/wizard/OnboardingRegistry.interaction.test.tsx
npm --prefix shell/web run build
git diff --check
```

All 38 interaction tests, build/typecheck, and diff checks passed. The existing
bundle-size warning remains. Full product suites and release qualification were
not run for this layout fix.

### Inference model-fetch feedback

Inference provider buttons read "Fetch models" and show the shared circular
spinner inside the button while preparing their connection or fetching models.
The activity identifies its inference provider so automatic discovery uses the
same feedback and other providers do not show a spinner. The button reserves the
spinner's space, reports `aria-busy`, and prevents duplicate clicks. Inference
fetching no longer shows the linear activity panel above the step.

Focused R&D checks:

```sh
npm --prefix shell/web run test:interaction -- src/host/onboarding/providers/OnboardingProviders.interaction.test.tsx
npm --prefix shell/web run test:interaction -- src/host/onboarding
npm --prefix shell/web run build
git diff --check
```

The 12 provider tests and all 57 onboarding tests passed, including preparation,
automatic/manual discovery, provider-specific feedback, duplicate-click
prevention, and spinner cleanup after success or failure. Build/typecheck and
diff checks passed; the existing bundle-size warning remains. Chrome verified
automatic and manual model fetching with the configured OpenAI connection,
the circular spinner inside the button, no linear activity bar, and normal button
presentation after completion. No credentials were entered or setup applied.
Full product suites and release qualification were not run.

### Embedding provider setup

The third step now shares the inference provider table, searchable UIKit model
combobox, expandable options, required-field markers, and inline validators.
Multiple embedding providers can be selected, with one initial default. Each
provider retains its exact model independently; providers selected for inference
reuse that connection. Model help and vector metadata live in glass tooltips
beside the model label. At narrow widths the fetch action stacks below the model
control, keeping the table within its panel.

Automatic discovery, connection preparation, and manual fetching identify both
the model role and provider. Only the active row shows the circular spinner inside
"Fetch models"; model fetching does not show the linear activity panel. An empty
local catalog invalidates a stale model and offers recovery guidance. Failed
shared-connection preparation clears the secret draft and directs the user back
to Inference before continuing.

Review includes every selected model and marks both initial defaults. Finish
composes existing Core operations: shared connections are prepared once, the
initial defaults are applied once, and additional exact embedding models become
embedding target presets. Existing exact presets are reused. No vector metadata
or credentials enter preset documents. Partial completion and uncertain outcomes
remain visible without automatic write retries.

Focused R&D checks:

```sh
npm --prefix shell/web run test:interaction -- src/host/onboarding
npm --prefix shell/web run build
.venv/bin/python -m unittest tests.integration.onboarding.test_multiple_inference_providers
.venv/bin/ruff check tests/integration/onboarding/test_multiple_inference_providers.py
.venv/bin/python tools/repository/architecture_guard.py --check
git diff --check
```

All 69 onboarding tests, build/typecheck, Ruff, and diff checks passed. The
single disposable HTTP/storage integration test saved additional inference and
embedding profiles while preserving both initial defaults; it required loopback
fixture access outside the sandbox. The architecture check passed with existing
source-size warnings; the existing bundle-size warning remains. No affected
source exceeds 1,000 lines, and the onboarding directory retains 15 entries.

Chrome verification covered simultaneous selections, default switching,
collapse/expand retention, model search, glass help, manual fetching with an
in-button spinner and no linear bar, Escape closing the model picker before the wizard,
and review of every selected embedding profile. The table fits at 390px without horizontal overflow. The viewport was
restored and the wizard left on step three. Setup was not applied to the user's
home; persistence was exercised in the disposable integration fixture. Full
product suites and release qualification were not run.

### Model combobox outside dismissal

The shared inference/embedding model picker preserves outside focus when its
popup closes. Previously, Kobalte restored input focus after the exit animation,
which reopened the focus-triggered picker after clicks on blank surfaces.
The next open resets this dismissal state so ordinary selection and keyboard
focus behavior remain available.

Focused R&D checks:

```sh
npm --prefix shell/web run test:interaction -- src/host/onboarding
npm --prefix shell/web run build
git diff --check
```

All 73 onboarding tests and build/typecheck passed. The new outside-click
regressions failed on the old focus restoration behavior before the fix.
Chrome verified both steps after the real exit animation, including blank
dialog and backdrop clicks, focus transfer to other controls, model selection,
Escape, and Tab. Onboarding remains modal. Full product suites and release
qualification were not run; the existing bundle-size warning remains.

### Compact setup review

Review leads with the default inference model and default embedding model in a
compact key/value table. Each value displays the provider followed by its exact
model in parentheses on the same line, with natural wrapping at narrow widths.
A closed-by-default "All selected providers" disclosure expands a compact table
of every selected inference and embedding provider. Both tables retain the
local/cloud path, subtle row separators, and no outer border. Core components
sit on a transparent section with no secondary readiness heading. Tags show
component names, with their unchanged readiness details in glass tooltips
available on hover and keyboard focus.

Focused R&D checks:

```sh
npm --prefix shell/web run test:interaction -- src/host/onboarding/wizard/OnboardingWizard.interaction.test.tsx src/host/onboarding/wizard/OnboardingPermissions.interaction.test.tsx src/host/onboarding/providers/OnboardingInference.interaction.test.tsx
npm --prefix shell/web run build
git diff --check
```

All 40 focused tests and build/typecheck passed; the existing bundle-size warning
remains. Coverage includes both default selections, expanding all selected
providers, and updating a default after returning to an earlier step. Chrome
verified the four-selection review, inline model names, pointer/keyboard
disclosure controls, and the 390px layout without horizontal overflow. The
earlier tooltip hover/focus checks remain applicable. Setup was not applied.
Full product suites and release qualification were not run.

The regular collapse/expand trigger uses the shared UIKit
`br-button br-collapsible__trigger` recipe. Its trailing padding is `.875rem`
(14px at the default font size), defined in the collapsible component stylesheet.
The onboarding-specific trigger styling and zero-padding override were removed.
Chrome verified hover spacing and pointer/keyboard toggling. Build/typecheck,
`git diff --check`, and the focused review interaction test passed:

```sh
npm --prefix shell/web run test:interaction -- src/host/onboarding/providers/OnboardingInference.interaction.test.tsx -t 'reviews only the two defaults'
```

### Finish setup feedback

The final "Finish setup" action uses the shared async button with a circular
spinner and `aria-busy`. Its caption stays unchanged, and the button reserves
space for the spinner. The linear activity panel is hidden while applying setup;
the button stays busy through the authoritative status refresh and prevents
duplicate submissions. Success and failure both clear the spinner. Initial
onboarding inspection retains its existing progress indicator.

Focused R&D checks:

```sh
npm --prefix shell/web run test:interaction -- src/host/onboarding/wizard/OnboardingWizard.interaction.test.tsx src/host/onboarding/wizard/OnboardingPermissions.interaction.test.tsx
npm --prefix shell/web run build
git diff --check
```

All 12 wizard tests, build/typecheck, and diff checks passed. The existing bundle
size warning remains. Tests cover the pending apply, delayed status refresh,
duplicate clicks, and success/failure cleanup. Live setup was not applied for
this check; full product suites and release qualification were not run.

### Composer profile dropdown

The composer uses the shared Kobalte dropdown with checked radio items for saved
profiles. Its trigger sits beside Attach on the left, while Send stays on the
right. Long profile labels truncate in the trigger and wrap in the menu. The
Solid presentation root is disposed with the workspace; the menu closes on
selection, outside interaction, Escape, locking, and workspace deactivation.
Existing profile selection and authorization rules remain in the controllers.

Focused R&D checks:

```sh
npm --prefix shell/web run test:interaction -- \
  src/modules/agentic/profiles \
  src/modules/agentic/workspace/agentic-composer-layout.test.ts \
  src/modules/agentic/functionTools/sendReadiness.interaction.test.ts \
  src/modules/agentic/settings/runDefaults.interaction.test.ts
npm --prefix shell/web run build
git diff --check
```

All 70 focused tests and build/typecheck passed. Chrome verified pointer and
keyboard selection, outside-click and Escape dismissal, and the 390px layout
without horizontal overflow or hiding Send. No profile authorization was granted
and no model run was started. Full product suites and release qualification were
not run; the existing bundle-size warning remains.

### Composer button alignment

Attach and Send use the UIKit `plus` and `up` SVGs through the shared static DOM
icon factory. Legacy text-glyph styling, icon sizing, and button dimensions were
removed so the conversation recipes own their appearance. This also removes the
Send minimum-height override that made its circle taller than it was wide.

Focused R&D checks:

```sh
npm --prefix shell/web run test:interaction -- \
  src/modules/agentic/workspace/agentic-composer-layout.test.ts \
  src/modules/agentic/turns/submission.interaction.test.ts \
  src/modules/agentic/artifacts/composition.interaction.test.ts
npm --prefix shell/web run build
git diff --check
```

All 17 tests and build/typecheck passed. Chrome measured zero horizontal and
vertical offset between each SVG and its button center on desktop and at 390px
with touch emulation; touch buttons remain 44px square. Full product suites and
release qualification were not run; the existing bundle-size warning remains.

### Compact composer spacing

The product composer uses 8px outer padding on all sides. Available profiles
leave the profile-status row empty and hidden; selection guidance and errors
still appear when needed. The redundant “Profile ready.” message is removed.
The prompt uses matching small top/bottom padding, and the toolbar has no extra
top margin. At the default scale this leaves about 8px between the final text
line box and the toolbar, down from 19px, while retaining two-to-eight-line sizing.

Focused R&D checks:

```sh
npm --prefix shell/web run test:interaction -- \
  src/modules/agentic/profiles/catalog.interaction.test.ts \
  src/modules/agentic/profiles/loading.interaction.test.ts \
  src/modules/agentic/workspace/agentic-composer-layout.test.ts
npm --prefix shell/web run build
git diff --check
```

All 19 tests and build/typecheck passed. Chrome confirmed 8px padding and the
absent status row on desktop and at 390px, without horizontal overflow. Touch
attachment and send controls remain 44px square. Full product suites and release
qualification were not run; the existing bundle-size warning remains.

The text-to-toolbar spacing refinement passed the six existing composer tests
with `npm --prefix shell/web run test:interaction -- src/modules/agentic/workspace/agentic-composer-layout.test.ts`,
`npm --prefix shell/web run build`, and `git diff --check`. Chrome checked two
filled lines on desktop and a 390px touch viewport, plus the eight-line scrolling
cap. No additional suites or release qualification were run for this CSS change.

### Prompt height follows its content

The Agentic prompt starts at two lines, grows and shrinks with rendered text
(including soft wraps), and scrolls beyond eight lines. Sizing follows restored
drafts, view activation, width and font changes, and accepted-message clearing.
Resize listeners and the observer are released with the workspace lifecycle.

Focused R&D checks:

```sh
npm --prefix shell/web run test:interaction -- \
  src/modules/agentic/workspace/agentic-composer-layout.test.ts \
  src/modules/agentic/turns/submission.interaction.test.ts \
  src/modules/agentic/turns/receiptRecovery.interaction.test.ts
npm --prefix shell/web run build
git diff --check
```

All 25 tests and build/typecheck passed. A disposable preview of the actual
composer and sizing binding in Chrome confirmed the two-line minimum, three-line
growth, eight-line cap, overflow scrolling, and clearing on desktop and at 390px
with touch emulation. Wrapped text reflowed when the viewport and font changed;
pasting twelve lines kept the caret visible in the scrollable prompt. Full
product suites and release qualification were not run; the existing bundle-size
warning remains.

### Empty conversations and the first semantic results

A confirmed conversation with no turns centers its live composer on both axes.
Spatial controls and the particle field stay hidden until that conversation has
a turn and a current, validated semantic result. The first accepted turn docks
the composer at the bottom so responses can remain readable while retrieval is
pending; the first real particles open the wide-screen spatial column and move
the composer to the bottom-right. Both transitions take 460ms and respect
system and UIKit reduced-motion preferences. Narrow screens retain the full-width
reader and composer.

Spatial readiness is presentation state scoped to the mounted conversation.
Once results have appeared, later refreshes do not collapse the layout. Empty,
focus-only, stale, or pending initial results cannot enable it. Permission and
retrieval recovery controls remain available when a nonempty conversation needs
them. The global spatial-module preference is preserved.

Focused R&D checks:

```sh
npm --prefix shell/web run test:interaction -- \
  src/modules/agentic/workspace/agentic-composer-layout.test.ts \
  src/modules/spatial/workspace/module.interaction.test.ts \
  src/modules/spatial/workspace/spatialNavigation.interaction.test.ts \
  src/modules/spatial/workspace/spatial.css.test.ts \
  src/modules/spatial/records/domainRecordSpatial.integration.test.ts \
  src/modules/agentic/sessions/computerApproval.interaction.test.ts
npm --prefix shell/web run build
git diff --check
```

All 72 tests and build/typecheck passed. A disposable Chrome preview using the
actual composer and spatial module with synthetic session data verified exact
centering on desktop and at 390px, preserved centering as the prompt grew, the
animated transition after turn acceptance and real-result delivery, stable
placement during refresh, and reduced motion. Affected directories remain at
or below 15 entries and changed source files below 1,000 lines. Full product
suites and release qualification were not run; the existing bundle-size warning
remains.

### System dropdown and flyouts

The main System control uses the UIKit Kobalte dropdown with Modules first,
followed by Settings and Themes flyouts, operational status, and an About dialog.
Settings begins with All settings and a separator, followed by the individual
settings sections. After another separator it contains Archived conversations,
the spatial toggle, and the safe-mode toggle. A final separator precedes
Onboarding Wizard. Theme and density selections are radio menu items; glass
and motion preferences are checkbox menu items.
Actions retain their routing, release counts, busy/safe-mode guards, and saved
preferences. Kobalte owns pointer and keyboard navigation, outside dismissal,
and focus restoration. The obsolete disclosure-menu and appearance-panel CSS
was removed.

Bundled and declared module hosts remain mounted outside the menu portals.
Their render callbacks create only menu entries within the dropdown, so closing
a menu does not dispose an open module dialog, its runtime, or an in-progress
settings form. Module availability still comes from the existing host checks.

Focused R&D checks:

```sh
npm --prefix shell/web run test:interaction -- \
  src/host/app/SurfaceHost.interaction.test.ts \
  src/host/system/composition/SystemModuleHost.interaction.test.tsx \
  src/host/system/modules/DeclaredModuleHost.interaction.test.tsx \
  src/bootstrap/bundledSystemModules.agentic.test.ts \
  src/host/appearance/appearance.test.ts
npm --prefix shell/web run build
npm --prefix shell/web run typecheck
git diff --check
```

All 52 focused tests, build/typecheck, and diff checks passed. Chrome verified
flyouts, checked appearance controls, outside dismissal, Escape focus return,
Settings dialog opening, and nested menu bounds at 390px. The live browser's
Core session was disconnected, so module launch and authority transitions were
verified with the focused host fixtures. Full product suites and release
qualification were not run. The build retains its existing bundle-size warning;
jsdom reports its unimplemented `scrollTo` during menu scroll-lock cleanup.

The menu-order follow-up ran
`npm --prefix shell/web run test:interaction -- src/host/app/SurfaceHost.interaction.test.ts`
(19 passing tests), `npm --prefix shell/web run build`, and `git diff --check`.
Chrome verified the revised hierarchy and separators, direct Modules access,
keyboard access to the last Settings item, and Escape focus return using a
disposable product-host preview. No full suite or release qualification was run.

### View dropdown

The + View control uses the shared UIKit Kobalte dropdown. Built-in and installed
views remain grouped with accessible descriptions, and the trigger uses the
UIKit plus icon and primary button. The portaled menu uses standard menu-item
styling, viewport-aware placement, keyboard navigation, outside dismissal, and
Escape focus restoration. Legacy disclosure positioning and dismissal hooks
were removed for this menu.

Opening refreshes the installed catalog; loading and error states remain in the
menu, and Retry stays open while fetching. Existing busy, safe-mode, session,
and installed-availability checks remain in place. Installed selections still
open exact-release consent before loading any plugin asset.

Focused R&D checks:

```sh
npm --prefix shell/web run test:interaction -- \
  src/host/workspace/presentation/workspaceViewMenu.interaction.test.tsx \
  src/host/workspace/composition/ShellCompositionWorkspace.interaction.test.tsx \
  src/host/workspace/composition/WorkspaceNavigation.interaction.test.tsx \
  src/host/workspace/composition/WorkspaceChrome.interaction.test.tsx \
  src/host/app/SurfaceHost.interaction.test.ts \
  src/styles/workspace/workspace-toolbar-layout.test.ts
npm --prefix shell/web run build
git diff --check
```

All 58 tests and build/typecheck passed. Chrome verified the shared appearance,
keyboard navigation, outside dismissal, Escape focus return, and menu bounds at
390px without horizontal overflow. The browser's Core session was disconnected;
view creation, consent, and catalog recovery were checked with focused fixtures.
Full product suites and release qualification were not run. The existing
bundle-size warning and jsdom `scrollTo` notices remain.

### Operational status in the System menu

System → Operational status opens the existing status dialog. The item follows
Themes with a separator on either side, before About. The separate toolbar
status icon is removed. System's filled red badge shows Core's total unresolved
issue count in Alternate law, independent of the current failure page. Normal
law hides the badge. Plugin release differences remain a counted review item
inside the menu, so the trigger badge refers only to operational issues.
The Operational status item shows a green check-circle for Normal law and a red
error icon for unresolved issues. Checking or unavailable status uses a warning
icon; it never implies that an unobserved system is healthy. The item's accessible
name includes the current status, independently of the icon's color.

Status polling remains mounted when the menu is closed. Refreshes update the
badge without replacing the workspace or an open menu. Failed reads retain the
last known issue count with an accessible stale-status description; the dialog
still explains unavailable observations. Recovery actions and their authority
checks remain in the existing operational component. Opening the dialog waits
for menu focus restoration; closing it returns focus to System. The dialog's
glass information tooltip retains the Airbus fly-by-wire inspiration and the
meaning of Normal and Alternate laws.

Focused R&D checks:

```sh
npm --prefix shell/web run test:interaction -- \
  src/host/app/SurfaceHost.interaction.test.ts \
  src/host/operational/OperationalStatus.interaction.test.tsx
npm --prefix shell/web run build
git diff --check
```

All 32 tests and build/typecheck passed. Chrome used the actual product host with
disposable status data to verify Normal/Alternate transitions, the red total,
menu ordering, dialog opening, Escape focus return, stale reads, and a 390px
touch viewport without page overflow. No recovery effect was dispatched. Full
product suites and release qualification were not run; the existing bundle-size
warning and jsdom `scrollTo` notices remain.
The icon follow-up repeated the same focused commands and checked the green
Normal, red Alternate, and warning unavailable icons in Chrome with disposable
status data; no browser errors or warnings were observed.

### Workspace tabs and compact session menus

The session strip uses the shared Kobalte `Tabs` list and triggers, with the
main-toolbar presentation exception described below. Kobalte handles arrow
keys, Home/End, and tab selection while the workspace continues to own view
mounting, selected-session URLs, and local
scrolling. Trigger registration cannot replace the view owner's selection when
opening or closing a session. Existing panels and drafts remain mounted.

Each tab has a 24px icon-only Kobalte `DropdownMenu` trigger. Close, Rename,
Archive, and installed-view Close keep their existing actions and guards;
read-only session and release details use a standard submenu. Navigating or
dismissing an inactive tab's menu preserves the selected workspace.

Focused R&D checks:

```sh
npm --prefix shell/web run test:interaction -- \
  src/host/workspace/presentation/workspaceViewMenu.interaction.test.tsx \
  src/host/workspace/composition/ShellCompositionWorkspace.interaction.test.tsx \
  src/host/workspace/composition/WorkspaceNavigation.interaction.test.tsx \
  src/host/workspace/composition/WorkspaceChrome.interaction.test.tsx \
  src/host/app/SurfaceHost.interaction.test.ts \
  src/styles/workspace/workspace-toolbar-layout.test.ts
npm --prefix shell/web run build
git diff --check
```

All 59 tests and build/typecheck passed. Chrome checked the actual tab component
with disposable view data: new-tab selection, Home/End, retained drafts, inactive
tab menus, information submenus, rename, Escape focus return, outside dismissal,
and local scrolling. At 390px, the menus stayed within the viewport and the page
did not overflow. The live Core browser session was disconnected, so durable
session actions were verified through focused integration fixtures. Full product
suites and release qualification were not run. The existing bundle-size warning
and jsdom `scrollTo` notices remain.

The main session toolbar places each 24px menu button inside the tab's visual
container with an 8px right inset. Desktop tabs reserve no menu space at rest;
hover or keyboard focus expands the tab with a fading button. An open menu keeps
its tab expanded. Screens at 720px or narrower and touch devices keep the buttons
visible without the reveal animation. Reduced-motion preferences also suppress
the transition. Tab widths are observed so local scroll controls stay correct
as buttons appear. The toolbar buttons retain accessible names without the
“Session options” tooltip. Tab-key navigation reaches the trailing menu before
leaving the toolbar. The tab-list rule and active underline are suppressed only
under `.product-toolbar-tabs`; shared UIKit tabs and inline workspace tabs keep
their original presentation. The + View menu omits the “Built in” group label.

Focused checks for this presentation exception:

```sh
npm --prefix shell/web run test:interaction -- \
  src/host/workspace/composition/WorkspaceChrome.interaction.test.tsx \
  src/host/workspace/composition/WorkspaceNavigation.interaction.test.tsx \
  src/styles/workspace/workspace-toolbar-layout.test.ts
npm --prefix shell/web run build
git diff --check
```

All 25 tests and build/typecheck passed. Chrome used the actual tab components
with disposable data to check animated width growth and collapse, tooltip
removal, open-menu stability, inactive-tab menus, Tab/Shift-Tab navigation,
390px layout without page overflow, and always-visible buttons on a 1000px touch
viewport. Inline workspace tabs kept their existing layout and tooltips. Full
product suites and release qualification were not run; the existing bundle-size
warning and jsdom `scrollTo` notices remain.

### Official branding assets

The supplied 256×256 icon is the shared UIKit `BraneMark` and the browser
favicon. `createBraneMarkElement()` supplies the same image to imperative
conversation views. Product and developer headers use the shared component;
the developer console's old color-inversion filter and the conversation
placeholder marks are removed. System → About and the repository README use the horizontal logo for the current light or dark theme. Asset locations and update guidance
are documented in [the Web Shell README](../../shell/web/README.md#brand-assets).

Focused R&D checks:

```sh
npm --prefix shell/web run test:interaction -- \
  src/host/app/SurfaceHost.interaction.test.ts \
  src/host/app/ShellRoot.routing.test.ts \
  src/modules/agentic/sessions/messageActions.interaction.test.ts
npm --prefix shell/web run build
git diff --check
```

All 47 tests and build/typecheck passed. The icon and full-logo copies match
the supplied files byte for byte, and the built assets match those copies.
Chrome confirmed successful image loading, 32px and 42px header marks without
color filters, and the full logo's correct proportions in About. Full product
suites and release qualification were not run. The existing bundle-size warning
and jsdom `scrollTo` notices remain.

### About dialog

System → About opens a small standard modal with the full logo, a short product
description, the canonical release version, AGPL license, GitHub organization,
source repository, and the three upcoming websites. The version is injected by
Vite from `branespace/release_identity/__init__.py` at startup/build time;
it does not claim to report a separately deployed Core's runtime version.
Website links are grouped under “Coming soon.”

Opening waits for Kobalte's menu focus restoration before mounting the dialog.
This keeps keyboard activation from transferring focus to the System trigger
or immediately dismissing the new dialog. Closing returns focus to System,
and the workspace remains mounted.

Focused R&D checks:

```sh
npm --prefix shell/web run test:interaction -- \
  src/host/app/SurfaceHost.interaction.test.ts \
  src/host/app/ShellRoot.routing.test.ts \
  src/host/ui/SystemAgendaDialog.interaction.test.tsx
npm --prefix shell/web run build
git diff --check
```

All 40 tests and build/typecheck passed. Chrome checks covered pointer and
keyboard opening, native modality, focus wrapping, Escape and close-button
dismissal, focus return, logo loading, and the 480px desktop / 366px narrow
dialog without horizontal overflow at a 390px viewport. Full product suites
and release qualification were not run. The existing bundle-size warning and
jsdom `scrollTo` notices remain.

### Shared dialog windows

All Shell-owned dialog entry points now render `DialogWindow` from UIKit,
including All Settings, About, Operational status, onboarding, registry and
profile dialogs, plugin details, module managers, record forms, file previews,
model-access management and confirmations. Conversation Rename and Archive
also use this window instead of browser-native prompts. `createDialogController`
adapts the existing imperative views without changing their operation contracts.

Window chrome has one owner: responsive size presets, backdrop, title and
optional description, spacing, scrolling body, footer and a circular icon-only
close button. Kobalte manages modality, nested focus scopes, Escape and scroll
locking. Menus finish restoring focus before they open a dialog. The shared
focus callback waits until Kobalte has paused the parent scope; closing a child
returns focus to its opener and leaves the parent open. Legacy closed menu
selectors no longer consume a dialog's Escape key.

Settings explicitly retains its content owner in a hidden holding container
while closed. Its inventory and drafts survive without leaving a closed modal
focus trap mounted. Tooltips and combobox/menu popups resolve their Kobalte
modal owner; imperative preview and model-access bodies have their own tooltip
bindings and disposal. Onboarding still rejects outside dismissal and requires
close confirmation. Busy operations keep their existing dismissal locks; no
permissions or backend effects are implied by opening or closing a window.

Focused verification covers nested dismissal and focus return, retained content,
onboarding locks, module disposal, registry/profile flows, record cancellation,
file preview/copy/download, model-access controls and session-action acceptance
and cancellation. Chrome checks used an isolated preview of the real components
for Settings, About, nested plugin details and Rename, plus Settings at 390px.
The close control measured 36×36px with a 50% radius. No live settings, provider
credentials, grants or conversation records were changed during these checks.
Full product suites and release qualification are outside this R&D change.

Validation: the 35 affected interaction/contract test files were run with
`npx vitest run <affected files> --maxWorkers=2`: 349 tests passed and one
existing `WorkspaceHistory.interaction.test.tsx` conversation-link remount test
failed. The same failure was reproduced against the pre-change source snapshot,
including with the same two-second wait bound. `npm --prefix shell/web run build`
(including TypeScript), `git diff --check`, and the read-only source structure
check passed. The existing >500 kB bundle warning remains.

## Launch the real shell

From the repository root, with the existing Python environment and Node
dependencies installed, use two terminals (or reuse the running review servers).
The review home contains disposable skill/file fixtures only.

```sh
cd /Users/ivansivak/dev/projects/branespace
npm --prefix shell/web run build
BRANESPACE_CORE_ORIGIN=http://127.0.0.1:8776 BRANESPACE_SHELL_PORT=4174 \
  node shell/web/serving/server.mjs
```

```sh
cd /Users/ivansivak/dev/projects/branespace
.venv/bin/python -m branespace init --home /tmp/branespace-uikit-review
.venv/bin/python -m branespace serve --home /tmp/branespace-uikit-review \
  --plugin-source-root plugins --host 127.0.0.1 --port 8776 \
  --shell-url http://127.0.0.1:4174/
```

Open Core's printed one-time launch URL to pair a fresh browser. The paired
browser can subsequently open `http://127.0.0.1:4174/`. Complete the remaining
provider-dependent checks with an explicitly configured disposable provider
environment; do not change or delete real user data for presentation testing.
