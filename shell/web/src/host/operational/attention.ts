import type { OperationalFailureOperations, OperationalStatusSnapshot } from "../../bridge/operational/types";

export type DismissedWarnings = ReadonlyMap<string, number>;
export interface AttentionIndex {
  readonly firstPage: OperationalStatusSnapshot;
  readonly revisions: DismissedWarnings;
}

const STORAGE_PREFIX = "branespace.shell.operational-dismissed.v1.";
const MAX_SAVED_WARNINGS = 10_000;

export function dismissalKey(historyId: string): string { return STORAGE_PREFIX + historyId; }

/** Browser presentation preferences only: opaque identities/revisions, no failure content. */
export function readDismissedWarnings(historyId: string): DismissedWarnings {
  try {
    const raw = localStorage.getItem(dismissalKey(historyId));
    if (!raw || raw.length > 3_000_000) return new Map();
    const entries: unknown = JSON.parse(raw);
    if (!Array.isArray(entries) || entries.length > MAX_SAVED_WARNINGS) return new Map();
    const result = new Map<string, number>();
    for (const entry of entries) {
      if (!Array.isArray(entry) || entry.length !== 2 || typeof entry[0] !== "string" ||
          !entry[0].length || entry[0].length > 255 || !Number.isSafeInteger(entry[1]) || entry[1] < 1 ||
          result.has(entry[0])) return new Map();
      result.set(entry[0], entry[1]);
    }
    return result;
  } catch { return new Map(); }
}

export function saveDismissedWarnings(historyId: string, dismissed: DismissedWarnings): boolean {
  try {
    if (dismissed.size > MAX_SAVED_WARNINGS) return false;
    if (dismissed.size) localStorage.setItem(dismissalKey(historyId), JSON.stringify([...dismissed]));
    else localStorage.removeItem(dismissalKey(historyId));
    return true;
  } catch { return false; }
}

export function completePageIndex(page: OperationalStatusSnapshot): AttentionIndex | undefined {
  return page.nextCursor === null && page.failures.length === page.unresolvedCount
    ? { firstPage: page, revisions: new Map(page.failures.map(f => [f.id, f.revision])) } : undefined;
}

export function currentAttentionIndex(index: AttentionIndex | undefined, page: OperationalStatusSnapshot): boolean {
  const previous = index?.firstPage.projection, current = page.projection;
  return !!previous && !!current && previous.historyId === current.historyId && previous.revision === current.revision &&
    index!.firstPage.unresolvedCount === page.unresolvedCount;
}

/** Never subtract stale or resolved dismissal identities from the canonical total. */
export function attentionCount(page: OperationalStatusSnapshot, dismissed: DismissedWarnings, index?: AttentionIndex): number {
  const revisions = index?.revisions ?? new Map(page.failures.map(f => [f.id, f.revision]));
  let hidden = 0;
  for (const [id, revision] of revisions) if ((dismissed.get(id) ?? 0) >= revision) hidden += 1;
  return page.unresolvedCount - hidden;
}

/** Only called for explicit Dismiss all, or when dismissed warnings need a changed paged projection. */
export async function readAttentionIndex(
  operations: OperationalFailureOperations,
  supplied: OperationalStatusSnapshot | undefined,
  after: string | undefined,
  signal: AbortSignal,
): Promise<AttentionIndex> {
  const check = () => { if (signal.aborted) throw new DOMException("Status read cancelled.", "AbortError"); };
  const matches = (left: OperationalStatusSnapshot, right: OperationalStatusSnapshot) =>
    left.unresolvedCount === right.unresolvedCount && left.projection?.historyId === right.projection?.historyId &&
    left.projection?.revision === right.projection?.revision;
  check();
  const firstPage = supplied && after === undefined ? supplied : await operations.readOperationalStatus(undefined, signal);
  check();
  if (supplied && !matches(supplied, firstPage)) throw new Error("Operational projection changed.");
  const revisions = new Map<string, number>(), cursors = new Set<string>();
  let page = firstPage;
  for (;;) {
    check();
    if (!matches(firstPage, page)) throw new Error("Operational projection changed.");
    for (const failure of page.failures) {
      if (revisions.has(failure.id)) throw new Error("Repeated operational warning.");
      revisions.set(failure.id, failure.revision);
    }
    if (revisions.size > firstPage.unresolvedCount) throw new Error("Operational count changed.");
    if (page.nextCursor === null) break;
    if (!page.failures.length || cursors.has(page.nextCursor)) throw new Error("Repeated operational page.");
    cursors.add(page.nextCursor);
    page = await operations.readOperationalStatus(page.nextCursor, signal);
  }
  if (revisions.size !== firstPage.unresolvedCount) throw new Error("Operational projection is incomplete.");
  return { firstPage, revisions };
}
