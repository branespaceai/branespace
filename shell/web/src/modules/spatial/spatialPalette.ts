export interface ResolvedSpatialPalette {
  readonly key: string;
  readonly surface: string;
  readonly text: string;
  readonly muted: string;
  readonly user: string;
  readonly assistant: string;
  readonly neutral: string;
  readonly emphasis: string;
  readonly edgeMuted: string;
}

type SpatialPaletteValues = Omit<ResolvedSpatialPalette, "key">;

const DARK_SPATIAL_PALETTE_VALUES: SpatialPaletteValues = {
  surface: "#06151c",
  text: "#edf7ff",
  muted: "#9eb3be",
  user: "#78a8ff",
  assistant: "#74dce5",
  neutral: "#a4b5bf",
  emphasis: "#9cf2e7",
  edgeMuted: "rgba(82, 113, 123, 0.72)",
};

const CSS_PROPERTIES: Readonly<Record<keyof SpatialPaletteValues, string>> = {
  surface: "--spatial-card-surface",
  text: "--spatial-card-text",
  muted: "--spatial-card-muted",
  user: "--spatial-card-user",
  assistant: "--spatial-card-assistant",
  neutral: "--spatial-card-neutral",
  emphasis: "--spatial-card-emphasis",
  edgeMuted: "--spatial-card-edge-muted",
};

const CSS_WIDE_OR_CONTEXTUAL_COLOR =
  /^(?:currentcolor|inherit|initial|revert|revert-layer|unset)$/i;
const UNRESOLVED_COLOR_FUNCTION = /(?:^|[^a-z-])(?:var|env)\s*\(/i;

export const DARK_SPATIAL_PALETTE: ResolvedSpatialPalette =
  makeResolvedPalette(DARK_SPATIAL_PALETTE_VALUES);

/**
 * Resolves the semantic-card palette from the element's active theme.
 *
 * GPU textures cannot resolve CSS variables or contextual keywords on their
 * own, so only concrete browser-valid colors cross this boundary. Missing or
 * invalid theme tokens fall back independently to the dark baseline.
 */
export function resolveSpatialPalette(
  element: HTMLElement,
): ResolvedSpatialPalette {
  const view = element.ownerDocument.defaultView;
  if (view === null) return DARK_SPATIAL_PALETTE;

  const styles = view.getComputedStyle(element);
  const values = {} as Record<keyof SpatialPaletteValues, string>;
  for (const key of Object.keys(CSS_PROPERTIES) as Array<
    keyof SpatialPaletteValues
  >) {
    const candidate = styles.getPropertyValue(CSS_PROPERTIES[key]).trim();
    values[key] = isConcreteCssColor(candidate, element)
      ? candidate
      : DARK_SPATIAL_PALETTE_VALUES[key];
  }
  return makeResolvedPalette(values);
}

function makeResolvedPalette(
  values: SpatialPaletteValues,
): ResolvedSpatialPalette {
  const orderedValues = [
    values.surface,
    values.text,
    values.muted,
    values.user,
    values.assistant,
    values.neutral,
    values.emphasis,
    values.edgeMuted,
  ] as const;
  return Object.freeze({
    key: JSON.stringify(orderedValues),
    ...values,
  });
}

function isConcreteCssColor(value: string, element: HTMLElement): boolean {
  if (
    value.length === 0 ||
    CSS_WIDE_OR_CONTEXTUAL_COLOR.test(value) ||
    UNRESOLVED_COLOR_FUNCTION.test(value)
  ) {
    return false;
  }

  const supports = element.ownerDocument.defaultView?.CSS?.supports;
  if (typeof supports === "function") {
    return supports("color", value);
  }

  const probe = element.ownerDocument.createElement("span");
  probe.style.color = value;
  return probe.style.color.length > 0;
}
