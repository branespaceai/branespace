import type { AgentSessionView } from "../../../../contracts/agents/agentic";
import type {
  AgenticSpatialSurfaceV3,
  SpatialProviderBody,
  SpatialSemanticNavigationTarget,
  SpatialTurnFact,
} from "../../../../contracts/relevance/spatial";
import type { SpatialNeighborhoodController } from "../neighborhood/neighborhood";

interface SpatialSurfaceOptions {
  readonly viewId: string;
  readonly isActive: () => boolean;
  readonly getSession: () => AgentSessionView | undefined;
  readonly neighborhood: Pick<
    SpatialNeighborhoodController,
    "projection" | "freshness" | "problem" | "invalidate" | "loadMore"
  >;
  readonly resolveMessagePresentation: AgenticSpatialSurfaceV3["resolveMessagePresentation"];
  readonly previewArtifact?: NonNullable<AgenticSpatialSurfaceV3["previewArtifact"]>;
  readonly previewAcquiredFile?: AgenticSpatialSurfaceV3["previewAcquiredFile"];
  readonly navigateToTarget?: (
    target: SpatialSemanticNavigationTarget,
  ) => Promise<boolean>;
  /** Canonical turn facts already held by the view; see SpatialTurnFact. */
  readonly getTurnFacts?: () => readonly SpatialTurnFact[];
  /** Providers bound to the current Profile with Core's egress classes. */
  readonly getProviderBodies?: () => readonly SpatialProviderBody[];
}

interface SpatialSurfaceSource {
  readonly readerRoot: HTMLElement;
  readonly composerRoot: HTMLElement;
  readonly recoveryNotice?: AgenticSpatialSurfaceV3["recoveryNotice"];
  readonly getItems: AgenticSpatialSurfaceV3["getItems"];
}

/** Presentation-only publication of the owning Agentic view's exact projection. */
export class SpatialSurfacePublisher {
  readonly #listeners = new Set<() => void>();

  constructor(private readonly options: SpatialSurfaceOptions) { }

  snapshot(source: SpatialSurfaceSource): AgenticSpatialSurfaceV3 {
    return {
      apiVersion: 3,
      viewId: this.options.viewId,
      isActive: this.options.isActive,
      readerRoot: source.readerRoot,
      composerRoot: source.composerRoot,
      recoveryNotice: source.recoveryNotice,
      getItems: source.getItems,
      getSemanticNeighborhood: () => this.options.neighborhood.projection,
      getSemanticNeighborhoodFreshness: () => this.options.neighborhood.freshness,
      getSemanticNeighborhoodProblem: () => this.options.neighborhood.problem,
      refreshSemanticNeighborhood: () => this.options.neighborhood.invalidate(),
      getSemanticFocus: () => {
        const selected = this.options.getSession();
        if (selected === undefined || selected.turns.length === 0) return undefined;
        const latestCompletedTurn = [...selected.turns]
          .reverse()
          .find((candidate) => candidate.state === "completed");
        return {
          sessionId: selected.summary.sessionId,
          ...(selected.summary.archived ? { archived: true } : {}),
          sourceTitle: selected.summary.title,
          ...(latestCompletedTurn === undefined ? {} : {
            turnId: latestCompletedTurn.turnId,
            conversationRevision: latestCompletedTurn.latestEventSequence,
          }),
        };
      },
      loadMoreSemanticNeighborhood: () => this.options.neighborhood.loadMore(),
      getTurnFacts: () => this.options.getTurnFacts?.() ?? [],
      getProviderBodies: () => this.options.getProviderBodies?.() ?? [],
      resolveMessagePresentation: this.options.resolveMessagePresentation,
      ...(this.options.previewArtifact === undefined
        ? {}
        : { previewArtifact: this.options.previewArtifact }),
      ...(this.options.previewAcquiredFile && { previewAcquiredFile: this.options.previewAcquiredFile }),
      navigateToTarget: (target) =>
        this.options.navigateToTarget?.(target) ?? Promise.resolve(false),
      subscribe: (listener) => {
        this.#listeners.add(listener);
        return {
          dispose: () => {
            this.#listeners.delete(listener);
          },
        };
      },
    };
  }

  notify(): void {
    for (const listener of this.#listeners) {
      try {
        listener();
      } catch {
        // A presentation enhancement cannot break the Agentic reader.
      }
    }
  }

  dispose(): void {
    this.#listeners.clear();
  }
}
