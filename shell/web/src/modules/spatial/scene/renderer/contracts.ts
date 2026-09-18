import type {
  SpatialConversationMode,
} from "../conversation/contracts";
import type { SpatialSourceKind } from "../geometry/spatialClusterLayout";
import type {
  SemanticSatelliteInput,
  SemanticFieldPick,
  SemanticFieldProjectionStatus,
} from "../semantics/semanticParticleField";
import type {
  SemanticRelationInput,
  SemanticFieldInteraction,
} from "../semantics/semanticRelations";

export type SpatialRendererBackend = "webgpu" | "webgl";

export type SpatialRendererMode = SpatialConversationMode;

export interface SpatialRendererMedia {
  readonly identity: string;
  readonly displayName: string;
  readonly url: string;
}

export interface SpatialRendererFile {
  readonly identity: string;
  readonly displayName: string;
  readonly mediaType: string;
}

export interface SpatialRendererPrimary {
  readonly id: string;
  /** Canonical projection type used only to choose a presentation cluster. */
  readonly type?: string;
  readonly role: "user" | "assistant" | "neutral";
  readonly title: string;
  readonly summary: string;
  readonly createdAt?: string;
  /** Opaque owner of this disposable brane projection. */
  readonly sourceId?: string;
  readonly sourceTitle?: string;
  readonly sourceKind?: SpatialSourceKind;
  readonly media?: readonly SpatialRendererMedia[];
  readonly files?: readonly SpatialRendererFile[];
  /** The ordinary reader-mode DOM message used only as a position anchor. */
  readonly element: HTMLElement;
  /** The compact card projected into CSS3D in explicit spatial mode. */
  readonly cardElement: HTMLElement;
}

export interface SpatialRendererSatellite extends SemanticSatelliteInput {
  /** Opaque owner of this disposable brane projection. */
  readonly sourceId?: string;
  readonly sourceTitle?: string;
  readonly sourceKind?: SpatialSourceKind;
  readonly media?: readonly SpatialRendererMedia[];
  readonly files?: readonly SpatialRendererFile[];
  /** Ordinary-reader semantic card used only as a transition origin. */
  readonly readerElement?: HTMLElement;
}

export interface SpatialRendererRelation extends SemanticRelationInput {}

export interface SpatialRendererProjection {
  readonly readerRoot: HTMLElement;
  readonly composerRoot: HTMLElement;
  readonly primary: readonly SpatialRendererPrimary[];
  /** Validated cross-session semantic neighbors rendered around primaries. */
  readonly satellites?: readonly SpatialRendererSatellite[];
  readonly relations?: readonly SpatialRendererRelation[];
}

export interface SpatialRendererInteraction extends SemanticFieldInteraction {
  readonly hoveredPrimaryId?: string;
  readonly selectedPrimaryId?: string;
}

export interface SpatialRendererPick extends SemanticFieldPick {}

export interface SpatialRendererCallbacks {
  readonly onPrimaryHover?: (primaryId: string | undefined) => void;
  readonly onPrimarySelect?: (primaryId: string) => void;
  readonly onSatelliteHover?: (satelliteId: string | undefined) => void;
  readonly onSatelliteSelect?: (pick: SpatialRendererPick) => void;
  /** Returns keyboard focus to a stable, visible Shell control after card removal. */
  readonly onFocusedCardRemoved?: () => void;
  /** Called once when the mounted WebGL context is irrecoverably lost. */
  readonly onAccelerationLost?: () => void;
  /** Reports semantic labels withheld from GPU projection. */
  readonly onSemanticProjectionStatus?: (
    status: SemanticFieldProjectionStatus,
  ) => void;
}

export interface ThreeSpatialRenderer {
  readonly backend: SpatialRendererBackend;
  syncProjection(projection: SpatialRendererProjection): void;
  /** Snapshot current reader geometry immediately before spatial entry. */
  captureReaderTransition(): void;
  setMode(mode: SpatialRendererMode): void;
  setInteraction(interaction: SpatialRendererInteraction): void;
  focus(objectId: string): boolean;
  /** Clears renderer-owned source focus; returns whether one was active. */
  clearFocus(): boolean;
  pick(clientX: number, clientY: number): SpatialRendererPick | undefined;
  /** Re-read reader DOM coordinates after scrolling or virtualized layout. */
  refreshAnchors(): void;
  resize(): void;
  /** Temporary adapter for the previous spatial toolbar during integration. */
  setTransform(rotationDegrees: number, zoom: number): void;
  dispose(): void;
}

