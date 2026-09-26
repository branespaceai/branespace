import { withDeadline } from "../../../composition/lifecycle";
import type {
  AgenticHostOperations,
  AgentSessionSummary,
} from "../../../contracts/agents/agentic";
import type { SpatialCandidateCorpusMonitor } from "./spatialCandidateCorpus";

type SessionWorkspace = Pick<
  AgenticHostOperations["sessionWorkspace"],
  "listAgentSessions" | "waitForAgentSessionCorpusRevision"
>;
interface SessionCorpusObserverOptions {
  readonly workspace: () => SessionWorkspace | undefined;
  readonly monitor: SpatialCandidateCorpusMonitor;
  readonly onCatalog: (sessions: readonly AgentSessionSummary[]) => void;
}
const SPATIAL_CANDIDATE_CORPUS_WAIT_MS = 15_000;
const SPATIAL_CANDIDATE_CORPUS_REQUEST_DEADLINE_MS = 18_000;
const SPATIAL_CANDIDATE_CORPUS_RETRY_MS = 1_000;
const SPATIAL_CANDIDATE_CORPUS_LIMIT = 100;
const SESSION_RECONCILIATION_DEADLINE_MS = 3_000;

/** Fences metadata publication against the current authenticated corpus observation. */
export function createSessionCorpusObserver(
  options: SessionCorpusObserverOptions,
) {
  let destroyed = false;
  let spatialCandidateCorpusMonitorTimer: number | undefined;
  let spatialCandidateCorpusMonitorController: AbortController | undefined;
  let spatialCandidateCorpusRevision: number | undefined;
  let spatialCandidateCorpusNeedsCatalogFence = true;

  function stopSpatialCandidateCorpusMonitor(): void {
    if (spatialCandidateCorpusMonitorTimer !== undefined) {
      window.clearTimeout(spatialCandidateCorpusMonitorTimer);
      spatialCandidateCorpusMonitorTimer = undefined;
    }
    spatialCandidateCorpusMonitorController?.abort();
    spatialCandidateCorpusMonitorController = undefined;
    spatialCandidateCorpusRevision = undefined;
    spatialCandidateCorpusNeedsCatalogFence = true;
  }

  function scheduleSpatialCandidateCorpusObservation(
    workspace: SessionWorkspace,
    delayMilliseconds: number,
  ): void {
    if (
      destroyed ||
      options.workspace() !== workspace ||
      spatialCandidateCorpusMonitorTimer !== undefined
    ) {
      return;
    }
    spatialCandidateCorpusMonitorTimer = window.setTimeout(() => {
      spatialCandidateCorpusMonitorTimer = undefined;
      void observeSpatialCandidateCorpus(workspace);
    }, delayMilliseconds);
  }

  function startSpatialCandidateCorpusMonitor(
    workspace: SessionWorkspace,
  ): void {
    scheduleSpatialCandidateCorpusObservation(workspace, 0);
  }

  async function observeSpatialCandidateCorpus(
    workspace: SessionWorkspace,
  ): Promise<void> {
    if (
      destroyed ||
      options.workspace() !== workspace ||
      spatialCandidateCorpusMonitorController !== undefined
    ) {
      return;
    }
    const controller = new AbortController();
    spatialCandidateCorpusMonitorController = controller;
    let retryDelay = 0;
    try {
      const afterRevision = spatialCandidateCorpusRevision ?? 0;
      const observation = await withDeadline(
        workspace.waitForAgentSessionCorpusRevision({
          afterRevision,
          waitMilliseconds:
            spatialCandidateCorpusRevision === undefined ||
              spatialCandidateCorpusNeedsCatalogFence
              ? 0
              : SPATIAL_CANDIDATE_CORPUS_WAIT_MS,
          signal: controller.signal,
        }),
        SPATIAL_CANDIDATE_CORPUS_REQUEST_DEADLINE_MS,
        "Spatial candidate corpus observation",
      );
      if (
        destroyed ||
        controller.signal.aborted ||
        options.workspace() !== workspace
      ) {
        return;
      }
      const advanced = observation.revision > afterRevision;
      const feedbackOnly = observation.feedbackOnly === true &&
        spatialCandidateCorpusRevision !== undefined && !spatialCandidateCorpusNeedsCatalogFence;
      if (
        spatialCandidateCorpusRevision === undefined ||
        spatialCandidateCorpusNeedsCatalogFence ||
        advanced && !feedbackOnly
      ) {
        const catalog = await withDeadline(
          workspace.listAgentSessions({
            limit: SPATIAL_CANDIDATE_CORPUS_LIMIT,
            signal: controller.signal,
          }),
          SESSION_RECONCILIATION_DEADLINE_MS,
          "Spatial candidate catalog fence",
        );
        if (
          destroyed ||
          controller.signal.aborted ||
          options.workspace() !== workspace
        ) {
          return;
        }
        options.onCatalog(catalog.sessions);
        spatialCandidateCorpusNeedsCatalogFence = false;
      }
      spatialCandidateCorpusRevision = observation.revision;
      options.monitor.observeRevision(observation.revision, feedbackOnly);
    } catch {
      if (!controller.signal.aborted && !destroyed) {
        // A failed authenticated observation proves neither continued currency
        // nor a specific change. Retained semantic projections become stale
        // immediately; a successful catalog fence is required before any
        // replacement projection may become current.
        options.monitor.markUnavailable();
        spatialCandidateCorpusNeedsCatalogFence = true;
        retryDelay = SPATIAL_CANDIDATE_CORPUS_RETRY_MS;
      }
    } finally {
      controller.abort();
      if (spatialCandidateCorpusMonitorController === controller) {
        spatialCandidateCorpusMonitorController = undefined;
      }
      scheduleSpatialCandidateCorpusObservation(workspace, retryDelay);
    }
  }

  return {
    stop: stopSpatialCandidateCorpusMonitor,
    start: startSpatialCandidateCorpusMonitor,
    markUnavailable: () => options.monitor.markUnavailable(),
    invalidate: () => options.monitor.invalidate(),
    restoreBaseline(revision: number): void {
      spatialCandidateCorpusRevision = revision;
      spatialCandidateCorpusNeedsCatalogFence = false;
      options.monitor.observeRevision(revision);
    },
    dispose(): void {
      destroyed = true;
      stopSpatialCandidateCorpusMonitor();
    },
  };
}
