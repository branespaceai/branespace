import { For, Show, createEffect, createMemo, createSignal, onCleanup, untrack } from "solid-js";
import type { ConnectionRecord } from "../contracts/connections";
import type { OAuthAuthorizationStatus, OAuthConnectionOperations } from "../contracts/oauthConnections";
import { OAuthConnectionSetup } from "./OAuthConnectionSetup";
import {
  RemoteToolMutationError, type RemoteCatalogAccess, type RemoteCatalogOperation,
  type RemoteClientOptions, type RemoteClientSelection, type RemoteSource,
  type RemoteToolOperations,
} from "../contracts/remoteTools";
import { UiAlert, UiLoadingIndicator } from "./UiPrimitives";

interface RemoteToolSetupProps {
  readonly source: RemoteSource;
  readonly connections: readonly ConnectionRecord[];
  readonly operations: RemoteToolOperations | undefined;
  readonly oauthOperations?: Partial<OAuthConnectionOperations>;
  readonly refreshRevision: number;
  readonly fixedConnectionId?: string;
  readonly disabled?: boolean;
  readonly onBusyChange?: (busy: boolean) => void;
  readonly onCatalogChange?: (operation: RemoteCatalogOperation | null | undefined) => void;
}

export function RemoteToolSetup(props: RemoteToolSetupProps) {
  const [connectionId, setConnectionId] = createSignal("");
  const [selection, setSelection] = createSignal<RemoteClientSelection>();
  const [options, setOptions] = createSignal<RemoteClientOptions>();
  const [optionId, setOptionId] = createSignal("");
  const [access, setAccess] = createSignal<RemoteCatalogAccess>();
  const [operation, setOperation] = createSignal<RemoteCatalogOperation | null>();
  const [oauthStatus, setOAuthStatus] = createSignal<OAuthAuthorizationStatus>();
  const [loading, setLoading] = createSignal(false);
  const [busy, setBusy] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const [feedback, setFeedback] = createSignal<string>();
  const [unknownAttempt, setUnknownAttempt] = createSignal<(() => Promise<void>)>();
  const [now, setNow] = createSignal(Date.now());
  const [optionsDeadline, setOptionsDeadline] = createSignal(0);
  const [accessDeadline, setAccessDeadline] = createSignal(0);
  let generation = 0;
  let readController: AbortController | undefined;
  let commandController: AbortController | undefined;
  const clock = window.setInterval(() => setNow(Date.now()), 1_000);

  const candidates = createMemo(() => props.connections.filter((connection) =>
    connection.connectionTypeId === props.source.connectionTypeId && connection.status === "active"));
  const selectedConnectionId = createMemo(() => props.source.connectionId ?? props.fixedConnectionId ?? connectionId());
  const connection = createMemo(() => candidates().find((item) => item.connectionId === selectedConnectionId()));
  const target = createMemo(() => selectedConnectionId() === "" ? undefined : {
    sourceId: props.source.sourceId, connectionId: selectedConnectionId(),
  });
  const sourceEnabled = createMemo(() => props.source.state === "declared" || props.source.state === "active");
  const enabled = createMemo(() => props.operations !== undefined && sourceEnabled() && connection() !== undefined);
  const unresolved = createMemo(() => {
    const current = operation();
    return current !== undefined && current !== null && ["reserved", "dispatch_started", "unavailable"].includes(current.status);
  });
  const oauthReady = createMemo(() => props.source.authenticationClass !== "oauth_bearer" || (
    oauthStatus()?.connectionId === selectedConnectionId() && oauthStatus()?.lifecycleState === "ready" &&
    !oauthStatus()?.disconnectPending && (oauthStatus()?.refreshAvailable === true || (oauthStatus()?.expiresAtEpochMs ?? 0) > now())
  ));
  const locked = createMemo(() => props.disabled === true || !enabled() || !oauthReady() || busy() || loading() || unknownAttempt() !== undefined);
  const freshOptions = createMemo(() => options() !== undefined && now() < optionsDeadline());
  const freshAccess = createMemo(() => access() !== undefined && now() < accessDeadline());
  const savedGatewayName = createMemo(() => options()?.options.find((item) => item.clientId === selection()?.clientId)?.publicName ?? "Saved gateway unavailable");
  createEffect(() => props.onBusyChange?.(busy()));

  function showCatalog(value: RemoteCatalogOperation | null | undefined) {
    setOperation(value);
    props.onCatalogChange?.(value);
  }

  createEffect(() => {
    props.refreshRevision;
    const operations = props.operations;
    const scope = target();
    props.source.revision;
    connection()?.updatedAt;
    generation += 1;
    readController?.abort();
    commandController?.abort();
    setSelection(undefined);
    setOptions(undefined);
    setAccess(undefined);
    setOperation(undefined);
    setOptionId("");
    setError(undefined);
    setFeedback(undefined);
    setLoading(false);
    setBusy(false);
    setUnknownAttempt(undefined);
    if (operations !== undefined && scope !== undefined) untrack(() => void refresh(operations, scope));
  });

  onCleanup(() => {
    generation += 1;
    readController?.abort();
    commandController?.abort();
    window.clearInterval(clock);
    props.onBusyChange?.(false);
  });

  async function refresh(operations = props.operations, scope = target()) {
    if (operations === undefined || scope === undefined || busy() || props.disabled) return;
    const expected = generation;
    readController?.abort();
    const controller = new AbortController();
    readController = controller;
    const timeout = window.setTimeout(() => controller.abort(), 8_000);
    setLoading(true);
    setError(undefined);
    setAccess(undefined);
    setOptions(undefined);
    setOptionId("");
    try {
      const request = { ...scope, signal: controller.signal };
      const [chosen, available, latest] = await Promise.allSettled([
        operations.inspectRemoteClientSelection(request), operations.listRemoteClientOptions(request), operations.inspectLatestRemoteCatalog(request),
      ]);
      if (expected !== generation || controller !== readController) return;
      setSelection(chosen.status === "fulfilled" ? chosen.value : undefined);
      showCatalog(latest.status === "fulfilled" ? latest.value.operation : undefined);
      if (available.status === "fulfilled") {
        setOptions(available.value);
        setOptionsDeadline(Date.now() + available.value.expiresInSeconds * 1_000);
      }
      if ([chosen, available, latest].some((result) => result.status === "rejected")) {
        setError("Some MCP setup details are unavailable. Refresh to inspect the current state.");
      }
    } finally {
      window.clearTimeout(timeout);
      if (controller === readController) {
        readController = undefined;
        setLoading(false);
      }
    }
  }

  async function review() {
    const operations = props.operations;
    const scope = target();
    if (operations === undefined || scope === undefined || locked() || selection()?.state !== "selected") return;
    const expected = generation;
    const controller = new AbortController();
    readController = controller;
    const timeout = window.setTimeout(() => controller.abort(), 8_000);
    setLoading(true);
    setAccess(undefined);
    setError(undefined);
    try {
      const result = await operations.reviewRemoteCatalogAccess({ ...scope, signal: controller.signal });
      if (expected !== generation || controller !== readController) return;
      if (result.selectionRevision !== selection()?.revision) {
        setError("The gateway choice changed. Refresh before reviewing catalog access.");
        return;
      }
      setAccess(result);
      setAccessDeadline(Math.min(Date.now() + result.expiresInSeconds * 1_000,
        result.recipientReview === undefined ? Infinity : Date.parse(result.recipientReview.expires_at)));
    } catch {
      if (expected === generation) setError("Catalog access cannot be reviewed for this connection right now.");
    } finally {
      window.clearTimeout(timeout);
      if (controller === readController) {
        readController = undefined;
        setLoading(false);
      }
    }
  }

  async function attempt(action: (signal: AbortSignal) => Promise<{ message: string | undefined; apply: () => void }>) {
    if (busy() || props.disabled) return;
    const expected = generation;
    const controller = new AbortController();
    commandController = controller;
    const timeout = window.setTimeout(() => controller.abort(), 60_000);
    setBusy(true);
    setError(undefined);
    setFeedback(undefined);
    try {
      const result = await action(controller.signal);
      if (expected !== generation) return;
      result.apply();
      setUnknownAttempt(undefined);
      setFeedback(result.message);
    } catch (caught) {
      if (expected !== generation) return;
      const failure = caught instanceof RemoteToolMutationError ? caught : new RemoteToolMutationError("outcome_unknown");
      setError(failure.message);
      if (failure.outcome === "outcome_unknown") setUnknownAttempt(() => () => attempt(action));
      setAccess(undefined);
      setOptions(undefined);
    } finally {
      window.clearTimeout(timeout);
      if (commandController === controller) {
        commandController = undefined;
        setBusy(false);
      }
    }
  }

  function saveGateway(clear = false) {
    const operations = props.operations;
    const scope = target();
    const chosen = selection();
    const available = options();
    const option = available?.options.find((item) => item.optionId === optionId());
    if (operations === undefined || scope === undefined || locked() || chosen === undefined) return;
    if (!clear && (!freshOptions() || available === undefined || option === undefined || available.selectionRevision !== chosen.revision)) return;
    if (clear && chosen.state !== "selected") return;
    const request = { ...scope, expectedRevision: chosen.revision, idempotencyKey: crypto.randomUUID() };
    const save = clear ? undefined : { ...request, snapshotId: available!.snapshotId, optionId: option!.optionId };
    void attempt(async (signal) => {
      const result = clear
        ? await operations.clearRemoteClientSelection({ ...request, signal })
        : await operations.saveRemoteClientSelection({ ...save!, signal });
      return {
        message: result.selection.state === "selected" ? "Gateway choice saved. Review catalog access next." : "Gateway choice cleared.",
        apply() {
          setSelection(result.selection);
          setOptionsDeadline(0);
          setOptionId("");
          setAccess(undefined);
        },
      };
    });
  }

  function catalogAction(action: "authorize" | "revoke" | "discover") {
    const operations = props.operations;
    const scope = target();
    const reviewed = access();
    if (operations === undefined || scope === undefined || reviewed === undefined || locked() || !freshAccess()) return;
    if (action === "discover" && (reviewed.grantStatus !== "active" || reviewed.grantRevision === null || unresolved())) return;
    const request = { ...scope, requirementId: reviewed.requirementId, expectedSelectionRevision: reviewed.selectionRevision,
      expectedGrantRevision: reviewed.grantRevision, idempotencyKey: crypto.randomUUID() };
    void attempt(async (signal) => {
      if (action === "discover") {
        const result = await operations.discoverRemoteCatalog({ ...request, expectedGrantRevision: reviewed.grantRevision!, signal });
        return { message: undefined, apply: () => showCatalog(result) };
      }
      const result = action === "authorize" ? await operations.authorizeRemoteCatalog({ ...request, recipientReview: reviewed.recipientReview, signal }) : await operations.revokeRemoteCatalog({ ...request, signal });
      return { message: result.action === "authorize" ? "Access request recorded. Review current access before discovery." : "Revocation recorded. Review current access to confirm its state.",
        apply: () => setAccess(undefined) };
    });
  }

  return (
    <section class="remote-tool-setup" aria-label={`MCP setup for ${props.source.publicName}`}>
      <header><h3>{props.source.publicName}</h3><p>Choose how Branespace connects, then review catalog access.</p></header>
      <Show when={props.source.connectionId === null && props.fixedConnectionId === undefined} fallback={<p>Connection: {connection()?.displayName ?? "Saved connection unavailable"}</p>}>
        <label>Connection
          <select class="system-agenda__select" aria-label="MCP connection" value={connectionId()} disabled={busy()}
            onChange={(event) => setConnectionId(event.currentTarget.value)}>
            <option value="">Choose a connection</option>
            <For each={candidates()}>{(item) => <option value={item.connectionId}>{item.displayName}</option>}</For>
          </select>
        </label>
      </Show>
      <Show when={target() !== undefined}>
        <Show when={props.source.authenticationClass === "oauth_bearer"}>
          <OAuthConnectionSetup connectionId={selectedConnectionId()} operations={props.oauthOperations}
            sourceId={props.source.sourceId} sourceRevision={props.source.revision}
            refreshRevision={props.refreshRevision} nowEpochMs={now()} onStatusChange={setOAuthStatus} />
        </Show>
        <div class="remote-tools__actions">
          <button class="system-action system-action--quiet" type="button" disabled={busy() || loading() || props.operations === undefined}
            onClick={() => void refresh()}>Refresh saved state</button>
        </div>
        <Show when={loading()}><UiLoadingIndicator label="Reading MCP setup…" variant="linear" /></Show>
        <Show when={error()}>{(message) => <UiAlert severity="error">{message()}</UiAlert>}</Show>
        <Show when={feedback()}>{(message) => <p class="system-success" role="status">{message()}</p>}</Show>
        <Show when={unknownAttempt()}>{(retry) => <UiAlert severity="warning" title="Request result unknown">
          Inspect the saved state. Retrying uses the same request key, which Core checks against its recorded state.
          <button type="button" class="system-action" disabled={busy() || loading() || props.operations === undefined}
            onClick={() => void retry()()}>Retry same request</button>
        </UiAlert>}</Show>
        <Show when={!sourceEnabled()}><p>This source is {props.source.state}. Its saved history remains inspectable.</p></Show>
        <Show when={selection()}>{(chosen) => <p role="status">Gateway: {chosen().state === "selected" ? savedGatewayName() : "Not selected"}</p>}</Show>
        <div class="remote-tools__actions">
          <label>Gateway
            <select class="system-agenda__select" aria-label="MCP gateway" value={optionId()} disabled={locked() || !freshOptions()}
              onChange={(event) => setOptionId(event.currentTarget.value)}>
              <option value="">Choose a gateway</option>
              <For each={options()?.options ?? []}>{(item) => <option value={item.optionId}>{item.publicName}</option>}</For>
            </select>
          </label>
          <button class="system-action" type="button" disabled={locked() || !freshOptions() || optionId() === "" || selection() === undefined}
            onClick={() => saveGateway()}>Save gateway</button>
          <button class="system-action system-action--quiet" type="button" disabled={locked() || selection()?.state !== "selected"}
            onClick={() => saveGateway(true)}>Clear gateway</button>
        </div>
        <Show when={options() !== undefined && !freshOptions()}><p>Refresh saved state to choose another gateway.</p></Show>
        <Show when={options()?.options.length === 0}><p>No compatible gateway is available for this source.</p></Show>
        <button class="system-action" type="button" disabled={locked() || selection()?.state !== "selected"}
          onClick={() => void review()}>Review catalog access</button>
        <Show when={access()}>{(reviewed) => <section class="remote-tool-review" aria-label="Catalog access review">
          <h4>Catalog access</h4>
          <dl>
            <div><dt>Destination</dt><dd>{reviewed().endpoint}</dd></div>
            <div><dt>Risk</dt><dd>{reviewed().riskClass}</dd></div>
            <div><dt>Access</dt><dd>{reviewed().grantStatus}</dd></div>
            <div><dt>Authentication</dt><dd>{reviewed().authenticationClass === "oauth_bearer" ? "OAuth sign-in" : reviewed().authenticationClass === "static_bearer" ? "Bearer credential" : "No credentials"}</dd></div>
          </dl>
          <p>Allow this gateway to contact the destination and read its tool catalog. Calling tools requires separate authority.</p>
          <Show when={reviewed().recipientReview}>{(recipient) => <section aria-label="Credential recipient review">
            <h4>Trust this credential recipient</h4>
            <p>The destination receives this connection's bearer credential. Accept only if you trust it not to reflect or disclose the credential. Response scans cannot guarantee confidentiality; returned content remains untrusted.</p>
            <details open><summary>Exact recipient review · {recipient().fingerprint}</summary><pre>{recipient().rendering}</pre></details>
          </section>}</Show>
          <details><summary>Technical scope</summary><dl>
            <div><dt>Capability</dt><dd>{reviewed().capabilityName}</dd></div>
            <div><dt>Provider</dt><dd>{reviewed().providerId}</dd></div>
            <div><dt>Network policy</dt><dd>{reviewed().networkPolicyClass}</dd></div>
            <div><dt>Data egress</dt><dd>{reviewed().dataEgressClass}</dd></div>
          </dl></details>
          <Show when={!freshAccess()}><p>This review expired. Review catalog access again.</p></Show>
          <div class="remote-tools__actions">
            <button class="system-action" type="button" disabled={locked() || !freshAccess() || reviewed().grantStatus === "active"}
              onClick={() => catalogAction("authorize")}>{reviewed().recipientReview === undefined ? "Allow catalog access" : "Trust recipient and allow catalog access"}</button>
            <button class="system-action system-action--quiet" type="button" disabled={locked() || !freshAccess() || reviewed().grantStatus !== "active"}
              onClick={() => catalogAction("revoke")}>Revoke catalog access</button>
            <button class="system-action" type="button" disabled={locked() || !freshAccess() || reviewed().grantStatus !== "active" || unresolved()}
              onClick={() => catalogAction("discover")}>{busy() ? "Working…" : "Discover tools"}</button>
          </div>
        </section>}</Show>
        <Show when={operation() !== undefined}>
          <section aria-label="Last catalog discovery"><h4>Last discovery</h4><p role="status">{catalogStatus(operation() ?? null, now())}</p></section>
        </Show>
      </Show>
    </section>
  );
}

function catalogStatus(operation: RemoteCatalogOperation | null, now: number): string {
  if (operation === null) return "No catalog discovery recorded.";
  if (["reserved", "dispatch_started", "unavailable"].includes(operation.status)) return "Discovery is unresolved. Refresh to inspect it before starting another request.";
  if (operation.status === "rejected") return "Catalog discovery was rejected. Review the connection and access before trying again.";
  if (!operation.catalogAvailable || (operation.expiresAtEpochMs ?? 0) <= now) return "Catalog discovery completed, but its live contents are unavailable. Review access before a new discovery.";
  return "Catalog discovered. Choose tools in a Run Profile.";
}
