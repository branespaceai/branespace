import { Button, Progress } from "@brane-uikit";
import { Show, createEffect, createSignal, onCleanup } from "solid-js";
import type { RecordPreparationFailure, RecordPreparationMonitor, RecordPreparationStatus } from "../../../../contracts/plugins/recordPreparation";
import { UiLoadingIndicator } from "../../../ui/UiPrimitives";

export function preparationFailureMessage(reason?: RecordPreparationFailure, freshReviewAvailable = false): string {
  switch (reason) {
    case "storage_unavailable": return "The database is busy or unavailable. Resume the update once it is available.";
    case "approval_changed": return freshReviewAvailable ? "The selected plugin release or database changed. Review the current plugin in Settings before updating."
      : "The selected plugin release or database changed. Restore the reviewed release and database before resuming.";
    case "schema_unverified": return "Branespace could not verify the database structure for this release. Resume the update to check the completed steps again.";
    default: return "Database preparation needs attention. Branespace will check existing changes before resuming.";
  }
}

export function DatabasePreparation(props: { monitor: RecordPreparationMonitor; onVerify?: () => void }) {
  const [status, setStatus] = createSignal<RecordPreparationStatus>();
  const [unavailable, setUnavailable] = createSignal(false);
  const [busy, setBusy] = createSignal(false);
  const [actionMessage, setActionMessage] = createSignal<string>();
  let check = () => {};
  let act = (_action: "stop" | "resume") => {};
  createEffect(() => {
    const monitor = props.monitor;
    let alive = true;
    let timer: number | undefined;
    let sequence = 0;
    setStatus(undefined);
    setUnavailable(false);
    setBusy(false);
    setActionMessage(undefined);
    function schedule() {
      timer = window.setTimeout(check, 2_000);
    }
    async function read() {
      window.clearTimeout(timer);
      const request = ++sequence;
      try {
        const next = await monitor.read();
        if (alive && request === sequence) { setStatus(next); setUnavailable(false); setActionMessage(undefined); }
      } catch {
        if (alive && request === sequence) setUnavailable(true);
      } finally {
        if (alive && request === sequence && status()?.phase !== "completed") schedule();
      }
    }
    check = () => { if (!busy()) void read(); };
    act = async (action) => {
      const current = status();
      if (busy() || !current) return;
      const key = action === "stop" ? current.attemptId : current.resumeId;
      if (!key || actionMessage()) return;
      window.clearTimeout(timer);
      ++sequence;
      setBusy(true);
      setActionMessage(undefined);
      try {
        const state = await monitor[action](key);
        if (alive) setStatus(state);
      } catch {
        if (alive) {
          setUnavailable(true);
          setActionMessage("Checking whether your request reached Branespace…");
        }
      } finally {
        if (alive) { setBusy(false); void read(); }
      }
    };
    void read();
    onCleanup(() => { alive = false; window.clearTimeout(timer); });
  });
  const label = () => {
    const current = status();
    if (!current) return "Waiting for the database preparation status…";
    if (current.stopRequested && (current.phase === "preparing" || current.phase === "checking")) return "Finishing the current database step before stopping…";
    switch (current.phase) {
      case "checking": return "Checking the selected plugin and database…";
      case "preparing": return "Preparing the plugin’s database schema…";
      case "activating": return "Activating the prepared plugin…";
      case "reconnecting": return "Reconnecting to verify activation…";
      case "completed": return "Database preparation complete.";
      case "stopped": return "Update stopped. Completed database changes are kept.";
      case "failed": return preparationFailureMessage(current.reason);
    }
  };
  return <section class="database-preparation" aria-label="Database preparation">
    <h3>Database preparation</h3>
    <Show when={status()?.phase === "stopped" || status()?.phase === "failed" || status()?.phase === "completed" ||
        (status()?.phase === "preparing" && (status()?.total ?? 0) > 0)}
      fallback={<UiLoadingIndicator label={label()} />}>
      <p role="status">{label()}</p>
    </Show>
    <Show when={status()?.phase === "preparing" && (status()?.total ?? 0) > 0}>
      <Progress class="br-progress" value={status()!.completed!} maxValue={status()!.total!}>
        <Progress.Label>{status()!.completed} of {status()!.total} preparation steps</Progress.Label>
        <Progress.Track class="br-progress__track"><Progress.Fill class="br-progress__fill" /></Progress.Track>
      </Progress>
    </Show>
    <Show when={unavailable()}><p>{actionMessage() ?? "Waiting for an up-to-date status from Branespace…"}</p></Show>
    <Show when={unavailable() || status()?.attemptId || status()?.resumeId || (props.onVerify && status()?.phase === "completed")}>
      <div class="database-preparation__actions">
        <Show when={unavailable()}><Button variant="quiet" onClick={() => check()}>Check status</Button></Show>
        <Show when={status()?.attemptId}>
          <Button variant="secondary" disabled={busy() || !!actionMessage() || status()?.stopRequested} onClick={() => act("stop")}>Stop update</Button>
        </Show>
        <Show when={status()?.resumeId}>
          <Button variant="primary" disabled={busy() || unavailable()} onClick={() => act("resume")}>Resume update</Button>
        </Show>
        <Show when={props.onVerify && status()?.phase === "completed"}>
          <Button variant="secondary" onClick={props.onVerify}>Reload to verify activation</Button>
        </Show>
      </div>
    </Show>
  </section>;
}
