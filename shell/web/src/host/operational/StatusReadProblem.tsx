import { Accordion, Button, Icon } from "@brane-uikit";
import { Show, createEffect, createSignal } from "solid-js";
import { ApiClientError } from "../../bridge/transport/apiClient";
import { UiAlert, UiKeyValueTable } from "../ui/UiPrimitives";
import { formatObservationTime } from "./FailureHistory";

export interface StatusReadProblem {
  readonly code: string;
  readonly title: string;
  readonly detail: string;
  readonly nextStep: string;
  readonly checkedAt: string;
  readonly httpStatus?: number;
}

/** Closed host-authored explanations; exception messages and HTTP bodies are never displayed. */
export function statusReadProblem(error?: unknown): StatusReadProblem {
  const problem = (code: string, title: string, detail: string, nextStep: string): StatusReadProblem => ({
    code, title, detail, nextStep, checkedAt: new Date().toISOString(),
    httpStatus: error instanceof ApiClientError && Number.isInteger(error.status)
      && error.status! >= 100 && error.status! <= 599 ? error.status : undefined,
  });
  if (error === undefined) return problem("connection_required", "Connect to Core to check status",
    "This window does not have an active connection to Core.",
    "Complete the connection to Core, then check status again.");
  if (error instanceof ApiClientError) {
    if (error.kind === "http") {
      if (error.status === 503 && error.detailCode === "operational_reporting_incomplete") return problem(
        "operational_reporting_incomplete", "The operational report is incomplete",
        "Core could not save an earlier operational report. The issue list may be missing information.",
        "Copy the diagnostic details and report this problem so the missing report can be investigated. Refreshing or restarting alone cannot restore it.",
      );
      if (error.status === 503 && error.detailCode === "operational_startup_check_failed") return problem(
        "operational_startup_check_failed", "Core could not verify its operational history",
        "The startup check of saved operational reports did not complete.",
        "Copy the diagnostic details and check the Core startup log before restarting Core.",
      );
      if (error.status === 503 && error.detailCode === "operational_reporting_pending") return problem(
        "operational_reporting_pending", "Some operation results are not yet confirmed",
        "Core has not finished recording or checking operation results, so it cannot show a complete status.",
        "Try again shortly. If this continues, copy the diagnostic details and report the problem.",
      );
      if (error.status === 401 || error.status === 403) return problem("connection_rejected", "Reconnect to Core to check status",
        "Core did not accept this window’s access to operational status.",
        "Reconnect this window to Core, then try again.");
      if (error.status === 409) return problem("status_changed", "The issue list changed while it was loading",
        "Core could not return a consistent page of issues.", "Try again to load the latest issue list from the first page.");
      return problem("status_request_failed", "Core could not load operational status",
        "Core responded, but the status request failed. Its cause was not included in the response.",
        "Try again. If this continues, copy the diagnostic details and check the Core log.");
    }
    if (error.kind === "network") return problem("core_unreachable", "Could not reach Core",
      "The connection failed while checking operational status.",
      "Check that Core is running and this window is connected to it, then try again.");
    if (error.kind === "aborted") return problem("status_check_interrupted", "The status check did not finish",
      "The request was interrupted before a complete status arrived.", "Try again to check the current status.");
    if (error.kind === "invalid_json" || error.kind === "response_too_large") return problem(
      "invalid_status_response", "Core returned a status report this window could not read",
      "The response was incomplete or did not match the expected format.",
      "Check that Core and Web Shell use matching versions. If this continues, copy the diagnostic details and report the problem.");
  }
  return problem("status_check_failed", "Could not read operational status",
    "The status check failed before a complete report could be displayed.",
    "Try again. If this continues, copy the diagnostic details and report the problem.");
}

export function StatusReadNotice(props: {
  problem: StatusReadProblem;
  loading: boolean;
  canRetry: boolean;
  lastObservedAt?: string;
  onRetry(): void;
}) {
  const [copyState, setCopyState] = createSignal<"idle" | "copied" | "failed">("idle");
  const needsInvestigation = () => props.problem.code === "operational_reporting_incomplete"
    || props.problem.code === "operational_startup_check_failed";
  createEffect(() => { void props.problem; setCopyState("idle"); });
  const details = () => ["Branespace operational status check", `Code: ${props.problem.code}`,
    "Request: GET /api/v1/operational-status", `Checked: ${props.problem.checkedAt}`,
    ...(props.problem.httpStatus ? [`HTTP status: ${props.problem.httpStatus}`] : []),
    `Last complete report: ${props.lastObservedAt ?? "None received in this window"}`].join("\n");
  async function copy() {
    const current = props.problem;
    try {
      await navigator.clipboard.writeText(details());
      if (current === props.problem) setCopyState("copied");
    } catch { if (current === props.problem) setCopyState("failed"); }
  }
  return <UiAlert severity="warning" role="alert" title={props.problem.title}>
    <p>{props.problem.detail}</p>
    <p>{props.problem.nextStep}</p>
    <Show when={props.lastObservedAt}>{last => <span class="operational-status__stale">
      Last known status · {formatObservationTime(last())} · stale
    </span>}</Show>
    <div class="ui-alert__actions">
      <Button variant={needsInvestigation() ? "secondary" : "primary"} size="small" disabled={props.loading || !props.canRetry} onClick={props.onRetry}>
        {props.loading ? "Checking…" : "Try again"}
      </Button>
      <Button variant={needsInvestigation() ? "primary" : "secondary"} size="small" onClick={() => void copy()}>Copy diagnostic details</Button>
      <span role="status">{copyState() === "copied" ? "Details copied." : copyState() === "failed"
        ? "Could not copy. Open Diagnostic details and copy them manually." : ""}</span>
    </div>
    <Accordion class="br-accordion" collapsible>
      <Accordion.Item class="br-accordion__item" value="diagnostics">
        <Accordion.Header class="br-accordion__heading"><Accordion.Trigger class="br-accordion__trigger">
          Diagnostic details<Icon name="plus" />
        </Accordion.Trigger></Accordion.Header>
        <Accordion.Content class="br-accordion__content">
          <UiKeyValueTable label="Status check details" compact>
            <tr><th scope="row">Code</th><td>{props.problem.code}</td></tr>
            <tr><th scope="row">Request</th><td>GET /api/v1/operational-status</td></tr>
            <tr><th scope="row">Checked</th><td>{props.problem.checkedAt}</td></tr>
            <Show when={props.problem.httpStatus}>{status => <tr><th scope="row">HTTP status</th><td>{status()}</td></tr>}</Show>
            <tr><th scope="row">Last complete report</th><td>{props.lastObservedAt ?? "None received in this window"}</td></tr>
          </UiKeyValueTable>
        </Accordion.Content>
      </Accordion.Item>
    </Accordion>
  </UiAlert>;
}
