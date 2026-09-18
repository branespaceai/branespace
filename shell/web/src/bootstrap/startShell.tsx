import { render } from "solid-js/web";

import type { CapturedLaunchFragment } from "./launchFragment";
import { bootstrapShellSession } from "./trustedShellBootstrap";
import { App } from "../host/app/App";
import { UiLoadingIndicator } from "../host/ui/UiPrimitives";
import "../styles/foundation/tokens.css";
import "../styles/chrome/layout.css";
import "../styles/setup/registry.css";

export async function startShell(launch: CapturedLaunchFragment): Promise<void> {
  const root = document.getElementById("root");

  if (!(root instanceof HTMLElement)) {
    throw new Error("branespace shell root element was not found.");
  }

  const existingLoading = root.querySelector(
    "[data-shell-bootstrap-loading]",
  );
  const disposeLoading =
    existingLoading === null
      ? render(
          () => (
            <div class="shell-root shell-root--product">
              <main class="shell-main">
                <section class="workspace-empty" aria-busy="true">
                  <UiLoadingIndicator
                    class="workspace-empty__loading"
                    label="Opening your local Branespace…"
                    variant="linear"
                  />
                </section>
              </main>
            </div>
          ),
          root,
        )
      : undefined;
  let bootstrapState: Awaited<ReturnType<typeof bootstrapShellSession>>;
  try {
    bootstrapState = await bootstrapShellSession(launch);
  } finally {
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
