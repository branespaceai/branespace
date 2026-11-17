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
  reach = maximum,
): SpatialLeadSplit {
  const plain = plainSpatialText(text);
  if (plain.length <= maximum) return { lead: plain, rest: "" };
  const window = plain.slice(0, maximum + 1);
  const lastBreak = (marks: readonly string[]): number =>
    Math.max(...marks.map((mark) => window.lastIndexOf(mark)));
  // A sentence end wins over a clause break; a comma is no break at all,
  // because a headline cut at a comma reads as a fragment.
  const breaks = [
    lastBreak([...SENTENCE_BREAKS]),
    lastBreak([...CLAUSE_BREAKS]),
  ];
  const strong = breaks.find((index) => index >= LEAD_MIN_BREAK);
  const cutAt = (cut: number): SpatialLeadSplit =>
    ({ lead: plain.slice(0, cut).trim(), rest: plain.slice(cut).trim() });
  if (strong !== undefined) return cutAt(strong + 1);
  const word = window.lastIndexOf(" ");
  if (reach <= maximum) return cutAt(word > 0 ? word : maximum);
  // With reach, a lead may run on to the first sentence or clause end within it, or
  // keep a whole excerpt that ends there, rather than stop in the middle of a phrase.
  const ahead = [...SENTENCE_BREAKS, ...CLAUSE_BREAKS]
    .map((mark) => plain.indexOf(mark, maximum))
    .filter((index) => index >= 0 && index < reach);
  if (ahead.length > 0) return cutAt(Math.min(...ahead) + 1);
  if (plain.length <= reach) return { lead: plain, rest: "" };
  return cutAt(withoutTrailingFunctionWords(plain, word > 0 ? word : maximum));
}

const SENTENCE_BREAKS = [". ", "! ", "? "] as const;
const CLAUSE_BREAKS = [": ", "; ", " — "] as const;
const FUNCTION_WORDS = new Set([
  "a", "an", "the", "of", "to", "in", "on", "at", "for", "with", "from", "by", "into",
  "about", "after", "before", "between", "over", "through", "under",
  "and", "or", "but", "nor", "so", "as", "than", "if", "not", "that", "which", "who",
  "this", "these", "those", "is", "are", "was", "were", "be", "it",
  "its", "their", "his", "her", "my", "our", "your",
]);

/** Moves a word cut back past dangling words such as "of" or "and", while the lead stays long enough. */
function withoutTrailingFunctionWords(plain: string, cut: number): number {
  let end = cut;
  for (let step = 0; step < 3; step += 1) {
    const lead = plain.slice(0, end).trimEnd();
    const space = lead.lastIndexOf(" ");
    if (space < LEAD_MIN_BREAK) break;
    const last = lead.slice(space + 1).toLowerCase().replace(/[^\p{L}']/gu, "");
    if (!FUNCTION_WORDS.has(last)) break;
    end = space;
  }
  return end;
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
  reach?: number,
): SpatialLeadSplit {
  const plainTitle = plainSpatialText(title);
  const plainSummary = plainSpatialText(summary);
  const bare = plainTitle.replace(/[…]+$/u, "").trim();
  if (
    bare.length === 0 ||
    GENERIC_TITLE.test(plainTitle) ||
    (plainSummary.length > 0 && (plainSummary.startsWith(bare) || bare.startsWith(plainSummary)))
  ) {
    return splitSpatialLead(plainSummary, maximum, reach);
  }
  return { lead: plainTitle, rest: plainSummary };
}

/**
 * How long ago a message or record was written, to follow "Written" or "Updated":
 * "just now", "5 minutes ago", "3 hours ago", "2 days ago", then "on Sep 1".
 * An unreadable or future time never invents an age.
 */
export function spatialAgeLabel(value: string, now = Date.now()): string | undefined {
  const time = Date.parse(value);
  if (!Number.isFinite(time) || time > now + 60_000) return undefined;
  const ago = (count: number, unit: string) => `${count} ${unit}${count === 1 ? "" : "s"} ago`;
  const minutes = Math.floor(Math.max(0, now - time) / 60_000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return ago(minutes, "minute");
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return ago(hours, "hour");
  const days = Math.floor(hours / 24);
  if (days < 30) return ago(days, "day");
  const date = new Date(time);
  const sameYear = date.getFullYear() === new Date(now).getFullYear();
  return `on ${date.toLocaleDateString(undefined, sameYear
    ? { month: "short", day: "numeric" }
    : { month: "short", day: "numeric", year: "numeric" })}`;
}
