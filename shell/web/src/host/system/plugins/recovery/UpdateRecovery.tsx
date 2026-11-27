import { BraneMark } from "@brane-uikit";
import { Show, createSignal, onCleanup } from "solid-js";
import { render } from "solid-js/web";
import type { CapturedNativeHandoff } from "../../../../bootstrap/launchFragment";
import { claimPreparationRecovery, type PreparationRecoverySession } from "../../../../bridge/governance/preparation/recordPreparationMonitor";
import { applyShellAppearance, savedShellAppearance } from "../../../appearance/appearance";
import { UiLoadingIndicator } from "../../../ui/UiPrimitives";
import { DatabasePreparation } from "../manager/DatabasePreparation";
import "../../../../styles/foundation/tokens.css";
import "./update-recovery.css";

export function startUpdateRecovery(launch: CapturedNativeHandoff): () => void {
  const root = document.getElementById("root");
  if (!(root instanceof HTMLElement)) throw new Error("Branespace recovery root was not found.");
  document.title = "Plugin update · Branespace";
  applyShellAppearance(savedShellAppearance());
  root.replaceChildren();
  const claim = launch.state === "captured" ? launch.consume() : undefined;
  const [session, setSession] = createSignal<PreparationRecoverySession>();
  const [loading, setLoading] = createSignal(!!claim);
  const abort = new AbortController();
  const retire = () => { abort.abort(); setSession(undefined); setLoading(false); };
  window.addEventListener("pagehide", retire);
  if (claim) {
    void claimPreparationRecovery(claim, abort.signal).then(result => {
      if (!abort.signal.aborted) setSession(result);
    }).catch(() => {}).finally(() => { if (!abort.signal.aborted) setLoading(false); });
  }
  return render(() => {
    onCleanup(() => { window.removeEventListener("pagehide", retire); retire(); });
    return <main class="plugin-update-recovery">
      <BraneMark class="plugin-update-recovery__mark" />
      <h1>Plugin update</h1>
      <Show when={session()} keyed fallback={
        <Show when={loading()} fallback={<p role="status">Open Branespace from the desktop app to get a new recovery link for this update.</p>}>
          <UiLoadingIndicator label="Opening the saved update…" />
        </Show>
      }>{active => <>
        <p>{active.pluginId} · Version {active.version}</p>
        <DatabasePreparation monitor={active.monitor} />
      </>}</Show>
      <a href="/">Return to Branespace</a>
    </main>;
  }, root);
}
