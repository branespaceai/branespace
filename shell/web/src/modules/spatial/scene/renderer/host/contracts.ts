import type {
  SpatialConversationMode,
} from "../../conversation/contracts";
import type { SpatialSourceKind } from "../../geometry/spatialClusterLayout";
import type {
  SemanticSatelliteInput,
  SemanticFieldPick,
  SemanticFieldProjectionStatus,
} from "../../semantics/semanticParticleField";
import type {
  SemanticRelationInput,
  SemanticFieldInteraction,
} from "../../semantics/semanticRelations";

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
  /** Canonical message identity, when this primary projects a durable message. */
  readonly braneId?: string;
  /** Canonical turn identity, when this primary projects a durable message. */
  readonly turnId?: string;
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

export type SpatialRendererTurnState =
  | "queued"
  | "running"
  | "cancellation_requested"
  | "cancelled"
  | "completed"
  | "failed"
  | "outcome_unknown";

export interface SpatialRendererToolActivity {
  readonly kind: "started" | "progress" | "completed" | "failed";
  readonly toolName: string | null;
  readonly timestamp: string;
}

/** Canonical turn facts; the renderer never derives more than these say. */
export interface SpatialRendererTurn {
  readonly turnId: string;
  readonly state: SpatialRendererTurnState;
  readonly submittedMessageBraneId: string;
  readonly outputMessageBraneId: string | null;
  readonly modelProviderId: string;
  readonly modelProviderPluginId: string;
  readonly modelId: string;
  readonly startedAt: string | null;
  readonly terminalAt: string | null;
  readonly attachmentCount: number;
  readonly outputArtifactCount: number;
  readonly acquiredArtifactCount: number;
  readonly providerFailureCode: string | null;
  readonly toolActivity: readonly SpatialRendererToolActivity[];
  readonly awaitingApproval: boolean;
}

/** One bound provider with Core's own provider and data-egress classes. */
export interface SpatialRendererProviderBody {
  readonly role: "leaf_model" | "memory_embedding" | "image_generation" | "web_search";
  readonly providerId: string;
  readonly providerPluginId: string;
  readonly modelId: string;
  readonly providerClass: string | null;
  readonly dataEgressClass: string;
  readonly connectionTypeId: string | null;
  readonly grantState: "active" | "missing" | "revoked";
}

export interface SpatialRendererProjection {
  readonly sourcePage?: SpatialSourcePage;
  readonly refreshingSourceKinds?: readonly SpatialSourceKind[];
  readonly readerRoot: HTMLElement;
  readonly composerRoot: HTMLElement;
  readonly primary: readonly SpatialRendererPrimary[];
  /** Validated cross-session semantic neighbors rendered around primaries. */
  readonly satellites?: readonly SpatialRendererSatellite[];
  readonly relations?: readonly SpatialRendererRelation[];
  /** Canonical turn facts for run gyroscopes and provenance threads. */
  readonly turns?: readonly SpatialRendererTurn[];
  /** Bound providers placed by egress class around the source globe. */
  readonly bodies?: readonly SpatialRendererProviderBody[];
  /** Core's relevance work for this view: still pending, or settled. */
  readonly indexing?: { readonly pending: boolean };
}

/** One readable window into the current source's real members. */
export interface SpatialSourcePage {
  readonly sourceId: string;
  readonly pageIndex: number;
  readonly memberKeys: readonly string[];
  readonly total: number;
  readonly refreshing?: boolean;
}

export interface SpatialRendererInteraction extends SemanticFieldInteraction {
  readonly hoveredPrimaryId?: string;
  readonly selectedPrimaryId?: string;
}

export interface SpatialRendererPick extends SemanticFieldPick {}

/** An interactive view in hand: the pane on screen and the particle it stands for. */
export interface SpatialRendererInstrument {
  readonly satelliteId: string;
  readonly element: HTMLElement;
}

/** Instrument facts of the current frame: where the camera is and what is shown. */
export interface SpatialRendererReadout {
  /** Camera bearing around the pivot's vertical axis, degrees from the home view. */
  readonly azimuthDegrees: number;
  /** Camera elevation above the pivot plane, degrees. */
  readonly elevationDegrees: number;
  /** Camera distance from the orbit pivot in scene units. */
  readonly distance: number;
  readonly messages: number;
  readonly related: number;
  /** One entry per source card on the map, including the current conversation. */
  readonly sources: Readonly<Record<SpatialSourceKind, number>>;
  /** Core still has relevance work pending for this view. */
  readonly indexing: boolean;
}

export interface SpatialRendererCallbacks {
  readonly onSourceFocus?: (sourceId: string | undefined) => void;
  readonly onPrimaryHover?: (primaryId: string | undefined) => void;
  readonly onPrimarySelect?: (primaryId: string) => void;
  readonly onSatelliteHover?: (satelliteId: string | undefined) => void;
  readonly onSatelliteSelect?: (pick: SpatialRendererPick) => void;
  /** Close the inspector before switching to another frame through the scene. */
  readonly onDismissSelection?: () => void;
  /** Returns keyboard focus to a stable, visible Shell control after card removal. */
  readonly onFocusedCardRemoved?: () => void;
  /** Called once when the mounted WebGL context is irrecoverably lost. */
  readonly onAccelerationLost?: () => void;
  /** Reports semantic labels withheld from GPU projection. */
  readonly onSemanticProjectionStatus?: (
    status: SemanticFieldProjectionStatus,
  ) => void;
  /**
   * Reports camera bearing and rendered counts whenever the rounded values
   * change in a spatial mode; `undefined` once the reader is back.
   */
  readonly onFrameReadout?: (readout: SpatialRendererReadout | undefined) => void;
}

export interface ThreeSpatialRenderer {
  readonly backend: SpatialRendererBackend;
  syncProjection(projection: SpatialRendererProjection): void;
  /** Snapshot current reader geometry immediately before spatial entry. */
  captureReaderTransition(): void;
  setMode(mode: SpatialRendererMode): void;
  setInteraction(interaction: SpatialRendererInteraction): void;
  /** Attaches the scene to a projected view's particle, or lets it go. */
  setInstrument(instrument: SpatialRendererInstrument | undefined): void;
  /** Flies to the table framing: high above the pivot, looking down over the grid. */
  frameTable(): void;
  focus(objectId: string): boolean;
  /** Goes back one level. A member-only return leaves a source or overview in place. */
  clearFocus(memberOnly?: boolean): boolean;
  pick(clientX: number, clientY: number): SpatialRendererPick | undefined;
  /** Re-read reader DOM coordinates after scrolling or virtualized layout. */
  refreshAnchors(): void;
  resize(): void;
  /** Temporary adapter for the previous spatial toolbar during integration. */
  setTransform(rotationDegrees: number, zoom: number): void;
  dispose(): void;
}

