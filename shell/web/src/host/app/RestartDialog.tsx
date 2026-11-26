import { Button, DialogWindow } from "@brane-uikit";
import { Show, createSignal, onCleanup } from "solid-js";
import { UiAlert, UiLoadingIndicator } from "../ui/UiPrimitives";
import "../../styles/chrome/restart-dialog.css";

export function RestartDialog(props: {
  restart?: (signal?: AbortSignal) => Promise<void>;
  onClose(): void;
}) {
  const [busy, setBusy] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const [attempted, setAttempted] = createSignal(false);
  const controller = new AbortController();
  let cancelButton: HTMLButtonElement | undefined;
  onCleanup(() => controller.abort());

  async function confirm() {
    if (busy() || attempted() || !props.restart) return;
    setAttempted(true);
    setBusy(true);
    try {
      await props.restart(controller.signal);
    } catch (caught) {
      if (!controller.signal.aborted) setError(caught instanceof Error ? caught.message : "Restart could not be verified.");
    } finally { setBusy(false); }
  }

  return <DialogWindow title="Restart Branespace?" role="alertdialog" size="small"
    description="Active work will be interrupted and queued prompts will pause. Saved conversations and settings are kept."
    closeLabel="Close restart dialog" closeDisabled={busy()} dismissOnOutside={false}
    initialFocus={() => cancelButton} onClose={props.onClose}
    footer={<div class="restart-dialog__actions">
      <Button ref={cancelButton} variant="secondary" disabled={busy()} onClick={props.onClose}>
        {attempted() ? "Close" : "Cancel"}
      </Button>
      <Button variant="primary" disabled={busy() || attempted() || !props.restart} onClick={() => void confirm()}>
        Restart
      </Button>
    </div>}>
    <p>Copy any unsent text before restarting. This page will reconnect automatically.</p>
    <Show when={!props.restart}>
      <UiAlert severity="warning">Restart is unavailable. Start Branespace from its launcher.</UiAlert>
    </Show>
    <Show when={busy()}><UiLoadingIndicator label="Restarting Branespace…" /></Show>
    <Show when={error()}>{message => <UiAlert severity="warning" role="alert">{message()}</UiAlert>}</Show>
  </DialogWindow>;
}
