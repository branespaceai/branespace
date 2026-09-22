# Web Shell styles

The canonical UIKit lives in `src/brane_uikit`. Its ordered public stylesheet
is linked once from `index.html`, before feature styles register cascade layers.
Components use `@brane-uikit`; imperative controller views use the same public
`br-*` recipes. See [the integration notes](../../../../../docs/development/web-shell-uikit-integration.md).

The Shell owns `.br-uikit` on `<html>` and applies Lunar, Pearl or Eclipse through
`host/appearance`. This covers body portals without copying theme attributes.
Independent iframe documents retain their own styling. Preferences reuse the
existing Shell storage slot; UIKit contains no persistence or application state.

`styles/` and component-local Shell CSS own application structure: region sizes,
scrolling, split panes, canvas/HUD coordinates, overlay placement, responsive
arrangements and domain-specific status presentation. They use UIKit tokens in
`br.layout`. Shared control appearance, typography, palettes and materials belong
to UIKit. `foundation/tokens.css` now only supplies document geometry.

Do not reintroduce a Shell palette or duplicate control skin. Add a generic
recipe to its UIKit owner when appropriate; retain controller lifecycle and
application-specific geometry with their existing owners.
