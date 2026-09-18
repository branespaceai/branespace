import { For, Show, type Accessor, type Component } from "solid-js";
import type { FrontendViewSnapshot } from "../../../composition/contracts";
import type { AgentSessionSummary } from "../../../contracts/agents/agentic";
import {
  PluginViewInfo,
  type PluginWorkspaceViewInstance,
} from "../../pluginViews/PluginWorkspaceView";
import { UiPopoverMenu } from "../../ui/UiPrimitives";
import type { WorkspaceTabScrollState } from "../navigation/workspaceNavigation";
import {
  sessionIdForView,
  sessionSummaryForView,
} from "../sessions/sessionViewIdentity";

interface WorkspaceTabsOptions {
  readonly tabScrollState: Accessor<WorkspaceTabScrollState>;
  readonly scrollTabs: (direction: -1 | 1) => void;
  readonly registerTabList: (element: HTMLDivElement) => void;
  readonly updateTabScrollState: () => void;
  readonly workspaceViewIds: Accessor<readonly string[]>;
  readonly viewSnapshots: Accessor<ReadonlyMap<string, FrontendViewSnapshot>>;
  readonly pluginViewInstances: Accessor<ReadonlyMap<string, PluginWorkspaceViewInstance>>;
  readonly activePluginViewId: Accessor<string | undefined>;
  readonly computerOperationApprovalAttention: Accessor<ReadonlySet<string>>;
  readonly sessionSummaries: Accessor<ReadonlyMap<string, AgentSessionSummary>>;
  readonly sessionChanging: Accessor<boolean>;
  readonly closeSessionView: (id: string) => Promise<void>;
  readonly renameSessionView: (id: string) => Promise<void>;
  readonly archiveSessionView: (id: string) => Promise<void>;
  readonly closePluginView: (id: string) => void;
  readonly registerTab: (id: string, element: HTMLButtonElement) => void;
  readonly activateWorkspaceView: (id: string, focus: boolean) => void;
  readonly handleTabKey: (event: KeyboardEvent, id: string) => void;
  readonly externalTabMount: Accessor<boolean>;
  readonly ViewMenu: Component<{ toolbar?: boolean }>;
}

const COMPUTER_OPERATION_ATTENTION_LABEL = "Approval";

/** Tab presentation consumes explicit view projections and navigation actions. */
export function createWorkspaceTabs(options: WorkspaceTabsOptions) {
  function WorkspaceTabs() {
    return (
      <div class="workspace-tabs">
        <Show when={options.tabScrollState().overflowing}>
          <button
            class="workspace-tab-scroll workspace-tab-scroll--backward"
            type="button"
            aria-label="Scroll workspace tabs left"
            disabled={!options.tabScrollState().canScrollBackward}
            onClick={() => options.scrollTabs(-1)}
          >
            <svg viewBox="0 0 20 20" aria-hidden="true">
              <path d="m12.5 4.5-5 5.5 5 5.5" />
            </svg>
          </button>
        </Show>
        <div
          class="workspace-tab-list"
          role="tablist"
          aria-label="Open workspaces"
          aria-orientation="horizontal"
          ref={options.registerTabList}
          onScroll={options.updateTabScrollState}
        >
          <For each={options.workspaceViewIds()}>
            {(viewId) => {
              const snapshot = () => options.viewSnapshots().get(viewId);
              const pluginInstance = () => options.pluginViewInstances().get(viewId);
              const title = () =>
                pluginInstance()?.view.title ??
                snapshot()?.instance.title ??
                "Workspace";
              const active = () =>
                pluginInstance() === undefined
                  ? options.activePluginViewId() === undefined &&
                  snapshot()?.active === true
                  : options.activePluginViewId() === viewId;
              const approvalPending = () =>
                pluginInstance() === undefined &&
                options.computerOperationApprovalAttention().has(viewId);
              const agenticActivityLabel = () =>
                pluginInstance() === undefined
                  ? activeSessionStateLabel(
                    sessionSummaryForView(snapshot(), options.sessionSummaries()),
                  )
                  : undefined;
              const pluginStateLabel = () => {
                const state = pluginInstance()?.state;
                if (state === "consent") return "Authorize";
                if (state === "loading") return "Opening";
                if (state === "failed") return "Closed";
                return undefined;
              };
              const tabId = `workspace-tab-${viewId}`;
              const panelId = `workspace-panel-${viewId}`;
              return (
                <div class="workspace-tab-wrap" role="presentation">
                  <UiPopoverMenu
                    class="workspace-tab-menu"
                    panelClass="workspace-tab-menu__items"
                    label={`${pluginInstance() === undefined ? "Session" : "View"} options for ${title()}`}
                    tooltip={
                      pluginInstance() === undefined
                        ? "Session options"
                        : "Installed view options"
                    }
                  >
                    {() => (
                      <Show
                        when={pluginInstance()}
                        fallback={
                          <>
                            <button
                              type="button"
                              role="menuitem"
                              aria-label={`Close ${title()} view without archiving`}
                              disabled={options.sessionChanging()}
                              onClick={() => void options.closeSessionView(viewId)}
                            >
                              Close
                            </button>
                            <button
                              type="button"
                              role="menuitem"
                              disabled={options.sessionChanging()}
                              onClick={() => void options.renameSessionView(viewId)}
                            >
                              Rename
                            </button>
                            <button
                              type="button"
                              role="menuitem"
                              aria-label={`Archive ${title()} and preserve its history`}
                              disabled={options.sessionChanging()}
                              onClick={() => void options.archiveSessionView(viewId)}
                            >
                              Archive
                            </button>
                            <details class="workspace-tab-info">
                              <summary role="menuitem">Info</summary>
                              <SessionInfo snapshot={snapshot()} />
                            </details>
                          </>
                        }
                      >
                        {(instance) => (
                          <>
                            <button
                              type="button"
                              role="menuitem"
                              onClick={() => options.closePluginView(viewId)}
                            >
                              Close view
                            </button>
                            <details class="workspace-tab-info">
                              <summary role="menuitem">Exact release info</summary>
                              <PluginViewInfo view={instance().view} />
                            </details>
                          </>
                        )}
                      </Show>
                    )}
                  </UiPopoverMenu>
                  <button
                    ref={(element) => options.registerTab(viewId, element)}
                    id={tabId}
                    class="workspace-tab"
                    classList={{
                      "workspace-tab--active": active(),
                      "workspace-tab--attention": approvalPending(),
                    }}
                    type="button"
                    role="tab"
                    aria-selected={active()}
                    aria-controls={panelId}
                    aria-label={`${title()}${agenticActivityLabel() === undefined
                        ? ""
                        : `, ${agenticActivityLabel()}`
                      }${approvalPending()
                        ? `, ${COMPUTER_OPERATION_ATTENTION_LABEL.toLowerCase()} needed`
                        : ""
                      }${pluginStateLabel() === undefined ? "" : `, ${pluginStateLabel()}`}`}
                    tabIndex={active() ? 0 : -1}
                    onClick={() => options.activateWorkspaceView(viewId, true)}
                    onKeyDown={(event) => options.handleTabKey(event, viewId)}
                  >
                    <Show when={agenticActivityLabel() !== undefined}>
                      <span
                        class="ui-loading-indicator ui-loading-indicator--circular workspace-tab__activity"
                        aria-hidden="true"
                      >
                        <span class="ui-loading-indicator__graphic">
                          <span class="ui-loading-indicator__bar" />
                        </span>
                      </span>
                    </Show>
                    <span class="workspace-tab__label">
                      {title()}
                    </span>
                    <Show when={approvalPending()}>
                      <span class="workspace-tab__attention" aria-hidden="true">
                        {COMPUTER_OPERATION_ATTENTION_LABEL}
                      </span>
                    </Show>
                    <Show when={pluginStateLabel()}>
                      {(label) => (
                        <span class="workspace-tab__state" aria-hidden="true">
                          {label()}
                        </span>
                      )}
                    </Show>
                  </button>
                </div>
              );
            }}
          </For>
        </div>
        <Show when={options.tabScrollState().overflowing}>
          <button
            class="workspace-tab-scroll workspace-tab-scroll--forward"
            type="button"
            aria-label="Scroll workspace tabs right"
            disabled={!options.tabScrollState().canScrollForward}
            onClick={() => options.scrollTabs(1)}
          >
            <svg viewBox="0 0 20 20" aria-hidden="true">
              <path d="m7.5 4.5 5 5.5-5 5.5" />
            </svg>
          </button>
        </Show>
        <Show when={options.externalTabMount()}>
          <options.ViewMenu toolbar />
        </Show>
      </div>
    );
  }

  function SessionInfo(props: { snapshot: FrontendViewSnapshot | undefined }) {
    const summary = () => sessionSummaryForView(props.snapshot, options.sessionSummaries());
    return (
      <dl>
        <dt>Core session</dt>
        <dd>{sessionIdForView(props.snapshot) ?? "Unavailable"}</dd>
        <dt>Status</dt>
        <dd>{humanSessionState(summary())}</dd>
        <dt>Updated</dt>
        <dd>{summary()?.updatedAt ?? "Restoring from Core…"}</dd>
      </dl>
    );
  }


  return WorkspaceTabs;
}

function humanSessionState(summary: AgentSessionSummary | undefined): string {
  if (summary === undefined) return "Restoring";
  if (summary.activeTurnState === "queued") return "Queued in Core";
  if (summary.activeTurnState === "running") return "Working in Core";
  if (summary.activeTurnState === "cancellation_requested") {
    return "Stopping when safe";
  }
  return `${summary.turnCount} durable ${summary.turnCount === 1 ? "turn" : "turns"}`;
}

function activeSessionStateLabel(
  summary: AgentSessionSummary | undefined,
): string | undefined {
  return summary?.activeTurnState === null ||
    summary?.activeTurnState === undefined
    ? undefined
    : humanSessionState(summary);
}
