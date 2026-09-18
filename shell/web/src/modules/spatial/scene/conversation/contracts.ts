import type { DomAnchorItem } from "../geometry/domAnchorProvider";

export type SpatialConversationMode = "reader" | "helix" | "sphere";

export interface SpatialConversationItem extends DomAnchorItem {
  readonly cardElement: HTMLElement;
  /** Shell-private identity for disposable cards outside the canonical ID lane. */
  readonly internalKey?: symbol;
  /** Relative full-spatial size. Reader-entry geometry remains exact. */
  readonly spatialScale?: number;
  /** False for Shell-derived source nodes that are not semantic anchors. */
  readonly semanticAnchor?: boolean;
  /** True only when the DOM card intentionally exposes a readable rear face. */
  readonly doubleSidedDepth?: boolean;
}

export interface SpatialConversationInteraction {
  readonly hoveredPrimaryId?: string;
  readonly selectedPrimaryId?: string;
  /** Whether canonical relation resolution has produced an active focus. */
  readonly focusActive?: boolean;
  /** Primary endpoints that remain prominent while relation focus is active. */
  readonly emphasizedPrimaryIds?: ReadonlySet<string>;
}

export interface SpatialConversationCallbacks {
  readonly onInvalidate: () => void;
  readonly onFocusedCardRemoved?: () => void;
  readonly onPrimaryHover?: (
    primaryId: string | undefined,
    internalKey?: symbol,
  ) => void;
  readonly onPrimaryFocus?: (primaryId: string, internalKey?: symbol) => void;
  readonly onPrimaryBlur?: (primaryId: string, internalKey?: symbol) => void;
  readonly onPrimarySelect?: (primaryId: string, internalKey?: symbol) => void;
}
