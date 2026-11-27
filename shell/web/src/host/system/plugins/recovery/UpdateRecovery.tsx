import { BraneMark } from "@brane-uikit";
import { Show, createSignal, onCleanup } from "solid-js";
import { render } from "solid-js/web";
import type { CapturedNativeHandoff } from "../../../../bootstrap/launchFragment";
import { createRecordPreparationMonitor } from "../../../../bridge/governance/preparation/recordPreparationMonitor";
import { postJsonWithoutBody } from "../../../../bridge/transport/apiClient";
import { preparationReceipt, type RecordPreparationMonitor } from "../../../../contracts/plugins/recordPreparation";
import { applyShellAppearance, savedShellAppearance } from "../../../appearance/appearance";
import { UiLoadingIndicator } from "../../../ui/UiPrimitives";
import { DatabasePreparation } from "../manager/DatabasePreparation";
import "../../../../styles/foundation/tokens.css";
import "./update-recovery.css";

interface RecoverySession {
  pluginId: string;
  version: string;
  monitor: RecordPreparationMonitor;
}

async function redeem(claim: string, signal: AbortSignal): Promise<RecoverySession> {
  const result = await postJsonWithoutBody<Record<string, unknown>>("/api/v1/plugins/record-preparation/claim", {
    headers: { Authorization: "Bearer " + claim },
    signal: AbortSignal.any([signal, AbortSignal.timeout(8_000)]),
    acceptedStatuses: [200],
    maxResponseBytes: 1_024,
    fetchImpl: async (input, init) => {
      const response = await fetch(input, { ...init, mode: "same-origin", referrerPolicy: "no-referrer", redirect: "error" });
      if (response.redirected || !response.headers.get("Cache-Control")?.toLowerCase().split(",").some(value => value.trim() === "no-store")
        || !/^application\/json(?:\s*;|$)/i.test(response.headers.get("Content-Type") ?? "")) {
        throw new Error("The recovery link could not be verified.");
      }
      return response;
    },
  });
  if (!result || Object.keys(result).length !== 4 || typeof result.plugin_id !== "string"
    || result.plugin_id.length > 128 || !/^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$/.test(result.plugin_id)
    || typeof result.version !== "string" || result.version.length > 128 || !/^\d+\.\d+\.\d+$/.test(result.version)) {
    throw new Error("The plugin update could not be identified.");
  }
  return {
    pluginId: result.plugin_id,
    version: result.version,
    monitor: createRecordPreparationMonitor(preparationReceipt(result.request_id, result.monitor_token)),
  };
}

export function startUpdateRecovery(launch: CapturedNativeHandoff): () => void {
  const root = document.getElementById("root");
  if (!(root instanceof HTMLElement)) throw new Error("Branespace recovery root was not found.");
  document.title = "Plugin update · Branespace";
  applyShellAppearance(savedShellAppearance());
  root.replaceChildren();
  const claim = launch.state === "captured" ? launch.consume() : undefined;
  const [session, setSession] = createSignal<RecoverySession>();
  const [loading, setLoading] = createSignal(!!claim);
  const abort = new AbortController();
  const retire = () => { abort.abort(); setSession(undefined); setLoading(false); };
  window.addEventListener("pagehide", retire);
  if (claim) {
    void redeem(claim, abort.signal).then(result => {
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
