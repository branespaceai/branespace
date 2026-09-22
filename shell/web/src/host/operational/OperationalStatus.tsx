import { Button } from "@brane-uikit";
import { For, Show, createEffect, createMemo, createSignal, onCleanup, onMount, type JSX } from "solid-js";
import { Portal } from "solid-js/web";
import type { OperationalAction, OperationalFailure, OperationalFailureOperations, OperationalStatusSnapshot } from "../../bridge/operational/types";
import { SystemAgendaDialog } from "../ui/SystemAgendaDialog";
import { FailureRow } from "./FailureRow";
import { formatObservationTime } from "./FailureHistory";
import "./operational.css";

export interface OperationalStatusControl {
  readonly label: string;
  readonly issueCount: number;
  readonly unavailable: boolean;
  open(): void;
}

export function OperationalStatus(props: {
  operations: OperationalFailureOperations | undefined;
  onOpenPlugin(pluginId: string, target: "plugin" | "settings"): void;
  children(status: OperationalStatusControl): JSX.Element;
}) {
  const [snapshot, setSnapshot] = createSignal<OperationalStatusSnapshot>();
  const [open, setOpen] = createSignal(false);
  const [loading, setLoading] = createSignal(false);
  const [unavailable, setUnavailable] = createSignal(true);
  const [cursor, setCursor] = createSignal<string>();
  const [busy, setBusy] = createSignal<ReadonlyMap<string, { revision: number; inFlight: boolean }>>(new Map());
  const [messages, setMessages] = createSignal<ReadonlyMap<string, string>>(new Map());
  const [toast, setToast] = createSignal<string>();
  const [dialogToastMount, setDialogToastMount] = createSignal<HTMLElement>();
  let toastMount: HTMLDivElement | undefined;
  const announced = new Set<string>();
  let sequence = 0;
  let authorityRevision = 0;
  let controller: AbortController | undefined;
  let disposed = false;
  const label = createMemo(() => {
    if (loading() && snapshot() === undefined) return "Checking status";
    if (unavailable()) return "Status unavailable";
    const current = snapshot();
    return current?.mode === "normal" ? "Normal" : `Alternate · ${current?.unresolvedCount ?? 0}`;
  });

  async function refresh(after?: string): Promise<void> {
    const operations = props.operations;
    const current = ++sequence;
    controller?.abort();
    controller = new AbortController();
    if (operations === undefined) { setUnavailable(true); setLoading(false); return; }
    setLoading(true);
    try {
      const result = await operations.readOperationalStatus(after, controller.signal);
      if (disposed || current !== sequence || operations !== props.operations) return;
      // Keep unchanged rows mounted, so a projection refresh cannot close history.
      const previous = new Map(snapshot()?.failures.map((failure) => [failure.id, failure]));
      setSnapshot({ ...result, failures: result.failures.map((failure) => {
        const old = previous.get(failure.id);
        return old !== undefined && JSON.stringify(old) === JSON.stringify(failure) ? old : failure;
      }) });
      setCursor(after);
      setUnavailable(false);
      setBusy((pending) => new Map([...pending].filter(([id, request]) => {
        const failure = result.failures.find((item) => item.id === id);
        // A lost command response stays fenced until Core provides a newer fact.
        return request.inFlight || failure === undefined || failure.revision <= request.revision || failure.status === "recovering";
      })));
    } catch {
      if (!disposed && current === sequence) setUnavailable(true);
    } finally {
      if (!disposed && current === sequence) setLoading(false);
    }
  }

  async function recover(failure: OperationalFailure, action: OperationalAction): Promise<void> {
    const operations = props.operations;
    if (operations === undefined || unavailable() || !action.available) return;
    if (action.kind !== "command") {
      setOpen(false);
      queueMicrotask(() => props.onOpenPlugin(failure.pluginId, action.kind as "plugin" | "settings"));
      return;
    }
    if (busy().has(failure.id) || failure.status === "recovering") return;
    await submitRecovery(failure, {
      actionId: action.id, expectedRevision: failure.revision, requestId: crypto.randomUUID(),
    });
  }

  async function checkRecovery(failure: OperationalFailure): Promise<void> {
    const pending = failure.pendingRecovery;
    if (pending === null || busy().get(failure.id)?.inFlight) return;
    // Reuse the durable request. Core inspects its outcome without dispatching it again.
    await submitRecovery(failure, pending);
  }

  async function submitRecovery(failure: OperationalFailure, request: {
    actionId: string; expectedRevision: number; requestId: string;
  }): Promise<void> {
    const operations = props.operations;
    if (operations === undefined || unavailable()) return;
    const generation = authorityRevision;
    setBusy((current) => new Map(current).set(failure.id, { revision: failure.revision, inFlight: true }));
    setMessages((current) => { const next = new Map(current); next.delete(failure.id); return next; });
    try {
      const result = await operations.requestOperationalRecovery({ failureId: failure.id, ...request });
      if (disposed || generation !== authorityRevision) return;
      setBusy((current) => { const next = new Map(current); next.delete(failure.id); return next; });
      if (result.resolved && result.resolutionEventId !== null) {
        if (!announced.has(result.resolutionEventId)) {
          announced.add(result.resolutionEventId);
          setToast(result.detail);
        }
      } else {
        setMessages((current) => new Map(current).set(failure.id, result.detail));
      }
      await refresh(cursor());
    } catch {
      if (disposed || generation !== authorityRevision) return;
      setMessages((current) => new Map(current).set(failure.id,
        "The recovery outcome could not be confirmed. It will not be repeated. Refresh status to inspect it."));
      await refresh(cursor());
    } finally {
      if (!disposed && generation === authorityRevision) {
        setBusy((current) => {
          const retained = current.get(failure.id);
          return retained === undefined ? current : new Map(current).set(failure.id, { ...retained, inFlight: false });
        });
      }
    }
  }

  createEffect(() => {
    const operations = props.operations;
    authorityRevision += 1;
    setUnavailable(true);
    void operations; // This effect follows command-authority availability only.
    void refresh(undefined);
  });

  onMount(() => {
    const readVisible = () => {
      if (!document.hidden && !loading()) void refresh(cursor());
    };
    window.addEventListener("focus", readVisible);
    document.addEventListener("visibilitychange", readVisible);
    const timer = window.setInterval(readVisible, 15_000);
    onCleanup(() => {
      window.removeEventListener("focus", readVisible);
      document.removeEventListener("visibilitychange", readVisible);
      window.clearInterval(timer);
    });
  });
  onCleanup(() => { disposed = true; sequence += 1; controller?.abort(); });

  return (
    <>
      {props.children({
        get label() { return label(); },
        get issueCount() { return snapshot()?.mode === "alternate" ? snapshot()!.unresolvedCount : 0; },
        get unavailable() { return unavailable(); },
        open() { setOpen(true); void refresh(undefined); },
      })}
      <Show when={open()}>
        <SystemAgendaDialog
          title="Operational status"
          titleInfo="Inspired by Airbus fly-by-wire control laws, this panel shows observed failures and recovery options. Normal means no unresolved observed failures; Alternate means some operations need attention while unaffected features remain available. Local installation checks are shown separately in Settings → Health."
          description={unavailable() ? "Current status could not be confirmed." :
            snapshot()?.mode === "normal" ? "No unresolved observed failures." :
              "Some operations need attention. Unaffected features remain available."}
          closeLabel="Close operational status"
          onClose={() => setOpen(false)}
        >
          <div class="operational-status-panel" aria-busy={loading()}>
            <div class="operational-toast-mount" ref={setDialogToastMount} />
            <Show when={unavailable()}>
              <p role="alert">Status unavailable. Continue using unaffected features.</p>
              <Show when={snapshot()}>{(last) => <p>Last known status · {formatObservationTime(last().observedAt)} · stale</p>}</Show>
            </Show>
            <For each={snapshot()?.failures}>{(failure) => (
              <FailureRow failure={failure} operations={props.operations} unavailable={unavailable()}
                busy={busy().has(failure.id)} message={messages().get(failure.id)}
                requesting={busy().get(failure.id)?.inFlight ?? false}
                onAction={(action) => void recover(failure, action)}
                onCheckRecovery={() => void checkRecovery(failure)} />
            )}</For>
            <div class="operational-actions">
              <Show when={cursor() !== undefined}>
                <Button variant="secondary" type="button" class="system-action" disabled={loading()} onClick={() => void refresh(undefined)}>First page</Button>
              </Show>
              <Show when={snapshot()?.nextCursor}>{(next) => (
                <Button variant="secondary" type="button" class="system-action" disabled={loading() || unavailable()} onClick={() => void refresh(next())}>More failures</Button>
              )}</Show>
              <Button variant="secondary" type="button" class="system-action" disabled={loading()} onClick={() => void refresh(cursor())}>Refresh status</Button>
              <Button variant="secondary" type="button" class="system-action" onClick={() => setOpen(false)}>Continue</Button>
            </div>
          </div>
        </SystemAgendaDialog>
      </Show>
      <div class="operational-toast-mount" ref={(element) => { toastMount = element; }} />
      <Show when={toast()}>{(message) => (
        <Portal mount={open() ? dialogToastMount() : toastMount}>
        <div class="br-notice workspace-toast operational-toast" data-tone="info" role="status" aria-live="polite">
          <span class="workspace-toast__message">{message()}</span>
          <Button variant="quiet" class="workspace-toast__close" type="button" aria-label="Dismiss recovery notification" onClick={() => setToast(undefined)}>×</Button>
        </div>
        </Portal>
      )}</Show>
    </>
  );
}
