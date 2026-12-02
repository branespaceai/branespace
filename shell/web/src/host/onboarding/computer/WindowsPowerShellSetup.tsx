import { Button } from "@brane-uikit";
import { Show, createEffect, createSignal, onCleanup, untrack } from "solid-js";
import type { WindowsPowerShellOperations, WindowsPowerShellSelection, WindowsShellProfile } from "../../../contracts/onboarding/onboarding";

export function WindowsPowerShellSetup(props: {
  operations: WindowsPowerShellOperations; profile?: WindowsShellProfile; onSaved?: () => void; onSaving?: (saving: boolean) => void;
}) {
  const [view, setView] = createSignal<WindowsPowerShellSelection | null>(null);
  const [useShell, setUseShell] = createSignal(false);
  const [busy, setBusy] = createSignal(false);
  const [notice, setNotice] = createSignal("");
  let current: AbortController | undefined;
  function accept(result: WindowsPowerShellSelection | null) {
    setView(result);
    setUseShell(result?.state === "selected");
  }
  async function inspect() {
    current?.abort();
    const request = current = new AbortController();
    const operations = props.operations, profile = props.profile;
    accept(null); setBusy(true); setNotice("Checking this computer…");
    try {
      const result = profile ? (await operations.reviewProfile(profile, request.signal)).selection : await operations.inspect(request.signal);
      if (!request.signal.aborted) { accept(result); setNotice(result ? "" : "The selected computer is unavailable. Check the Agent in Settings → Profiles. In Settings → Plugins, check for updates to its Computer plugin and activate it if needed. Then refresh the PowerShell choice."); }
    } catch {
      if (!request.signal.aborted) setNotice("The selected computer could not be checked. Check its Computer plugin in System → Settings → Plugins, then refresh.");
    } finally { if (!request.signal.aborted) setBusy(false); }
  }
  createEffect(() => { props.operations; props.profile; untrack(() => void inspect()); });
  onCleanup(() => { current?.abort(); props.onSaving?.(false); });
  async function save() {
    const reviewed = view();
    if (busy() || !reviewed?.reviewToken || (useShell() && !reviewed.executable)) return;
    const request = current = new AbortController();
    const choice = useShell() ? "powershell" : "disabled";
    setBusy(true); setNotice("Saving your choice…"); props.onSaving?.(true);
    try {
      const result = await props.operations.save({ choice, reviewToken: reviewed.reviewToken,
        expectedRevision: reviewed.selectionRevision, profile: props.profile, signal: request.signal });
      if (request.signal.aborted) return;
      if (result.computerSelectionId !== reviewed.computerSelectionId || result.reviewToken !== reviewed.reviewToken ||
          result.state !== (choice === "powershell" ? "selected" : "disabled")) throw new Error();
      accept(result); setNotice(""); props.onSaved?.();
    } catch {
      if (!request.signal.aborted) { accept(null); setNotice("The save could not be confirmed. Refresh the PowerShell choice before deciding again."); }
    } finally { if (!request.signal.aborted) { setBusy(false); props.onSaving?.(false); } }
  }
  return <section class="onboarding__panel" aria-label="Windows PowerShell setup">
    <h3>Windows PowerShell</h3>
    <p>This Agent needs a shell before it can accept messages. Choosing PowerShell lets the Agent propose commands. You review the full command and working directory each time.</p>
    <Show when={view()}>{item => <>
      <p role="status">{{
        not_selected: "No shell selected.", selected: "Windows PowerShell selected. Each command needs your approval.",
        disabled: "PowerShell commands are off.", stale: "PowerShell or this computer has changed. Review the current executable and save your choice again.",
        unavailable: "This computer does not currently advertise Windows PowerShell.",
      }[item().state]}</p>
      <Show when={!item().executable}>
        <p>In System → Settings → Plugins, check for updates to the Windows Computer plugin and activate it if needed. Then refresh the PowerShell choice.</p>
      </Show>
      <Show when={item().executable}>{path => <div>
        <p>Executable <code>{path()}</code></p>
        <details><summary>Executable fingerprint</summary><code>{item().executableRevision}</code></details>
      </div>}</Show>
      <label><input type="checkbox" checked={useShell()} disabled={busy() || !item().executable}
        onChange={event => setUseShell(event.currentTarget.checked)} /> Use Windows PowerShell</label>
      <Button variant="primary" type="button" disabled={busy() || !item().reviewToken ||
        (item().state === "selected" && useShell()) || (item().state === "disabled" && !useShell())}
        onClick={() => void save()}>Save PowerShell choice</Button>
    </>}</Show>
    <Show when={notice()}><p role="status">{notice()}</p></Show>
    <Button variant="quiet" type="button" disabled={busy()} onClick={() => void inspect()}>Refresh PowerShell choice</Button>
  </section>;
}
