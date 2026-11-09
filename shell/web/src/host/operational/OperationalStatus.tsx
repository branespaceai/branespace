import { Button, Icon } from "@brane-uikit";
import { For, Show, createEffect, createMemo, createSignal, onCleanup, onMount, type JSX } from "solid-js";
import { Portal } from "solid-js/web";
import type { OperationalAction, OperationalFailure, OperationalFailureOperations, OperationalStatusSnapshot } from "../../bridge/operational/types";
import { SystemAgendaDialog } from "../ui/SystemAgendaDialog";
import { UiAlert, UiTooltip } from "../ui/UiPrimitives";
import { FailureRow } from "./FailureRow";
import { FailureHistory, formatObservationTime } from "./FailureHistory";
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
  const [dismissed, setDismissed] = createSignal<ReadonlyMap<string, number>>(new Map());
  const [showDismissed, setShowDismissed] = createSignal(false);
  const [dismissReview, setDismissReview] = createSignal<ReadonlyMap<string, number>>();
  const [readingWarnings, setReadingWarnings] = createSignal(false);
  const [dismissError, setDismissError] = createSignal<string>();
  const [historyFailure, setHistoryFailure] = createSignal<OperationalFailure>();
  let toastMount: HTMLDivElement | undefined;
  const announced = new Set<string>();
  let sequence = 0;
  let authorityRevision = 0;
  let controller: AbortController | undefined;
  let dismissController: AbortController | undefined;
  let disposed = false;
  // A paged dismissal review can observe a newer revision than the visible list.
  const isDismissed = (failure: OperationalFailure) => (dismissed().get(failure.id) ?? 0) >= failure.revision;
  const visibleFailures = createMemo(() => snapshot()?.failures.filter(failure => showDismissed() || !isDismissed(failure)) ?? []);
  const label = createMemo(() => {
    if (loading() && snapshot() === undefined) return "Checking status";
    if (unavailable()) return "Status unavailable";
    const current = snapshot();
    return current?.mode === "normal" ? "Normal" : `Alternate · ${current?.unresolvedCount ?? 0}`;
  });

  function dismissWarning(failure: OperationalFailure): void {
    setDismissed(current => new Map(current).set(failure.id, failure.revision));
  }

  function restoreWarning(failure: OperationalFailure): void {
    setDismissed(current => { const next = new Map(current); next.delete(failure.id); return next; });
  }

  function cancelDismissReview(): void {
    dismissController?.abort();
    dismissController = undefined;
    setReadingWarnings(false);
    setDismissReview(undefined);
  }

  function closeStatus(): void {
    cancelDismissReview();
    setHistoryFailure(undefined);
    setOpen(false);
  }

  async function reviewDismissAll(): Promise<void> {
    const operations = props.operations;
    if (operations === undefined || readingWarnings()) return;
    const request = new AbortController();
    dismissController = request;
    setReadingWarnings(true);
    setDismissError(undefined);
    const captured = new Map<string, number>();
    const cursors = new Set<string>();
    let after: string | undefined;
    try {
      do {
        const page = await operations.readOperationalStatus(after, request.signal);
        if (disposed || request.signal.aborted || operations !== props.operations) return;
        for (const failure of page.failures) captured.set(failure.id, failure.revision);
        after = page.nextCursor ?? undefined;
        if (after !== undefined && cursors.has(after)) throw new Error("Repeated status page");
        if (after !== undefined) cursors.add(after);
      } while (after !== undefined);
      setDismissReview(captured);
    } catch {
      if (!disposed && !request.signal.aborted && operations === props.operations) {
        setDismissError("All warnings could not be read. Nothing was dismissed. Try again, or dismiss individual warnings shown below.");
      }
    } finally {
      if (dismissController === request) { dismissController = undefined; setReadingWarnings(false); }
    }
  }

  function confirmDismissAll(): void {
    const captured = dismissReview();
    if (captured === undefined) return;
    setDismissed(current => new Map([...current, ...captured]));
    setShowDismissed(false);
    setDismissReview(undefined);
  }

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
      // Keep unchanged rows mounted, so a projection refresh cannot close a row's confirmation.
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
      closeStatus();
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
    cancelDismissReview();
    setDismissError(undefined);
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
  onCleanup(() => { disposed = true; sequence += 1; controller?.abort(); dismissController?.abort(); });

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
          onClose={closeStatus}
          headerActions={<UiTooltip label="Refresh status">{id =>
            <Button variant="quiet" class="br-icon-button" aria-label="Refresh status" aria-describedby={id}
              disabled={loading()} onClick={() => void refresh(cursor())}><Icon name="reset" /></Button>
          }</UiTooltip>}
          footer={<div class="operational-footer">
            <p class="operational-footer__note">Dismissed warnings stay unresolved. Updated warnings appear again.</p>
            <div class="br-dialog__actions">
              <Show when={dismissed().size > 0}>
                <Button variant="secondary" aria-pressed={showDismissed()} onClick={() => setShowDismissed(value => !value)}>
                  {showDismissed() ? "Hide dismissed" : "Show dismissed"}
                </Button>
              </Show>
              <Button variant="secondary" disabled={readingWarnings() || props.operations === undefined || snapshot()?.unresolvedCount === 0}
                onClick={() => void reviewDismissAll()}>{readingWarnings() ? "Reading warnings…" : "Dismiss all"}</Button>
              <Button variant="secondary" type="button" onClick={closeStatus}>Continue</Button>
            </div>
          </div>}
        >
          <div class="operational-status-panel" aria-busy={loading()}>
            <div class="operational-toast-mount" ref={setDialogToastMount} />
            <Show when={unavailable()}>
              <UiAlert severity="warning" role="alert" title="Status unavailable">
                Continue using unaffected features.
                <Show when={snapshot()}>{(last) => (
                  <span class="operational-status__stale">Last known status · {formatObservationTime(last().observedAt)} · stale</span>
                )}</Show>
              </UiAlert>
            </Show>
            <Show when={dismissError()}>{message => <UiAlert severity="warning" role="alert">{message()}</UiAlert>}</Show>
            <Show when={visibleFailures().length > 0} fallback={<Show when={!loading() && snapshot()}>
              <p class="operational-empty">{snapshot()?.failures.length ? "All warnings on this page are dismissed. They remain unresolved." : "No warnings on this page."}</p>
            </Show>}>
              <div class="system-inventory__scroll" tabIndex={0} aria-label="Operational warnings table">
                <table class="system-inventory__table operational-table" aria-label="Operational warnings">
                  <thead><tr><th scope="col">Issue</th><th scope="col">Source</th><th scope="col">State</th><th scope="col">Last changed</th><th scope="col">Actions</th></tr></thead>
                  <tbody><For each={visibleFailures()}>{(failure) => (
                    <FailureRow failure={failure} operations={props.operations} unavailable={unavailable()}
                      busy={busy().has(failure.id)} message={messages().get(failure.id)} dismissed={isDismissed(failure)}
                      requesting={busy().get(failure.id)?.inFlight ?? false}
                      onAction={(action) => void recover(failure, action)}
                      onCheckRecovery={() => void checkRecovery(failure)}
                      onDismiss={() => dismissWarning(failure)} onRestore={() => restoreWarning(failure)}
                      onViewHistory={() => setHistoryFailure(failure)} />
                  )}</For></tbody>
                </table>
              </div>
            </Show>
            <div class="operational-pager">
              <Show when={cursor() !== undefined}>
                <Button variant="secondary" size="small" type="button" disabled={loading()} onClick={() => void refresh(undefined)}>First page</Button>
              </Show>
              <Show when={snapshot()?.nextCursor}>{(next) => (
                <Button variant="secondary" size="small" type="button" disabled={loading() || unavailable()} onClick={() => void refresh(next())}>More failures</Button>
              )}</Show>
            </div>
          </div>
        </SystemAgendaDialog>
      </Show>
      {/* Owned here because a row remounts, and would close this, whenever its failure changes. */}
      <Show when={props.operations && historyFailure()}>{failure => (
        <FailureHistory failure={failure()} operations={props.operations!} onClose={() => setHistoryFailure(undefined)} />
      )}</Show>
      <Show when={open() && dismissReview()}>{captured => (
        <SystemAgendaDialog title="Dismiss all warnings?" size="small"
          description={`Hide ${captured().size} ${captured().size === 1 ? "warning" : "warnings"} in this tab until it is reloaded.`}
          closeLabel="Cancel dismissing warnings" onClose={() => setDismissReview(undefined)}
          footer={<div class="br-dialog__actions">
            <Button variant="secondary" onClick={() => setDismissReview(undefined)}>Cancel</Button>
            <Button variant="primary" onClick={confirmDismissAll}>Dismiss warnings</Button>
          </div>}>
          <div class="operational-confirm">
            <p>The issues remain unresolved and Operational status will not change. No operation will be retried.</p>
            <p>You can show dismissed warnings again. New or changed warnings will remain visible.</p>
          </div>
        </SystemAgendaDialog>
      )}</Show>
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
