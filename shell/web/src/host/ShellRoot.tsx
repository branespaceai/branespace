import { OverlayHost } from "./OverlayHost";
import { SurfaceHost } from "./SurfaceHost";

export function ShellRoot() {
  return (
    <div class="shell-root">
      <header class="shell-header">
        <div class="shell-brand">
          <p class="shell-name">branespace.ai</p>
          <p class="shell-tagline">
            Your personal AI operating space for agentic, multimodal human-machine
            collaboration.
          </p>
        </div>
      </header>
      <main class="shell-main">
        <section class="status-panel" aria-labelledby="status-title">
          <div class="status-panel__header">
            <div>
              <h1 class="status-title" id="status-title">
                Local node
              </h1>
              <div class="status-summary">Status shell initializing</div>
            </div>
          </div>
          <div class="status-message">Checking status</div>
        </section>
        <SurfaceHost />
        <OverlayHost />
      </main>
    </div>
  );
}
