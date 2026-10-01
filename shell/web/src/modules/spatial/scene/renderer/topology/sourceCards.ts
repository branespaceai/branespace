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

  updateSelection(selectedSourceId: string | undefined): void {
    for (const [sourceId, card] of this.#cards) {
      card.classList.toggle("spatial-source-card--selected", sourceId === selectedSourceId);
      card.setAttribute("aria-pressed", String(sourceId === selectedSourceId));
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
    const items: SpatialConversationItem[] = sources.map((source) => {
      let card = this.#cards.get(source.sourceId);
      if (card === undefined) {
        card = createSourceCard();
        this.#cards.set(source.sourceId, card);
      }
      updateSourceCard(
        card,
        source,
        sourceCardPresentation(source, projection),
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
): SpatialClusterLayoutPlan {
  const sourceFootprint = conversation.measureSpatialPixelFootprint(
    SOURCE_CARD_WIDTH_PX,
    SOURCE_CARD_HEIGHT_PX,
    SOURCE_CARD_SCALE,
  );
  const relationOrderBySatellite = new Map<
    string,
    { readonly streamOrder: number; readonly rank: number }
  >();
  for (const relation of projection.relations ?? []) {
    const candidate = {
      streamOrder: relation.streamOrder ?? Number.MAX_SAFE_INTEGER,
      rank: relation.rank ?? Number.MAX_SAFE_INTEGER,
    };
    const current = relationOrderBySatellite.get(relation.satelliteId);
    if (
      current === undefined ||
      candidate.streamOrder < current.streamOrder ||
      (candidate.streamOrder === current.streamOrder &&
        candidate.rank < current.rank)
    ) {
      relationOrderBySatellite.set(relation.satelliteId, candidate);
    }
  }
  const connectedSatelliteIds = new Set(
    [...relationOrderBySatellite.keys()].filter((satelliteId) =>
      renderedSatelliteIds.has(satelliteId)
    ),
  );
  const footprints = new Map(projection.primary.map((item) => [
    item.id,
    conversation.measureSpatialFootprint({ ...item, spatialScale: PRIMARY_BRANE_SCALE }),
  ]));
  const pairs = pairPrimariesByTurn(projection);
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
        .filter((item) => connectedSatelliteIds.has(item.id))
        .map((item) => {
          const order = relationOrderBySatellite.get(item.id);
          return {
            key: `satellite:${item.id}`,
            id: item.id,
            kind: "satellite" as const,
            sourceId: item.sourceId ?? (
              item.sessionId === undefined
                ? "source:related"
                : `conversation:${item.sessionId}`
            ),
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
    },
  );
  return expandPairs(plan, pairs, footprints);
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
): SpatialClusterLayoutPlan {
  if (pairs.size === 0) return plan;
  const positions = new Map(plan.positions);
  const sources = plan.sources.map((source) => {
    const { bitangent } = branePlaneBasis(source.normal);
    const memberKeys = source.memberKeys.flatMap((key) => {
      if (!key.startsWith(PAIR_KEY_PREFIX)) return [key];
      const pair = [...pairs.values()].find(
        (candidate) => `${PAIR_KEY_PREFIX}${candidate.turnId}` === key,
      );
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
    return { ...source, memberKeys };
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
  const count = `${source.count} ${source.count === 1 ? "brane" : "branes"}`;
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
  projection: SpatialRendererProjection,
): SpatialSourceCardPresentation {
  const memberByKey = new Map<string, SpatialSourceCardMember>([
    ...projection.primary.map((item) => [
      `primary:${item.id}`,
      { summary: item.summary, media: item.media, files: item.files },
    ] as const),
    ...(projection.satellites ?? []).map((item) => [
      `satellite:${item.id}`,
      { summary: item.summary, media: item.media, files: item.files },
    ] as const),
  ]);
  const members = source.memberKeys.flatMap((key) => {
    const member = memberByKey.get(key);
    return member === undefined ? [] : [member];
  });
  return {
    kind: source.kind === "conversation"
      ? "Conversation"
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
