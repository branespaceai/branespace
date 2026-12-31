import { createMemo, createSignal, onCleanup } from "solid-js";
import type { PluginRegistryCatalogItem, PluginRegistryOperations, PluginRegistrySource } from "../../../../contracts/plugins/pluginRegistry";
import type { PluginCatalogDetail } from "../manager/PluginDetailsDialog";

interface SourceOffers {
  source: PluginRegistrySource;
  items: readonly PluginRegistryCatalogItem[];
  nextPage?: number;
  total?: number;
  failed?: boolean;
}

export interface PluginOffer {
  pluginId: string;
  releases: PluginCatalogDetail[];
}

export function sameSourceRevision(source: PluginRegistrySource | undefined, previous: PluginRegistrySource) {
  return source?.sourceId === previous.sourceId && source.identityDigest === previous.identityDigest
    && source.revision === previous.revision;
}

// Catalog pages and update checks may hold separate snapshots of the same reviewed source.
export function advanceSource<T extends { source: PluginRegistrySource }>(
  rows: readonly T[], previous: PluginRegistrySource, next: PluginRegistrySource,
) {
  if (next.sourceId !== previous.sourceId || next.identityDigest !== previous.identityDigest) return rows;
  const { revision, acquisitionReady, acquisitionAvailable, acquisitionUnavailableReason } = next;
  return rows.map(row => sameSourceRevision(row.source, previous)
    ? { ...row, source: { ...row.source, revision, acquisitionReady, acquisitionAvailable, acquisitionUnavailableReason } }
    : row);
}

// Each foreground browse reads a bounded batch. Larger catalogs can be continued explicitly.
const PAGE_SIZE = 50;
const PAGES_PER_REQUEST = 4;

async function readSource(operations: PluginRegistryOperations, initial: SourceOffers, signal: AbortSignal): Promise<SourceOffers> {
  const { source } = initial;
  const items = new Map(initial.items.map(item => [item.pluginId, item]));
  let page = initial.nextPage ?? 1;
  let total = initial.total;
  try {
    for (let count = 0; count < PAGES_PER_REQUEST; count++) {
      signal.throwIfAborted();
      const result = await operations.listPluginRegistryCatalog({ sourceId: source.sourceId, page, pageSize: PAGE_SIZE, signal });
      signal.throwIfAborted();
      if (result.sourceId !== source.sourceId || result.registryId !== source.registryId || result.page !== page ||
          result.pageSize !== PAGE_SIZE || (total !== undefined && result.total !== total)) throw new Error("Catalog changed");
      total = result.total;
      for (const item of result.items) {
        if (items.has(item.pluginId)) throw new Error("Catalog changed");
        items.set(item.pluginId, item);
      }
      if (page >= result.totalPages) {
        if (items.size !== total) throw new Error("Catalog changed");
        return { source, items: [...items.values()], total };
      }
      if (!result.items.length) throw new Error("Catalog changed");
      page++;
    }
    return { source, items: [...items.values()], nextPage: page, total };
  } catch (error) {
    if (signal.aborted) throw error;
    return { source, items: [], failed: true };
  }
}

export function createPluginRegistryOffers(getOperations: () => PluginRegistryOperations | undefined) {
  const [sources, setSources] = createSignal<readonly SourceOffers[]>([]);
  const [loading, setLoading] = createSignal(false);
  const [listFailed, setListFailed] = createSignal(false);
  let request: AbortController | undefined;

  function clear() {
    request?.abort();
    request = undefined;
    setSources([]);
    setListFailed(false);
    setLoading(false);
  }
  onCleanup(clear);

  async function load(continuePages = false) {
    const previous = continuePages ? sources() : [];
    clear();
    const operations = getOperations();
    if (!operations) return;
    const current = new AbortController();
    request = current;
    setLoading(true);
    try {
      const listing = await operations.listPluginRegistries({ signal: current.signal });
      current.signal.throwIfAborted();
      for (const source of listing.sources) {
        if (!source.enabled || source.status !== "active") continue;
        const prior = previous.find(row => sameSourceRevision(row.source, source));
        const row = prior && !prior.nextPage ? prior
          : await readSource(operations, prior ?? { source, items: [] }, current.signal);
        current.signal.throwIfAborted();
        setSources(rows => [...rows, row]);
      }
    } catch {
      if (!current.signal.aborted) setListFailed(true);
    } finally {
      if (request === current) setLoading(false);
    }
  }

  const offers = createMemo(() => {
    const byId = new Map<string, PluginOffer>();
    for (const { source, items } of sources()) {
      for (const item of items) {
        const offer = byId.get(item.pluginId) ?? { pluginId: item.pluginId, releases: [] };
        offer.releases.push({ source, item });
        byId.set(item.pluginId, offer);
      }
    }
    return byId;
  });
  function updateSource(previous: PluginRegistrySource, next: PluginRegistrySource) {
    setSources(rows => advanceSource(rows, previous, next));
  }
  return { sources, offers, listFailed, loading, clear, load, updateSource };
}
