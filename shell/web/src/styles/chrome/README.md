# Web Shell styles

The Shell groups styles into five leaves: foundation, chrome, workspace, system,
and setup. Files have four jobs:

- [tokens.css](../foundation/tokens.css) defines the semantic contract and safe
  pre-bootstrap fallbacks.
- [themes.css](../foundation/themes.css) assigns concrete values through
  `data-theme="dark"`, `light`, or `windows98`. Changing that one attribute changes
  the inherited palette.
- [ui-primitives.css](../foundation/ui-primitives.css) owns shared controls and
  feedback such as actions, alerts, tooltips, and menus.
- Feature files ([workspace.css](../workspace/workspace.css), `../system/system-*.css`,
  [onboarding.css](../setup/onboarding.css), and similar) own layout and
  feature-specific presentation. They consume semantic variables.

[layout.css](./layout.css) retains the ordered shared-style cascade. The bootstrap
loads tokens before layout and registry afterward; the skills and feedback owners
retain their own stylesheet imports.

For a state that needs both text and a surface, add or reuse a pair such as
`--shell-on-accent` / `--shell-accent`, `--shell-on-danger` /
`--shell-danger`, or `--shell-fail` / `--shell-fail-bg`. Do not choose the two
colors independently in a feature file. Portaled primitives copy `data-theme`
onto their portal root when needed, while the product host mirrors the resolved
theme onto the document root so every body-level overlay inherits the same
contract by default.

[theme-contract.test.ts](../foundation/theme-contract.test.ts) checks that each
selectable theme supplies complete, readable pairs and rejects literal text colors
in Shell component styles.
