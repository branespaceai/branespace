import { Show, createEffect, onCleanup } from "solid-js";
import type { FrontendViewSnapshot } from "../../../composition/contracts";
import type { FrontendViewManager } from "../../../composition/viewManager";
import { UiLoadingIndicator } from "../../ui/UiPrimitives";

interface WorkspaceViewPaneProps {
  readonly viewId: string;
  readonly snapshot: FrontendViewSnapshot | undefined;
  readonly active?: boolean;
  readonly interactive: boolean;
  readonly views: FrontendViewManager;
}

export function WorkspaceViewPane(props: WorkspaceViewPaneProps) {
  let mountTarget: HTMLDivElement | undefined;
  let attached = false;

  createEffect(() => {
    // Restored tabs need only their summaries until first visited. Keep an
    // attached view alive when hidden so its draft and navigation survive.
    if (!attached && (props.active ?? props.snapshot?.active) === true && mountTarget !== undefined) {
      attached = true;
      props.views.attachView(props.viewId, mountTarget);
    }
  });

  onCleanup(() => {
    if (attached && mountTarget !== undefined) {
      void props.views
        .detachView(props.viewId, mountTarget)
        .catch(() => undefined);
    }
  });

  return (
    <section
      id={`workspace-panel-${props.viewId}`}
      class="workspace-pane"
      role="tabpanel"
      aria-labelledby={`workspace-tab-${props.viewId}`}
      hidden={(props.active ?? props.snapshot?.active) !== true}
      aria-busy={viewStateIsLoading(props.snapshot)}
    >
      <Show when={props.snapshot?.state !== "mounted"}>
        <Show
          when={!viewStateIsLoading(props.snapshot)}
          fallback={
            <UiLoadingIndicator
              class="workspace-pane__status"
              label={viewStateLabel(props.snapshot)}
              variant="linear"
            />
          }
        >
          <div
            class="workspace-pane__status"
            classList={{
              "workspace-pane__status--error": props.snapshot?.state === "failed",
            }}
            role={props.snapshot?.state === "failed" ? "alert" : "status"}
          >
            {viewStateLabel(props.snapshot)}
          </div>
        </Show>
      </Show>
      <div
        class="workspace-pane__mount"
        inert={!props.interactive}
        ref={(element) => {
          mountTarget = element;
        }}
      />
    </section>
  );
}

function viewStateLabel(snapshot: FrontendViewSnapshot | undefined): string {
  if (snapshot === undefined || snapshot.state === "created") {
    return "Preparing workspace…";
  }
  if (snapshot.state === "loading") {
    return "Loading bundled workspace…";
  }
  if (snapshot.state === "failed") {
    return snapshot.error ?? "Bundled workspace unavailable.";
  }
  if (snapshot.state === "closing") {
    return "Closing workspace…";
  }
  return "";
}

function viewStateIsLoading(
  snapshot: FrontendViewSnapshot | undefined,
): boolean {
  return (
    snapshot === undefined ||
    snapshot.state === "created" ||
    snapshot.state === "loading"
  );
}
