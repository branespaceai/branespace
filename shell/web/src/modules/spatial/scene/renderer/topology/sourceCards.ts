import type {
  SpatialRendererFile,
  SpatialRendererMedia,
  SpatialRendererProjection,
  SpatialRendererMode,
} from "../host/contracts";
import type {
  SpatialConversationItem,
} from "../../conversation/contracts";
import type {
  SpatialConversation,
} from "../../conversation/spatialConversation";
import { plainSpatialText } from "../../../text/spatialText";
import { satelliteSource, sourceRelationOrder, SOURCE_PAGE_SIZE } from "./sourceMembership";
import {
  branePlaneBasis,
  buildSpatialClusterLayout,
  type SpatialClusterLayoutPlan,
  type SpatialSourcePlacement,
} from "../../geometry/spatialClusterLayout";

interface SpatialSourceCardMember {
  readonly summary: string;
  readonly media?: readonly SpatialRendererMedia[];
  readonly files?: readonly SpatialRendererFile[];
}

type SpatialSourceCardPreview =
  | (SpatialRendererMedia & { readonly kind: "image" })
  | (SpatialRendererFile & { readonly kind: "file" });

interface SpatialSourceCardPresentation {
  readonly kind: string;
  readonly title: string;
  readonly summary: string;
  readonly previews: readonly SpatialSourceCardPreview[];
}

const SOURCE_ITEM_PREFIX = "spatial-source:";
export const PRIMARY_BRANE_SCALE = 0.58;

/** Keep the last complete spatial arrangement during a transient projection refresh. */
export class SpatialLayoutHistory {
  #root?: HTMLElement;
  #mode?: SpatialRendererMode;
  #plan?: SpatialClusterLayoutPlan;

  previous(root: HTMLElement, mode: SpatialRendererMode) {
    return this.#root === root && this.#mode === mode ? this.#plan : undefined;
  }

  accept(projection: SpatialRendererProjection, mode: SpatialRendererMode, plan: SpatialClusterLayoutPlan) {
    if (projection.readerRoot !== this.#root || mode !== this.#mode) this.#plan = undefined;
    this.#root = projection.readerRoot;
    this.#mode = mode;
    if (!projection.refreshingSourceKinds?.length && !projection.sourcePage?.refreshing) this.#plan = plan;
  }
}
// Source nodes carry the 1:N topology, so keep them materially larger than a
// compact label while preserving their true tangent orientation on the shell.
const SOURCE_CARD_SCALE = 0.9;
const SOURCE_CARD_WIDTH_PX = 220;
const SOURCE_CARD_HEIGHT_PX = 192;
const MAX_SOURCE_CARD_PREVIEWS = 6;
const MAX_SOURCE_CARD_SUMMARY_CHARACTERS = 240;

/** Owns stable Shell-private source-card identities and their bounded DOM projection. */
export class SpatialSourceCards {
  readonly #cards = new Map<string, HTMLButtonElement>();
  readonly #internalKeys = new Map<string, symbol>();
  readonly #sourceIds = new Map<symbol, string>();

  sourceIdFor(key: symbol): string | undefined {
    return this.#sourceIds.get(key);
  }
  internalKeyFor(sourceId: string): symbol | undefined {
    return this.#internalKeys.get(sourceId);
  }

  focusControl(sourceId: string): void {
    this.#cards.get(sourceId)?.focus({ preventScroll: true });
  }

  updateSelection(
    selectedSourceId: string | undefined,
    pinnedRouteId: string | undefined,
    hoverRouteId: string | undefined,
  ): void {
    for (const [sourceId, card] of this.#cards) {
      card.classList.toggle("spatial-source-card--selected", sourceId === pinnedRouteId && sourceId === selectedSourceId);
      card.setAttribute("aria-pressed", String(sourceId === selectedSourceId));
      if (sourceId === pinnedRouteId) card.dataset.spatialRoute = "selected";
      else if (sourceId === hoverRouteId) card.dataset.spatialRoute = "hover";
      else delete card.dataset.spatialRoute;
    }
  }

  reconcile(
    sources: readonly SpatialSourcePlacement[],
    projection: SpatialRendererProjection,
  ): readonly SpatialConversationItem[] {
    const retainedSourceIds = new Set(sources.map((source) => source.sourceId));
    for (const sourceId of this.#cards.keys()) {
      if (retainedSourceIds.has(sourceId)) continue;
      this.#cards.delete(sourceId);
      this.#internalKeys.delete(sourceId);
    }
    this.#sourceIds.clear();
    const memberByKey = new Map<string, SpatialSourceCardMember>();
    const readSourceId = projection.primary[0]?.sourceId ?? "conversation:current";
    for (const item of projection.primary) memberByKey.set(`primary:${item.id}`, item);
    for (const item of projection.satellites ?? []) memberByKey.set(`satellite:${item.id}`, item);
    const items: SpatialConversationItem[] = sources.map((source) => {
      let card = this.#cards.get(source.sourceId);
      if (card === undefined) {
        card = createSourceCard();
        this.#cards.set(source.sourceId, card);
      }
      updateSourceCard(
        card,
        source,
        sourceCardPresentation(source, memberByKey, readSourceId),
      );
      let internalKey = this.#internalKeys.get(source.sourceId);
      if (internalKey === undefined) {
        internalKey = Symbol("spatial-source");
        this.#internalKeys.set(source.sourceId, internalKey);
      }
      const itemId = sourceItemIdentity(source.sourceId);
      this.#sourceIds.set(internalKey, source.sourceId);
      return {
        id: itemId,
        internalKey,
        role: "neutral",
        element: card,
        cardElement: card,
        semanticAnchor: false,
        doubleSidedDepth: true,
        spatialScale: SOURCE_CARD_SCALE,
      };
    });
    return items;
  }
}

export function buildCurrentTopology(
  projection: SpatialRendererProjection,
  mode: SpatialRendererMode,
  renderedSatelliteIds: ReadonlySet<string>,
  conversation: Pick<SpatialConversation, "measureSpatialPixelFootprint" | "measureSpatialFootprint">,
  previous?: SpatialClusterLayoutPlan,
): SpatialClusterLayoutPlan {
  const sourceFootprint = conversation.measureSpatialPixelFootprint(
    SOURCE_CARD_WIDTH_PX,
    SOURCE_CARD_HEIGHT_PX,
    SOURCE_CARD_SCALE,
  );
  const relationOrderBySatellite = sourceRelationOrder(projection);
  const page = projection.sourcePage;
  const pageKeys = page && new Set(page.memberKeys);
  const footprints = new Map(projection.primary.map((item) => [
    item.id,
    conversation.measureSpatialFootprint({ ...item, spatialScale: PRIMARY_BRANE_SCALE }),
  ]));
  const pairs = new Map(pairPrimariesByTurn(projection));
  if (pageKeys) {
    for (const [id, pair] of pairs) {
      if (pageKeys.has(`primary:${pair.promptId}`) !== pageKeys.has(`primary:${pair.replyId}`)) pairs.delete(id);
    }
  }
  const layoutKey = (key: string) => {
    const pair = key.startsWith("primary:") && pairs.get(key.slice("primary:".length));
    return pair ? `${PAIR_KEY_PREFIX}${pair.turnId}` : key;
  };
  const visibleMemberKeys = new Set([
    ...projection.primary.map(item => `primary:${item.id}`),
    ...[...renderedSatelliteIds].map(id => `satellite:${id}`),
  ].filter(key => !pageKeys || pageKeys.has(key)).map(layoutKey));
  const plan = buildSpatialClusterLayout(
    [
      ...projection.primary.flatMap((item, index) => {
        const pair = pairs.get(item.id);
        // A reply rides in its prompt's pair member; nothing else changes.
        if (pair !== undefined && pair.replyId === item.id) return [];
        const footprint = footprints.get(item.id)!;
        const replyFootprint = pair === undefined ? undefined : footprints.get(pair.replyId);
        return [{
          key: pair === undefined ? `primary:${item.id}` : `${PAIR_KEY_PREFIX}${pair.turnId}`,
          id: pair === undefined ? item.id : pair.turnId,
          kind: "primary" as const,
          sourceId: item.sourceId ?? "conversation:current",
          sourceTitle: item.sourceTitle ?? "Current conversation",
          sourceKind: item.sourceKind ?? "conversation",
          streamOrder: 0,
          rank: index + 1,
          footprintWidth: replyFootprint === undefined
            ? footprint.width
            : Math.max(footprint.width, replyFootprint.width),
          footprintHeight: replyFootprint === undefined
            ? footprint.height
            : footprint.height + PAIR_GAP + replyFootprint.height,
        }];
      }),
      ...(projection.satellites ?? [])
        .filter((item) => relationOrderBySatellite.has(item.id))
        .map((item) => {
          const order = relationOrderBySatellite.get(item.id);
          return {
            key: `satellite:${item.id}`,
            id: item.id,
            kind: "satellite" as const,
            sourceId: satelliteSource(item),
            sourceTitle: item.sourceTitle ?? (
              item.sessionId === undefined
                ? "Related source"
                : `Conversation ${compactSourceIdentity(item.sessionId)}`
            ),
            sourceKind: item.sourceKind ?? (
              item.sessionId === undefined ? "source" : "conversation"
            ),
            streamOrder: order?.streamOrder,
            rank: order?.rank,
          };
        }),
    ],
    mode === "sphere" ? "sphere" : "helix",
    {
      sourceFootprintWidth: sourceFootprint.width,
      sourceFootprintHeight: sourceFootprint.height,
      previous,
      visibleMemberKeys,
      orderedMemberKeys: page?.memberKeys.map(layoutKey),
      pageSize: page ? SOURCE_PAGE_SIZE : undefined,
    },
  );
  const extraMembers = new Map<string, number>();
  for (const item of projection.primary) {
    if (pairs.get(item.id)?.replyId !== item.id) continue;
    const source = item.sourceId ?? "conversation:current";
    extraMembers.set(source, (extraMembers.get(source) ?? 0) + 1);
  }
  return expandPairs(plan, pairs, footprints, extraMembers);
}

const PAIR_KEY_PREFIX = "pair:";
const PAIR_GAP = 0.04;

interface PrimaryPair {
  readonly turnId: string;
  readonly promptId: string;
  readonly replyId: string;
}

/**
 * A prompt and the reply Core produced for it form one tile: the prompt
 * strip docks onto the top edge of its reply pane. Pairing follows the
 * turn facts only; a prompt without a durable reply stays a lone member.
 */
function pairPrimariesByTurn(
  projection: SpatialRendererProjection,
): ReadonlyMap<string, PrimaryPair> {
  const byBrane = new Map<string, string>();
  for (const item of projection.primary) {
    if (item.braneId !== undefined && !byBrane.has(item.braneId)) {
      byBrane.set(item.braneId, item.id);
    }
  }
  const pairs = new Map<string, PrimaryPair>();
  for (const turn of projection.turns ?? []) {
    if (turn.outputMessageBraneId === null) continue;
    const promptId = byBrane.get(turn.submittedMessageBraneId);
    const replyId = byBrane.get(turn.outputMessageBraneId);
    if (
      promptId === undefined ||
      replyId === undefined ||
      promptId === replyId ||
      pairs.has(promptId) ||
      pairs.has(replyId)
    ) continue;
    const pair = { turnId: turn.turnId, promptId, replyId };
    pairs.set(promptId, pair);
    pairs.set(replyId, pair);
  }
  return pairs;
}

/** Replaces every pair member with its two stacked message positions. */
function expandPairs(
  plan: SpatialClusterLayoutPlan,
  pairs: ReadonlyMap<string, PrimaryPair>,
  footprints: ReadonlyMap<string, { readonly width: number; readonly height: number }>,
  extraMembers: ReadonlyMap<string, number>,
): SpatialClusterLayoutPlan {
  if (pairs.size === 0) return plan;
  const positions = new Map(plan.positions);
  const pairsByKey = new Map([...pairs.values()].map(pair => [`${PAIR_KEY_PREFIX}${pair.turnId}`, pair]));
  const sources = plan.sources.map((source) => {
    const { bitangent } = branePlaneBasis(source.normal);
    const memberKeys = source.memberKeys.flatMap((key) => {
      if (!key.startsWith(PAIR_KEY_PREFIX)) return [key];
      const pair = pairsByKey.get(key);
      const center = plan.positions.get(key);
      if (pair === undefined || center === undefined) return [];
      const prompt = footprints.get(pair.promptId)!;
      const reply = footprints.get(pair.replyId)!;
      const half = (prompt.height + PAIR_GAP + reply.height) * 0.5;
      positions.set(
        `primary:${pair.promptId}`,
        center.clone().addScaledVector(bitangent, half - prompt.height * 0.5),
      );
      positions.set(
        `primary:${pair.replyId}`,
        center.clone().addScaledVector(bitangent, -(half - reply.height * 0.5)),
      );
      positions.delete(key);
      return [`primary:${pair.promptId}`, `primary:${pair.replyId}`];
    });
    return { ...source, count: source.count + (extraMembers.get(source.sourceId) ?? 0), memberKeys };
  });
  return { ...plan, positions, sources };
}

function sourceItemIdentity(sourceId: string): string {
  return `${SOURCE_ITEM_PREFIX}${sourceId}`;
}

function compactSourceIdentity(value: string): string {
  return value.length <= 10 ? value : `${value.slice(0, 8)}\u2026`;
}

function createSourceCard(): HTMLButtonElement {
  const card = document.createElement("button");
  card.type = "button";
  card.className = "br-button spatial-card spatial-source-card";
  card.setAttribute("aria-pressed", "false");
  card.dataset.spatialFace = "front";
  card.append(sourceCardFace("front"), sourceCardFace("back"));
  return card;
}

function updateSourceCard(
  card: HTMLButtonElement,
  source: SpatialSourcePlacement,
  presentation: SpatialSourceCardPresentation,
): void {
  const count = `${source.count} ${source.count === 1 ? "brane" : "branes"}` +
    (source.memberKeys.length < source.count ? `, ${source.memberKeys.length} in view` : "");
  for (const part of card.querySelectorAll<HTMLElement>(
    ".spatial-source-card__kind",
  )) part.textContent = presentation.kind;
  for (const part of card.querySelectorAll<HTMLElement>(
    ".spatial-source-card__title",
  )) part.textContent = presentation.title;
  for (const part of card.querySelectorAll<HTMLElement>(
    ".spatial-source-card__summary",
  )) part.textContent = presentation.summary;
  for (const previews of card.querySelectorAll<HTMLElement>(
    ".spatial-source-card__media",
  )) renderSourceCardPreviews(previews, presentation.previews);
  card.dataset.spatialHasMedia = String(presentation.previews.length > 0);
  const previewLabel = sourceCardPreviewLabel(presentation.previews);
  const summaryLabel = presentation.summary === ""
    ? ""
    : `. ${presentation.summary}`;
  card.setAttribute(
    "aria-label",
    `Focus ${presentation.kind}: ${presentation.title}${summaryLabel}. ` +
    `${count}${previewLabel}.`,
  );
}

function sourceCardPreviewLabel(
  previews: readonly SpatialSourceCardPreview[],
): string {
  if (previews.length === 0) return "";
  const announced = previews.slice(0, 3).map((preview) => {
    const compact = preview.displayName.replace(/\s+/g, " ").trim();
    return compact.length <= 48 ? compact : `${compact.slice(0, 47)}…`;
  });
  const remainder = previews.length - announced.length;
  return ` and ${previews.length} ${previews.length === 1 ? "file preview" : "file previews"
    }: ${announced.join(", ")}${remainder > 0 ? `, and ${remainder} more` : ""}`;
}

function sourceCardFace(side: "front" | "back"): HTMLSpanElement {
  const face = document.createElement("span");
  face.className = `spatial-source-card__face spatial-source-card__face--${side}`;
  face.setAttribute("aria-hidden", "true");
  face.append(
    sourceCardPart("span", "spatial-source-card__kind"),
    sourceCardPart("strong", "spatial-source-card__title"),
    sourceCardPart("span", "spatial-source-card__summary"),
    sourceCardPart("span", "spatial-source-card__media"),
  );
  return face;
}

function sourceCardPresentation(
  source: SpatialSourcePlacement,
  memberByKey: ReadonlyMap<string, SpatialSourceCardMember>,
  readSourceId: string,
): SpatialSourceCardPresentation {
  const members = source.memberKeys.flatMap((key) => {
    const member = memberByKey.get(key);
    return member === undefined ? [] : [member];
  });
  return {
    kind: source.kind === "conversation"
      ? (source.sourceId === readSourceId ? "Current conversation" : "Related conversation")
      : source.kind === "module"
        ? "Module"
        : "Source",
    title: source.title,
    summary: sourceCardSummary(members),
    previews: sourceCardPreviews(members),
  };
}

function sourceCardSummary(
  members: readonly SpatialSourceCardMember[],
): string {
  const seen = new Set<string>();
  const candidates = members.flatMap((member, index) => {
    const summary = plainSpatialText(member.summary);
    const identity = summary.toLowerCase();
    if (summary === "" || seen.has(identity)) return [];
    seen.add(identity);
    return [{ summary, index }];
  }).sort((left, right) =>
    right.summary.length - left.summary.length || left.index - right.index
  );
  let result = "";
  for (const candidate of candidates.slice(0, 2)) {
    const next = result === ""
      ? candidate.summary
      : `${result} · ${candidate.summary}`;
    if (next.length > MAX_SOURCE_CARD_SUMMARY_CHARACTERS) {
      if (result !== "") break;
      return `${candidate.summary.slice(
        0,
        MAX_SOURCE_CARD_SUMMARY_CHARACTERS - 1,
      ).trimEnd()}…`;
    }
    result = next;
  }
  return result;
}

function sourceCardPreviews(
  members: readonly SpatialSourceCardMember[],
): readonly SpatialSourceCardPreview[] {
  const seen = new Set<string>();
  const previews: SpatialSourceCardPreview[] = [];
  // Use every already-resolved image first so a source with mixed artifacts
  // retains its visual identity, then fill remaining cells with file tiles.
  for (const member of members) {
    for (const preview of member.media ?? []) {
      if (seen.has(preview.identity)) continue;
      seen.add(preview.identity);
      previews.push({ ...preview, kind: "image" });
      if (previews.length === MAX_SOURCE_CARD_PREVIEWS) return previews;
    }
  }
  for (const member of members) {
    for (const file of member.files ?? []) {
      if (seen.has(file.identity)) continue;
      seen.add(file.identity);
      previews.push({ ...file, kind: "file" });
      if (previews.length === MAX_SOURCE_CARD_PREVIEWS) return previews;
    }
  }
  return previews;
}

function renderSourceCardPreviews(
  container: HTMLElement,
  previews: readonly SpatialSourceCardPreview[],
): void {
  container.replaceChildren(...previews.map((preview) => {
    if (preview.kind === "image") {
      const image = document.createElement("img");
      image.className = "spatial-source-card__thumbnail";
      image.src = preview.url;
      image.alt = "";
      image.draggable = false;
      image.setAttribute("aria-hidden", "true");
      return image;
    }
    const file = document.createElement("span");
    file.className = "spatial-source-card__file";
    file.setAttribute("aria-hidden", "true");
    file.textContent = spatialFileTypeLabel(
      preview.displayName,
      preview.mediaType,
    );
    return file;
  }));
}

function spatialFileTypeLabel(displayName: string, mediaType: string): string {
  const extension = displayName.match(/\.([a-z0-9]{1,8})$/i)?.[1];
  if (extension !== undefined) return extension.toUpperCase();
  const subtype = mediaType.split("/").at(1)?.split(/[;+]/, 1)[0]?.trim();
  return subtype === undefined || subtype === ""
    ? "FILE"
    : subtype.slice(0, 8).toUpperCase();
}

function sourceCardPart<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className: string,
): HTMLElementTagNameMap[K] {
  const part = document.createElement(tag);
  part.className = `br-button ${className}`;
  return part;
}
