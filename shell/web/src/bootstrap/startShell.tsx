import { applyShellAppearance, savedShellAppearance } from "../host/appearance/appearance";
import { createSignal } from "solid-js";
import { render } from "solid-js/web";

import type { CapturedLaunchFragment } from "./launchFragment";
import { bootstrapShellSession } from "./trustedShellBootstrap";
import { App } from "../host/app/App";
import { UiLoadingIndicator } from "../host/ui/UiPrimitives";
import { DatabasePreparation } from "../host/system/plugins/manager/DatabasePreparation";
import "../styles/foundation/tokens.css";
import "../styles/chrome/layout.css";
import "../styles/setup/registry.css";

const RECONNECT_DELAY_MS = 5_000;
const RECONNECT_MESSAGE = "Waiting for Branespace… Reconnecting automatically.";

export async function startShell(launch: CapturedLaunchFragment): Promise<void> {
  applyShellAppearance(savedShellAppearance());
  const root = document.getElementById("root");

  if (!(root instanceof HTMLElement)) {
    throw new Error("branespace shell root element was not found.");
  }

  const [loadingLabel, setLoadingLabel] = createSignal("Opening your local Branespace…");
  const existingLoading = root.querySelector<HTMLElement>(
    "[data-shell-bootstrap-loading]",
  );
  const renderLoading = () => render(
    () => <div class="shell-root shell-root--product">
      <main class="shell-main">
        <section class="workspace-empty" aria-busy="true">
          <UiLoadingIndicator class="workspace-empty__loading" label={loadingLabel()} variant="linear" />
        </section>
      </main>
    </div>,
    root,
  );
  let disposeLoading = existingLoading === null ? renderLoading() : undefined;
  let bootstrapState: Awaited<ReturnType<typeof bootstrapShellSession>>;
  let preparationView: { holdId: string; dispose: () => void } | undefined;
  try {
    bootstrapState = await bootstrapShellSession(launch);
    while (bootstrapState.state === "temporarily_unavailable") {
      if (bootstrapState.preparation && preparationView?.holdId !== bootstrapState.preparation.holdId) {
        preparationView?.dispose();
        disposeLoading?.();
        disposeLoading = undefined;
        root.replaceChildren();
        const preparation = bootstrapState.preparation;
        preparationView = { holdId: preparation.holdId, dispose: render(() =>
          <main class="shell-main"><section class="workspace-empty"><DatabasePreparation monitor={preparation.monitor} /></section></main>, root) };
      } else if (!bootstrapState.preparation) {
        if (preparationView) {
          preparationView.dispose();
          preparationView = undefined;
          root.replaceChildren();
          disposeLoading = renderLoading();
        }
        setLoadingLabel(RECONNECT_MESSAGE);
      }
      if (!preparationView && existingLoading?.isConnected) {
        const label = existingLoading.querySelector(".ui-loading-indicator__label") ?? existingLoading;
        label.textContent = RECONNECT_MESSAGE;
      }
      await new Promise<void>((resolve) => window.setTimeout(resolve, RECONNECT_DELAY_MS));
      // A launch handoff or registration is never replayed. Only stored-binding
      // renewal can enter this loop; all other bootstrap outcomes stop it.
      bootstrapState = await bootstrapShellSession({ state: "absent" });
    }
  } finally {
    preparationView?.dispose();
    disposeLoading?.();
    root.replaceChildren();
  }
  try {
    render(() => <App bootstrap={bootstrapState} />, root);
  } catch (error) {
    if (bootstrapState.state === "redeemed") {
      bootstrapState.session.invalidate();
    }
    throw error;
  }
}
