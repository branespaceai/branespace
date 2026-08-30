# Web Shell styles

The Shell keeps one flat CSS directory. Files have four jobs:

- `tokens.css` defines the semantic contract and safe pre-bootstrap fallbacks.
- `themes.css` assigns concrete values through `data-theme="dark"`, `light`, or
  `windows98`. Changing that one attribute changes the inherited palette.
- `ui-primitives.css` owns shared controls and feedback such as actions, alerts,
  tooltips, and menus.
- Feature files (`workspace.css`, `system-*.css`, `onboarding.css`, and similar)
  own layout and feature-specific presentation. They consume semantic variables.

For a state that needs both text and a surface, add or reuse a pair such as
`--shell-on-accent` / `--shell-accent`, `--shell-on-danger` /
`--shell-danger`, or `--shell-fail` / `--shell-fail-bg`. Do not choose the two
colors independently in a feature file. Portaled primitives copy `data-theme`
onto their portal root when needed, while the product host mirrors the resolved
theme onto the document root so every body-level overlay inherits the same
contract by default.

`theme-contract.test.ts` checks that each selectable theme supplies complete,
readable pairs and rejects literal text colors in Shell component styles.
