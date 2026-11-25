import { Button, DropdownMenu, Icon, Tabs } from "@brane-uikit";
import { For, Show, createComputed, createMemo, onCleanup, type Accessor, type Component } from "solid-js";
import type { FrontendViewSnapshot } from "../../../composition/contracts";
import type { AgentSessionSummary } from "../../../contracts/agents/agentic";
import {
  PluginViewInfo,
  type PluginWorkspaceViewInstance,
} from "../../pluginViews/PluginWorkspaceView";
import { UiTooltip } from "../../ui/UiPrimitives";
import type { WorkspaceTabScrollState } from "../navigation/workspaceNavigation";
import { archiveShortcutAriaKeys, archiveShortcutLabel } from "../navigation/archiveShortcut";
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
  readonly promptActivityLabel: (viewId: string) => string | undefined;
  readonly sessionSummaries: Accessor<ReadonlyMap<string, AgentSessionSummary>>;
  readonly sessionChanging: Accessor<boolean>;
  readonly closeSessionView: (id: string) => Promise<void>;
  readonly renameSessionView: (id: string) => Promise<void>;
  readonly archiveSessionView: (id: string) => Promise<void>;
  readonly closePluginView: (id: string) => void;
  readonly registerTab: (id: string, element: HTMLButtonElement) => void;
  readonly activateWorkspaceView: (id: string, focus: boolean) => void;
  readonly externalTabMount: Accessor<boolean>;
  readonly ViewMenu: Component<{ toolbar?: boolean }>;
}

const COMPUTER_OPERATION_ATTENTION_LABEL = "Approval";

/** Tab presentation consumes explicit view projections and navigation actions. */
export function createWorkspaceTabs(options: WorkspaceTabsOptions) {
  const selectedViewId = createMemo(() => options.activePluginViewId() ??
    options.workspaceViewIds().find(id => options.viewSnapshots().get(id)?.active));

  function WorkspaceTabs() {
    let collectionSettling = false;
    let disposed = false;
    let selectionRequest = 0;
    onCleanup(() => { disposed = true; });
    let renderedViewIds: readonly string[] = [];
    createComputed(() => {
      const viewIds = options.workspaceViewIds();
      if (viewIds.length === renderedViewIds.length &&
        viewIds.every((id, index) => id === renderedViewIds[index])) return;
      renderedViewIds = viewIds;
      // Kobalte registers new triggers after the controlled value changes.
      // Keep its provisional first-tab fallback from replacing the view owner's
      // selection during that render; user events arrive after this microtask.
      collectionSettling = true;
      queueMicrotask(() => { collectionSettling = false; });
    });
    return (
      <Tabs class="br-tabs workspace-tabs" value={selectedViewId()}
        onChange={(viewId) => {
          if (collectionSettling || disposed) return;
          const request = ++selectionRequest;
          const previousSelection = selectedViewId();
          // Trigger cleanup can emit a fallback before its parent's cleanup.
          // Commit after this render settles, only for the surviving tab owner.
          queueMicrotask(() => {
            if (disposed || request !== selectionRequest || selectedViewId() !== previousSelection) return;
            if (viewId !== selectedViewId() && options.workspaceViewIds().includes(viewId)) {
              options.activateWorkspaceView(viewId, true);
            }
          });
        }}>
        <Show when={options.tabScrollState().overflowing}>
          <Button variant="quiet"
            class="workspace-tab-scroll workspace-tab-scroll--backward"
            type="button"
            aria-label="Scroll workspace tabs left"
            disabled={!options.tabScrollState().canScrollBackward}
            onClick={() => options.scrollTabs(-1)}
          >
            <svg viewBox="0 0 20 20" aria-hidden="true">
              <path d="m12.5 4.5-5 5.5 5 5.5" />
            </svg>
          </Button>
        </Show>
        <Tabs.List
          class="br-tab-list workspace-tab-list"
          aria-label="Open workspaces"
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
                  ) ?? options.promptActivityLabel(viewId)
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
                  <Show when={!options.externalTabMount()}>
                    <TabMenu viewId={viewId} title={title()} snapshot={snapshot()}
                      pluginInstance={pluginInstance()} active={active()} />
                  </Show>
                  <Tabs.Trigger value={viewId}
                    ref={(element) => options.registerTab(viewId, element)}
                    id={tabId}
                    class="br-tab workspace-tab"
                    classList={{
                      "workspace-tab--attention": approvalPending(),
                    }}
                    onKeyDown={(event) => {
                      // Allow native Tab navigation to the trailing session menu.
                      if (options.externalTabMount() && event.key === "Tab") event.stopPropagation();
                    }}
                    aria-controls={panelId}
                    aria-label={`${title()}${agenticActivityLabel() === undefined
                        ? ""
                        : `, ${agenticActivityLabel()}`
                      }${approvalPending()
                        ? `, ${COMPUTER_OPERATION_ATTENTION_LABEL.toLowerCase()} needed`
                        : ""
                      }${pluginStateLabel() === undefined ? "" : `, ${pluginStateLabel()}`}`}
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
                  </Tabs.Trigger>
                  <Show when={options.externalTabMount()}>
                    <TabMenu viewId={viewId} title={title()} snapshot={snapshot()}
                      pluginInstance={pluginInstance()} active={active()} />
                  </Show>
                </div>
              );
            }}
          </For>
          <Tabs.Indicator class="br-tab-indicator" />
        </Tabs.List>
        <Show when={options.tabScrollState().overflowing}>
          <Button variant="quiet"
            class="workspace-tab-scroll workspace-tab-scroll--forward"
            type="button"
            aria-label="Scroll workspace tabs right"
            disabled={!options.tabScrollState().canScrollForward}
            onClick={() => options.scrollTabs(1)}
          >
            <svg viewBox="0 0 20 20" aria-hidden="true">
              <path d="m7.5 4.5 5 5.5-5 5.5" />
            </svg>
          </Button>
        </Show>
        <Show when={options.externalTabMount()}>
          <options.ViewMenu toolbar />
        </Show>
      </Tabs>
    );
  }

  function TabMenu(props: {
    viewId: string;
    title: string;
    active: boolean;
    snapshot: FrontendViewSnapshot | undefined;
    pluginInstance: PluginWorkspaceViewInstance | undefined;
  }) {
    let pendingAction: (() => void) | undefined;
    const label = () => `${props.pluginInstance === undefined ? "Session" : "View"} options for ${props.title}`;
    const Trigger: Component<{ tooltipId?: string }> = (triggerProps) => (
      <DropdownMenu.Trigger as={Button} variant="quiet"
        class="br-icon-button workspace-tab-menu__trigger" aria-label={label()}
        aria-describedby={triggerProps.tooltipId} tabIndex={props.active ? 0 : -1}>
        <Icon name="more" />
      </DropdownMenu.Trigger>
    );
    return (
      <span class="workspace-tab-menu" onFocusIn={event => event.stopPropagation()}
        onKeyDown={event => event.stopPropagation()}>
        <DropdownMenu placement="bottom-start" gutter={6} fitViewport>
          <Show when={options.externalTabMount()} fallback={
            <UiTooltip label={props.pluginInstance === undefined ? "Session options" : "Installed view options"}>
              {(tooltipId) => <Trigger tooltipId={tooltipId} />}
            </UiTooltip>
          }>
            <Trigger />
          </Show>
          <DropdownMenu.Portal>
            <DropdownMenu.Content class="br-popup br-menu workspace-tab-menu__items" aria-label={label()}
              onCloseAutoFocus={() => {
                const action = pendingAction;
                pendingAction = undefined;
                if (action) queueMicrotask(action);
              }}>
              <Show when={props.pluginInstance} fallback={<>
                <DropdownMenu.Item class="br-menu-item"
                  aria-label={`Close ${props.title} view without archiving`} disabled={options.sessionChanging()}
                  onSelect={() => void options.closeSessionView(props.viewId)}>Close</DropdownMenu.Item>
                <DropdownMenu.Item class="br-menu-item" disabled={options.sessionChanging()}
                  onSelect={() => { pendingAction = () => void options.renameSessionView(props.viewId); }}>Rename</DropdownMenu.Item>
                <DropdownMenu.Item class="br-menu-item"
                  aria-label={`Archive ${props.title} and preserve its history`} disabled={options.sessionChanging()}
                  aria-keyshortcuts={props.active ? archiveShortcutAriaKeys() : undefined}
                  onSelect={() => { pendingAction = () => void options.archiveSessionView(props.viewId); }}>
                  <span>Archive</span><Show when={props.active}><kbd aria-hidden="true">{archiveShortcutLabel()}</kbd></Show>
                </DropdownMenu.Item>
              </>}>
                <DropdownMenu.Item class="br-menu-item"
                  onSelect={() => options.closePluginView(props.viewId)}>Close view</DropdownMenu.Item>
              </Show>
              <DropdownMenu.Separator class="br-menu-separator" />
              <DropdownMenu.Sub gutter={6} fitViewport overlap>
                <DropdownMenu.SubTrigger class="br-menu-item">
                  <span>{props.pluginInstance === undefined ? "Info" : "Exact release info"}</span>
                  <Icon name="right" />
                </DropdownMenu.SubTrigger>
                <DropdownMenu.Portal>
                  <DropdownMenu.SubContent class="br-popup br-menu workspace-tab-info">
                    <Show when={props.pluginInstance} fallback={<SessionInfo snapshot={props.snapshot} />}>
                      {(instance) => <PluginViewInfo view={instance().view} />}
                    </Show>
                  </DropdownMenu.SubContent>
                </DropdownMenu.Portal>
              </DropdownMenu.Sub>
            </DropdownMenu.Content>
          </DropdownMenu.Portal>
        </DropdownMenu>
      </span>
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
