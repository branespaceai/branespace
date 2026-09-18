import { createSignal, type Accessor } from "solid-js";
import type { FrontendViewSnapshot } from "../../../composition/contracts";
import type { FrontendViewManager } from "../../../composition/viewManager";
import type { AgentSessionSummary } from "../../../contracts/agents/agentic";
import type { SpatialSemanticNavigationTarget } from "../../../contracts/relevance/spatial";
import type { PluginWorkspaceViewInstance } from "../../pluginViews/PluginWorkspaceView";
import type { SemanticNavigationTargetBroker } from "./semanticNavigationTargetBroker";
import {
  CANONICAL_SESSION_ID,
  sessionIdForView,
} from "../sessions/sessionViewIdentity";
import {
  requestedSemanticNavigationTargetFromUrl,
  requestedSessionIdFromUrl,
  sameSemanticNavigationTarget,
  setSelectedSessionUrl,
} from "./sessionLocation";

interface WorkspaceNavigationOptions {
  readonly views: Pick<FrontendViewManager, "activeViewId" | "activateView">;
  readonly viewSnapshots: Accessor<ReadonlyMap<string, FrontendViewSnapshot>>;
  readonly pluginInstances: Accessor<ReadonlyMap<string, PluginWorkspaceViewInstance>>;
  readonly viewIds: Accessor<readonly string[]>;
  readonly sessionSummaries: Accessor<ReadonlyMap<string, AgentSessionSummary>>;
  readonly archivedSessions: Accessor<readonly AgentSessionSummary[]>;
  readonly safeMode: Accessor<boolean>;
  readonly targets: Pick<SemanticNavigationTargetBroker, "publish">;
  readonly onActivate?: () => void;
  readonly createSessionView: (
    sessionId: string,
    title: string,
    focus?: boolean,
  ) => string | undefined;
}

export interface WorkspaceTabScrollState {
  readonly overflowing: boolean;
  readonly canScrollBackward: boolean;
  readonly canScrollForward: boolean;
}

const SEMANTIC_NAVIGATION_DEADLINE_MS = 35_000;
const SEMANTIC_NAVIGATION_HIGHLIGHT_MS = 3_000;
type SemanticNavigationHistoryMode = "preserve" | "push";

/** Owns ephemeral browser navigation, exact-target focus, and the tab strip lifetime. */
export function createWorkspaceNavigation(
  options: WorkspaceNavigationOptions,
) {
  const [activePluginViewId, setActivePluginViewId] = createSignal<string>();
  const [computerOperationApprovalAttention, setComputerOperationApprovalAttention] =
    createSignal<ReadonlySet<string>>(new Set());
  const [tabScrollState, setTabScrollState] = createSignal<WorkspaceTabScrollState>({
    overflowing: false,
    canScrollBackward: false,
    canScrollForward: false,
  });
  const tabElements = new Map<string, HTMLButtonElement>();
  let destroyed = false;
  let workspaceRoot: HTMLElement | undefined;
  let semanticNavigationController: AbortController | undefined;
  let semanticNavigationSequence = 0;
  let semanticNavigationViewId: string | undefined;
  let semanticNavigationHighlight: HTMLElement | undefined;
  let semanticNavigationHighlightTimeout: number | undefined;
  let tabList: HTMLDivElement | undefined;
  let tabListResizeObserver: ResizeObserver | undefined;
  let tabScrollAnimationFrame: number | undefined;

  async function navigateToAgenticSemanticTarget(
    target: SpatialSemanticNavigationTarget,
    historyMode: SemanticNavigationHistoryMode = "push",
  ): Promise<boolean> {
    if (
      destroyed ||
      options.safeMode() ||
      !CANONICAL_SESSION_ID.test(target.sessionId) ||
      !CANONICAL_SESSION_ID.test(target.messageBraneId) ||
      !CANONICAL_SESSION_ID.test(target.turnId) ||
      options.archivedSessions().some(
        (summary) => summary.sessionId === target.sessionId,
      )
    ) {
      return false;
    }
    clearSemanticNavigationTarget();
    const existing = [...options.viewSnapshots().values()].find(
      (snapshot) => sessionIdForView(snapshot) === target.sessionId,
    );
    let viewId: string;
    if (existing !== undefined) {
      viewId = existing.instance.id;
      activateAndFocus(viewId, false);
    } else {
      const summary = options.sessionSummaries().get(target.sessionId);
      const createdViewId = options.createSessionView(
        target.sessionId,
        summary?.title ?? "Related conversation",
        true,
      );
      if (createdViewId === undefined) {
        return false;
      }
      viewId = createdViewId;
      options.views.activateView(viewId);
      options.onActivate?.();
      setActivePluginViewId(undefined);
      revealTab(viewId, true);
    }
    const navigationSequence = semanticNavigationSequence;
    if (historyMode === "push") {
      setSelectedSessionUrl(target.sessionId, target, "push");
    }
    options.targets.publish(viewId, target);
    const focused = await focusSemanticMessageAfterRender(viewId, target);
    if (
      !focused &&
      !destroyed &&
      navigationSequence === semanticNavigationSequence &&
      sameSemanticNavigationTarget(
        requestedSemanticNavigationTargetFromUrl(),
        target,
      )
    ) {
      // The active conversation changed, but Core could not prove the exact
      // message target. Keep the session URL truthful without retaining a
      // broken message deep link.
      setSelectedSessionUrl(target.sessionId);
    }
    return focused;
  }

  function navigateToRequestedBrowserLocation(): void {
    if (destroyed || options.safeMode()) return;
    clearSemanticNavigationTarget();
    const target = requestedSemanticNavigationTargetFromUrl();
    const sessionId = target?.sessionId ?? requestedSessionIdFromUrl();
    if (sessionId === undefined) return;
    if (
      options.archivedSessions().some(
        (summary) => summary.sessionId === sessionId,
      )
    ) {
      setVisibleWorkspaceSessionUrl();
      return;
    }
    if (target !== undefined) {
      void navigateToAgenticSemanticTarget(target, "preserve");
      return;
    }
    const existing = [...options.viewSnapshots().values()].find(
      (snapshot) => sessionIdForView(snapshot) === sessionId,
    );
    if (existing !== undefined) {
      activateAndFocus(existing.instance.id);
      return;
    }
    const summary = options.sessionSummaries().get(sessionId);
    const viewId = options.createSessionView(
      sessionId,
      summary?.title ?? "Restoring session…",
      true,
    );
    if (viewId !== undefined) {
      options.views.activateView(viewId);
      setSelectedSessionUrl(sessionId);
    }
  }

  function setVisibleWorkspaceSessionUrl(): void {
    const activeViewId = options.views.activeViewId;
    setSelectedSessionUrl(
      activePluginViewId() !== undefined || activeViewId === undefined
        ? undefined
        : sessionIdForView(options.viewSnapshots().get(activeViewId)),
    );
  }

  function focusSemanticMessageAfterRender(
    viewId: string,
    target: SpatialSemanticNavigationTarget,
  ): Promise<boolean> {
    const root = workspaceRoot;
    if (root === undefined) return Promise.resolve(false);
    const controller = new AbortController();
    semanticNavigationController = controller;
    semanticNavigationViewId = viewId;
    return new Promise<boolean>((resolve) => {
      let settled = false;
      let observer: MutationObserver | undefined;
      let deadline: number | undefined;
      const finish = (found: boolean): void => {
        if (settled) return;
        settled = true;
        observer?.disconnect();
        if (deadline !== undefined) window.clearTimeout(deadline);
        if (semanticNavigationController === controller) {
          semanticNavigationController = undefined;
          semanticNavigationViewId = undefined;
        }
        resolve(found);
      };
      const focusTarget = (): boolean => {
        if (settled || controller.signal.aborted) return false;
        const pane = Array.from(
          root.querySelectorAll<HTMLElement>(".workspace-pane"),
        ).find((candidate) => candidate.id === `workspace-panel-${viewId}`);
        if (pane === undefined || pane.hidden) return false;
        const profile = pane?.querySelector<HTMLFormElement>(".agentic-form");
        const reader = pane?.querySelector<HTMLElement>(".agentic-reader");
        if (
          profile?.getAttribute("aria-busy") === "true" ||
          reader?.getAttribute("aria-busy") === "true"
        ) {
          return false;
        }
        const message = Array.from(
          pane?.querySelectorAll<HTMLElement>("[data-spatial-id]") ?? [],
        ).find(
          (candidate) =>
            candidate.dataset.spatialId === target.messageBraneId &&
            candidate.dataset.spatialTurnId === target.turnId,
        );
        if (message === undefined) return false;
        semanticNavigationHighlight = message;
        message.classList.add("agentic-session-message--semantic-target");
        message.scrollIntoView?.({
          block: "center",
          behavior: prefersReducedMotion() ? "auto" : "smooth",
        });
        message.focus({ preventScroll: true });
        semanticNavigationHighlightTimeout = window.setTimeout(() => {
          if (semanticNavigationHighlight === message) {
            message.classList.remove("agentic-session-message--semantic-target");
            semanticNavigationHighlight = undefined;
          }
          semanticNavigationHighlightTimeout = undefined;
        }, SEMANTIC_NAVIGATION_HIGHLIGHT_MS);
        finish(true);
        return true;
      };
      controller.signal.addEventListener("abort", () => finish(false), {
        once: true,
      });
      if (focusTarget()) return;
      observer = new MutationObserver(() => {
        focusTarget();
      });
      observer.observe(root, {
        attributes: true,
        attributeFilter: ["aria-busy"],
        childList: true,
        subtree: true,
      });
      deadline = window.setTimeout(
        () => finish(false),
        SEMANTIC_NAVIGATION_DEADLINE_MS,
      );
    });
  }

  function clearSemanticNavigationTarget(): void {
    semanticNavigationSequence += 1;
    semanticNavigationController?.abort();
    semanticNavigationController = undefined;
    semanticNavigationViewId = undefined;
    semanticNavigationHighlight?.classList.remove(
      "agentic-session-message--semantic-target",
    );
    semanticNavigationHighlight = undefined;
    if (semanticNavigationHighlightTimeout !== undefined) {
      window.clearTimeout(semanticNavigationHighlightTimeout);
      semanticNavigationHighlightTimeout = undefined;
    }
  }

  function activateAndFocus(viewId: string, updateUrl = true): void {
    if (updateUrl) clearSemanticNavigationTarget();
    options.onActivate?.();
    setActivePluginViewId(undefined);
    options.views.activateView(viewId);
    const sessionId = sessionIdForView(options.viewSnapshots().get(viewId));
    if (updateUrl && sessionId !== undefined) setSelectedSessionUrl(sessionId);
    revealTab(viewId, true);
  }

  function activateWorkspaceView(viewId: string, focus: boolean): void {
    const pluginInstance = options.pluginInstances().get(viewId);
    if (pluginInstance === undefined) {
      activateAndFocus(viewId);
      return;
    }
    clearSemanticNavigationTarget();
    options.onActivate?.();
    setActivePluginViewId(viewId);
    setSelectedSessionUrl(undefined);
    revealTab(viewId, focus);
  }

  function revealTab(viewId: string, focus: boolean): void {
    const tab = tabElements.get(viewId);
    if (tab === undefined) return;
    if (focus) tab.focus({ preventScroll: true });
    const list = tabList;
    if (list !== undefined) {
      const listBounds = list.getBoundingClientRect();
      const tabBounds = tab.getBoundingClientRect();
      const left =
        tabBounds.left < listBounds.left
          ? tabBounds.left - listBounds.left
          : tabBounds.right > listBounds.right
            ? tabBounds.right - listBounds.right
            : 0;
      if (left !== 0) {
        if (typeof list.scrollBy === "function") {
          list.scrollBy({
            left,
            behavior: prefersReducedMotion() ? "auto" : "smooth",
          });
        } else {
          list.scrollLeft += left;
        }
      }
    }
    scheduleTabScrollStateUpdate();
  }

  function handleTabKey(event: KeyboardEvent, viewId: string): void {
    const ordered = options.viewIds();
    const index = ordered.indexOf(viewId);
    if (index < 0 || ordered.length === 0) {
      return;
    }
    let target: string | undefined;
    if (event.key === "ArrowRight") {
      target = ordered[(index + 1) % ordered.length];
    } else if (event.key === "ArrowLeft") {
      target = ordered[(index - 1 + ordered.length) % ordered.length];
    } else if (event.key === "Home") {
      target = ordered[0];
    } else if (event.key === "End") {
      target = ordered.at(-1);
    }
    if (target !== undefined) {
      event.preventDefault();
      activateWorkspaceView(target, true);
    }
  }

  function registerTabList(element: HTMLDivElement): void {
    tabListResizeObserver?.disconnect();
    tabList = element;
    if (typeof ResizeObserver !== "undefined") {
      tabListResizeObserver = new ResizeObserver(scheduleTabScrollStateUpdate);
      tabListResizeObserver.observe(element);
    }
    scheduleTabScrollStateUpdate();
  }

  function scheduleTabScrollStateUpdate(): void {
    if (destroyed) return;
    if (typeof window.requestAnimationFrame !== "function") {
      updateTabScrollState();
      return;
    }
    if (tabScrollAnimationFrame !== undefined) {
      window.cancelAnimationFrame(tabScrollAnimationFrame);
    }
    tabScrollAnimationFrame = window.requestAnimationFrame(() => {
      tabScrollAnimationFrame = undefined;
      updateTabScrollState();
    });
  }

  function updateTabScrollState(): void {
    const list = tabList;
    if (list === undefined) return;
    const maximumScroll = Math.max(0, list.scrollWidth - list.clientWidth);
    const threshold = 1;
    const next: WorkspaceTabScrollState = {
      overflowing: maximumScroll > threshold,
      canScrollBackward: list.scrollLeft > threshold,
      canScrollForward: list.scrollLeft < maximumScroll - threshold,
    };
    setTabScrollState((current) =>
      current.overflowing === next.overflowing &&
        current.canScrollBackward === next.canScrollBackward &&
        current.canScrollForward === next.canScrollForward
        ? current
        : next,
    );
  }

  function scrollTabs(direction: -1 | 1): void {
    const list = tabList;
    if (list === undefined) return;
    const distance = Math.max(160, Math.round(list.clientWidth * 0.72));
    const left = direction * distance;
    if (typeof list.scrollBy === "function") {
      list.scrollBy({
        left,
        behavior: prefersReducedMotion() ? "auto" : "smooth",
      });
    } else {
      list.scrollLeft += left;
    }
    scheduleTabScrollStateUpdate();
  }

  function observeComputerOperationApprovalAttention(
    viewId: string,
    pending: boolean,
  ): void {
    if (destroyed) return;
    let changed = false;
    setComputerOperationApprovalAttention((current) => {
      if (current.has(viewId) === pending) return current;
      changed = true;
      const next = new Set(current);
      if (pending) next.add(viewId);
      else next.delete(viewId);
      return next;
    });
    if (changed && pending) {
      queueMicrotask(() => {
        if (computerOperationApprovalAttention().has(viewId)) {
          revealTab(viewId, false);
        }
      });
    }
  }

  return {
    activePluginViewId,
    setActivePluginViewId,
    computerOperationApprovalAttention,
    tabScrollState,
    activateAndFocus,
    activateWorkspaceView,
    revealTab,
    handleTabKey,
    registerTabList,
    scheduleTabScrollStateUpdate,
    updateTabScrollState,
    scrollTabs,
    navigateToAgenticSemanticTarget,
    clearSemanticNavigationTarget,
    observeComputerOperationApprovalAttention,
    setRoot(element: HTMLElement): void {
      workspaceRoot = element;
    },
    registerTab(viewId: string, element: HTMLButtonElement): void {
      tabElements.set(viewId, element);
    },
    removeTab(viewId: string): void {
      tabElements.delete(viewId);
    },
    viewClosed(viewId: string): void {
      if (semanticNavigationViewId === viewId) clearSemanticNavigationTarget();
    },
    mount(): void {
      window.addEventListener("resize", scheduleTabScrollStateUpdate);
      window.addEventListener("popstate", navigateToRequestedBrowserLocation);
    },
    dispose(): void {
      destroyed = true;
      clearSemanticNavigationTarget();
      window.removeEventListener("resize", scheduleTabScrollStateUpdate);
      window.removeEventListener("popstate", navigateToRequestedBrowserLocation);
      tabListResizeObserver?.disconnect();
      tabListResizeObserver = undefined;
      tabList = undefined;
      if (tabScrollAnimationFrame !== undefined) {
        window.cancelAnimationFrame(tabScrollAnimationFrame);
      }
      tabScrollAnimationFrame = undefined;
      tabElements.clear();
    },
  };
}

function prefersReducedMotion(): boolean {
  return window.matchMedia?.("(prefers-reduced-motion: reduce)").matches === true;
}
