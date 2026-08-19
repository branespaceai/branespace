import type { Disposable } from "../composition/contracts";

export const AGENTIC_SPATIAL_EXTENSION_TARGET =
  "ai.branespace.agentic.spatial-surface.v1";

export type SpatialSemanticRole = "user" | "assistant" | "neutral";

export interface SpatialSemanticItem {
  readonly id: string;
  readonly type: string;
  readonly role: SpatialSemanticRole;
  readonly title: string;
  readonly summary: string;
  readonly element: HTMLElement;
}

/**
 * Same-realm, presentation-only seam between two audited bundled modules.
 * It carries no Core client, durable mutation, bearer, presenter material, or
 * approval operation. DOM references and spatial state are intentionally
 * ephemeral and die with the owning view.
 */
export interface AgenticSpatialSurfaceV1 {
  readonly apiVersion: 1;
  readonly viewId: string;
  readonly readerRoot: HTMLElement;
  readonly composerRoot: HTMLElement;
  getItems(): readonly SpatialSemanticItem[];
  subscribe(listener: () => void): Disposable;
}
