import { Accordion, Button, Icon } from "@brane-uikit";
import { Show, createEffect, createMemo, createSignal } from "solid-js";
import type { OperationalFailureOperations, ReportingCoverage } from "../../bridge/operational/types";
import { SystemAgendaDialog } from "../ui/SystemAgendaDialog";
import { UiAlert, UiKeyValueTable } from "../ui/UiPrimitives";
import { formatObservationTime } from "./FailureHistory";

export function ReportingCoverageNotice(props: {
  coverage: ReportingCoverage;
  operations: OperationalFailureOperations | undefined;
  disabled: boolean;
  onRefresh(): Promise<void>;
}) {
  const [review, setReview] = createSignal(false);
  const [busy, setBusy] = createSignal(false);
  const [message, setMessage] = createSignal<string>();
  // Unchanged polls preserve review; an observed acknowledgement closes it.
  const reviewKey = createMemo(() => `${props.coverage.gapId}:${props.coverage.acknowledged}`);
  createEffect(() => { void reviewKey(); void props.operations;
    setReview(false); setMessage(undefined); });
  const detail = () => props.coverage.stage === "unknown"
    ? "An earlier reporting check failed, but its cause was not retained. The verified current issues are listed below."
    : "Core could not record an operation result. The verified current issues are listed below; diagnostic details identify the reporting failure.";
  async function acknowledge() {
    const operations = props.operations, coverage = props.coverage;
    if (!operations || busy() || props.disabled) return;
    setBusy(true); setMessage(undefined);
    try {
      await operations.acknowledgeReportingGap(coverage.gapId, coverage.historyDigest);
      if (operations !== props.operations || coverage.gapId !== props.coverage.gapId) return;
      setReview(false);
      await props.onRefresh();
    } catch {
      if (operations === props.operations && coverage.gapId === props.coverage.gapId) {
        setMessage("Acknowledgement could not be confirmed. Refresh status to check whether it was recorded. No operation was repeated.");
      }
    } finally { setBusy(false); }
  }
  const diagnostics = () => ["Branespace reporting coverage", `Gap: ${props.coverage.gapId}`,
    `History: ${props.coverage.historyDigest}`, `Stage: ${props.coverage.stage}`,
    `Report: ${props.coverage.reportDigest ?? "Not retained"}`,
    `Operation: ${props.coverage.reportReference ?? "Not retained"}`,
    `Exception families: ${props.coverage.diagnostics[0]}`, `Host sites: ${props.coverage.diagnostics[1]}`,
    `Storage codes: ${props.coverage.diagnostics[2]}`,
    `Acknowledgement event: ${props.coverage.acknowledgementEventId ?? "None"}`].join("\n");
  async function copy() {
    try { await navigator.clipboard.writeText(diagnostics()); setMessage("Diagnostic details copied."); }
    catch { setMessage("Could not copy. Select the details below to copy them manually."); }
  }
  // The durable acknowledgement selects a quiet, initially collapsed history view.
  // Separate instances keep an expanded review from leaving history open afterwards.
  const details = (historical: boolean) => <Accordion class="br-accordion" collapsible>
    <Accordion.Item class="br-accordion__item" value="coverage">
      <Accordion.Header class="br-accordion__heading"><Accordion.Trigger class="br-accordion__trigger">
        {historical ? "Reporting history" : "Reporting details"}<Icon name="plus" />
      </Accordion.Trigger></Accordion.Header>
      <Accordion.Content class="br-accordion__content">
        <Show when={historical}>
          <p>An earlier error report may be missing. This limitation has been reviewed and acknowledged.</p>
          <p>No further action is needed for this notice. Other operational issues keep their status.</p>
        </Show>
        <UiKeyValueTable label="Reporting coverage details" compact>
          <tr><th scope="row">Gap</th><td>{props.coverage.gapId}</td></tr>
          <tr><th scope="row">Reporting stage</th><td>{props.coverage.stage}</td></tr>
          <tr><th scope="row">Report identity</th><td>{props.coverage.reportDigest ?? "Not retained by the earlier version"}</td></tr>
          <Show when={props.coverage.reportReference}>{reference => <tr><th scope="row">Operation</th><td>{reference()}</td></tr>}</Show>
          <tr><th scope="row">Error families</th><td>{props.coverage.diagnostics[0]}</td></tr>
          <tr><th scope="row">Host code locations</th><td>{props.coverage.diagnostics[1]}</td></tr>
          <tr><th scope="row">Storage codes</th><td>{props.coverage.diagnostics[2]}</td></tr>
          <Show when={props.coverage.acknowledgedAt}>{at => <tr><th scope="row">Acknowledged</th><td>{formatObservationTime(at())}</td></tr>}</Show>
          <Show when={props.coverage.acknowledgementEventId}>{id => <tr><th scope="row">Audit event</th><td>{id()}</td></tr>}</Show>
        </UiKeyValueTable>
        <Button variant="secondary" size="small" onClick={() => void copy()}>Copy diagnostic details</Button>
        <Show when={historical && message()}>{text => <p role="status">{text()}</p>}</Show>
      </Accordion.Content>
    </Accordion.Item>
  </Accordion>;
  return <>
    <Show when={!props.coverage.acknowledged} fallback={details(true)}>
      <UiAlert severity="warning" title="An earlier error report may be missing">
        <p>{detail()}</p>
        <p>Acknowledging accepts the missing history. It does not repair an operation or resolve any issue.</p>
        <Button variant="primary" size="small" disabled={props.disabled || !props.operations || busy()}
          onClick={() => setReview(true)}>Review reporting gap</Button>
        {details(false)}
        <Show when={message()}>{text => <p role="status">{text()}</p>}</Show>
      </UiAlert>
    </Show>
    <Show when={review()}>
      <SystemAgendaDialog title="Acknowledge historical reporting gap?" size="small"
        description="Accept the historical limitation after Core verifies current reporting."
        closeLabel="Cancel reporting acknowledgement" onClose={() => { if (!busy()) setReview(false); }}
        footer={<div class="br-dialog__actions">
          <Button variant="secondary" disabled={busy()} onClick={() => setReview(false)}>Cancel</Button>
          <Button variant="primary" disabled={busy() || props.disabled || !props.operations} onClick={() => void acknowledge()}>
            {busy() ? "Verifying current reports…" : "Acknowledge historical reporting gap"}
          </Button>
        </div>}>
        <p>Core will verify current reports and record your acceptance that the earlier missing information cannot be reconstructed.</p>
        <p>Existing issues and unconfirmed operations keep their state. This does not retry work, contact providers, or recover the missing report.</p>
        <Show when={message()}>{text => <UiAlert severity="warning" role="alert">{text()}</UiAlert>}</Show>
      </SystemAgendaDialog>
    </Show>
  </>;
}
