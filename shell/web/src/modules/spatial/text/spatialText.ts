/** Pure text shaping shared by the scene, its tiles and the inspector. */

export interface SpatialLeadSplit {
  readonly lead: string;
  readonly rest: string;
}

const LEAD_MAX_CHARS = 72;
const LEAD_MIN_BREAK = 24;
const GENERIC_TITLE = /^(?:you|assistant|message)$/iu;

/**
 * Markdown is authoring syntax, not presentation. Excerpts drop code fences,
 * emphasis and link markup before they reach a tile, a pane or the panel,
 * and collapse to one line of plain words.
 */
export function plainSpatialText(text: string): string {
  return text
    .replace(/```[\s\S]*?```/gu, " ")
    .replace(/`([^`]*)`/gu, "$1")
    .replace(/!\[([^\]]*)\]\([^)]*\)/gu, "$1")
    .replace(/\[([^\]]+)\]\([^)]*\)/gu, "$1")
    .replace(/(\*\*|__)(.+?)\1/gu, "$2")
    .replace(/(^|[\s(])[*_](\S(?:[^*_]*?\S)?)[*_](?=[\s).,;:!?]|$)/gu, "$1$2")
    .replace(/(^|\s)#{1,6}\s+/gu, "$1")
    .replace(/(^|\s)>\s+/gu, "$1")
    .replace(/\*\*|__/gu, "")
    // Unbalanced emphasis markers left by truncation sit at word edges.
    .replace(/(^|\s)\*+(?=\S)/gu, "$1")
    .replace(/(?<=\S)\*+(?=\s|[.,;:!?)]|$)/gu, "")
    .replace(/\s+/gu, " ")
    .trim()
    .replace(/[*_]+$/u, "")
    .trimEnd();
}

/**
 * Splits a message excerpt into the line a tile leads with and the rest.
 * The lead ends at a sentence, then a clause, then a word boundary, so the
 * first line is a phrase the reader can take in at a glance.
 */
export function splitSpatialLead(
  text: string,
  maximum = LEAD_MAX_CHARS,
): SpatialLeadSplit {
  const plain = plainSpatialText(text);
  if (plain.length <= maximum) return { lead: plain, rest: "" };
  const window = plain.slice(0, maximum + 1);
  const lastBreak = (marks: readonly string[]): number =>
    Math.max(...marks.map((mark) => window.lastIndexOf(mark)));
  // A sentence end wins over a clause break; a comma is no break at all,
  // because a headline cut at a comma reads as a fragment.
  const breaks = [
    lastBreak([". ", "! ", "? "]),
    lastBreak([": ", "; ", " — "]),
  ];
  const strong = breaks.find((index) => index >= LEAD_MIN_BREAK);
  const word = window.lastIndexOf(" ");
  const cut = strong !== undefined ? strong + 1 : word > 0 ? word : maximum;
  return { lead: plain.slice(0, cut).trim(), rest: plain.slice(cut).trim() };
}

/**
 * One headline for a message: a real title leads and the excerpt follows,
 * but a title that is only a role word, or that merely repeats the excerpt,
 * is dropped in favour of the excerpt's own first phrase. Nothing is said
 * twice, and an empty excerpt never swallows a real title.
 */
export function spatialHeadline(
  title: string,
  summary: string,
  maximum?: number,
): SpatialLeadSplit {
  const plainTitle = plainSpatialText(title);
  const plainSummary = plainSpatialText(summary);
  const bare = plainTitle.replace(/[…]+$/u, "").trim();
  if (
    bare.length === 0 ||
    GENERIC_TITLE.test(plainTitle) ||
    (plainSummary.length > 0 && (plainSummary.startsWith(bare) || bare.startsWith(plainSummary)))
  ) {
    return splitSpatialLead(plainSummary, maximum);
  }
  return { lead: plainTitle, rest: plainSummary };
}
