import type { ImportedLocalArtifact } from "../../../../contracts/agents/agentic";
import type { SpatialSemanticItem, SpatialSemanticNavigationTarget } from "../../../../contracts/relevance/spatial";
import type { WorkspaceElements } from "../../workspace/view";
import { supportsSafeRasterPreview } from "../../artifacts/composition/attachments";

const MAX_SPATIAL_HISTORY_ITEMS = 50;
const MAX_SPATIAL_PROJECTION_ITEMS = 64;

export function collectSpatialItems(
  elements: WorkspaceElements,
  sessionId: string,
  requiredSourceBraneIds: readonly string[] = [],
): readonly SpatialSemanticItem[] {
  const items: SpatialSemanticItem[] = [];
  if (
    !elements.resultSection.hidden &&
    elements.result.dataset.spatialReady === "true"
  ) {
    items.push({
      id: "current-agent-run-result",
      type: "agent.run.result",
      role: "assistant",
      title: "Current Agent Run",
      summary: boundedSpatialText(
        elements.result.textContent ?? "Current Agent Run result",
      ),
      element: elements.resultSection,
    });
  }
  const remaining = Math.max(0, MAX_SPATIAL_PROJECTION_ITEMS - items.length);
  const requiredBraneIds = [
    ...new Set(requiredSourceBraneIds.filter((braneId) => braneId.length > 0)),
  ].slice(0, MAX_SPATIAL_PROJECTION_ITEMS);
  const required = new Set(requiredBraneIds);
  const exactByBraneId = new Map<
    string,
    { readonly item: SpatialSemanticItem; readonly domIndex: number }
  >();
  const recent: Array<{
    readonly item: SpatialSemanticItem;
    readonly domIndex: number;
  }> = [];
  for (const [domIndex, child] of Array.from(elements.history.children).entries()) {
    if (!(child instanceof HTMLElement)) continue;
    const item = spatialItemFromHistoryElement(child, sessionId);
    if (item === undefined) continue;
    const retained = { item, domIndex };
    if (
      item.braneId !== undefined &&
      required.has(item.braneId) &&
      !exactByBraneId.has(item.braneId)
    ) {
      exactByBraneId.set(item.braneId, retained);
    }
    recent.push(retained);
    if (recent.length > MAX_SPATIAL_HISTORY_ITEMS) recent.shift();
  }
  const selected = new Map<
    string,
    { readonly item: SpatialSemanticItem; readonly domIndex: number }
  >();
  for (const braneId of requiredBraneIds) {
    if (selected.size >= remaining) break;
    const retained = exactByBraneId.get(braneId);
    if (retained !== undefined) selected.set(retained.item.id, retained);
  }
  for (const retained of [...recent].reverse()) {
    if (selected.size >= remaining) break;
    selected.set(retained.item.id, retained);
  }
  items.push(
    ...[...selected.values()]
      .sort((left, right) => left.domIndex - right.domIndex)
      .map((retained) => retained.item),
  );
  return items;
}

function spatialItemFromHistoryElement(
  child: HTMLElement,
  sessionId: string,
): SpatialSemanticItem | undefined {
  const id = child.dataset.spatialId;
  const title = child.dataset.spatialTitle;
  const summary = child.dataset.spatialSummary;
  const type = child.dataset.spatialType;
  const role = child.dataset.spatialRole;
  if (
    id === undefined ||
    title === undefined ||
    summary === undefined ||
    type === undefined ||
    (role !== "user" && role !== "assistant" && role !== "neutral")
  ) {
    return undefined;
  }
  return {
    id: `spatial:${type}:${id}`,
    braneId: id,
    type,
    role,
    title,
    summary,
    createdAt: child.dataset.spatialCreatedAt,
    sourceRevision: spatialSourceRevision(child),
    target: spatialNavigationTarget(sessionId, child, id),
    element: child,
  };
}

export function spatialSourceRevision(child: HTMLElement): number | undefined {
  const revision = Number(child.dataset.spatialSourceRevision);
  return Number.isSafeInteger(revision) && revision > 0 ? revision : undefined;
}

function spatialNavigationTarget(
  sessionId: string,
  child: HTMLElement,
  messageBraneId: string,
): SpatialSemanticNavigationTarget | undefined {
  const turnId = child.dataset.spatialTurnId;
  if (turnId === undefined) return undefined;
  return { sessionId, turnId, messageBraneId };
}

export function spatialMessageSummary(
  blocks: readonly string[],
  artifacts: readonly ImportedLocalArtifact[],
  verb: "Attached" | "Created",
  fallback: string,
): string {
  const text = blocks.join("\n");
  if (text.trim().length > 0) return boundedSpatialText(text);
  const images = artifacts.filter((artifact) =>
    supportsSafeRasterPreview(artifact.mediaType),
  );
  if (images.length > 0) {
    const names = images.map((artifact) => artifact.displayName).join(", ");
    return boundedSpatialText(
      `${verb} ${images.length === 1 ? "image" : `${images.length} images`}: ${names}`,
    );
  }
  if (artifacts.length > 0) {
    const names = artifacts.map((artifact) => artifact.displayName).join(", ");
    return boundedSpatialText(
      `${verb} ${artifacts.length === 1 ? "file" : `${artifacts.length} files`}: ${names}`,
    );
  }
  return boundedSpatialText(fallback);
}

export function boundedSpatialText(value: string): string {
  const normalized = value.replace(/\s+/g, " ").trim();
  return normalized.length <= 280
    ? normalized
    : `${normalized.slice(0, 277)}…`;
}
