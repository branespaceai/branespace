import {
  For,
  Show,
  createEffect,
  createSignal,
  onCleanup,
} from "solid-js";

import {
  RelevanceAuthorizationMutationError,
  type RelevanceAuthorizationFocus,
  type RelevanceMaintenanceAuthorizationRoute,
  type RelevanceAuthorizationOperations,
  type RelevanceAuthorizationRoute,
} from "../../contracts/relevance/relevanceAuthorizations";
import { UiAlert, UiLoadingIndicator, UiTooltip } from "../ui/UiPrimitives";

const QUERY_DEADLINE_MS = 8_000;
const MUTATION_DEADLINE_MS = 12_000;

interface PendingRouteAction {
  readonly kind: "query" | "maintenance";
  readonly action: "grant" | "revoke";
  readonly sourcePluginId: string;
  readonly authorityScopeDigest: string;
}

interface SystemRelevancePermissionsPanelProps {
  readonly active: boolean;
  readonly authorityAvailable: boolean;
  readonly operations: RelevanceAuthorizationOperations | undefined;
  readonly focus: RelevanceAuthorizationFocus | undefined;
  readonly moduleName?: (pluginId: string) => string | undefined;
  readonly onAuthorizationChanged?: () => void;
}

export function SystemRelevancePermissionsPanel(
  props: SystemRelevancePermissionsPanelProps,
) {
  const [routes, setRoutes] = createSignal<
    readonly RelevanceAuthorizationRoute[]
  >([]);
  const [maintenanceRoutes, setMaintenanceRoutes] = createSignal<
    readonly RelevanceMaintenanceAuthorizationRoute[]
  >([]);
  const [queryLoading, setQueryLoading] = createSignal(false);
  const [maintenanceLoading, setMaintenanceLoading] = createSignal(false);
  const [busySourcePluginId, setBusySourcePluginId] = createSignal<string>();
  const [pendingAction, setPendingAction] =
    createSignal<PendingRouteAction>();
  const [error, setError] = createSignal<string>();
  const [queryError, setQueryError] = createSignal<string>();
  const [maintenanceError, setMaintenanceError] = createSignal<string>();
  const [status, setStatus] = createSignal<string>();
  let querySequence = 0;
  let maintenanceSequence = 0;
  let mutationSequence = 0;
  let queryController: AbortController | undefined;
  let maintenanceController: AbortController | undefined;
  let mutationController: AbortController | undefined;
  let previousFocusKey = "";

  createEffect(() => {
    const focus = props.focus;
    const focusKey = focus === undefined
      ? ""
      : `${focus.sessionId}/${focus.turnId ?? ""}`;
    const operations = props.operations;
    const active = props.active;

    if (focusKey !== previousFocusKey) {
      previousFocusKey = focusKey;
      querySequence += 1;
      mutationSequence += 1;
      queryController?.abort();
      mutationController?.abort();
      queryController = undefined;
      mutationController = undefined;
      setRoutes([]);
      setQueryLoading(false);
      setBusySourcePluginId(undefined);
      setPendingAction(undefined);
      setError(undefined);
      setQueryError(undefined);
      setStatus(undefined);
    }

    if (!active) {
      querySequence += 1;
      maintenanceSequence += 1;
      queryController?.abort();
      maintenanceController?.abort();
      queryController = undefined;
      maintenanceController = undefined;
      setQueryLoading(false);
      setMaintenanceLoading(false);
      return;
    }
    if (operations === undefined) return;
    void refresh(operations, focus);
  });

  onCleanup(() => {
    querySequence += 1;
    maintenanceSequence += 1;
    mutationSequence += 1;
    queryController?.abort();
    maintenanceController?.abort();
    mutationController?.abort();
  });

  async function refresh(
    operations = props.operations,
    focus = props.focus,
    preserveMutationFeedback = false,
  ): Promise<boolean> {
    if (operations === undefined) return false;
    setPendingAction(undefined);
    if (!preserveMutationFeedback) {
      setError(undefined);
      setStatus(undefined);
    }
    const [queryCurrent, maintenanceCurrent] = await Promise.all([
      focus === undefined
        ? Promise.resolve(true)
        : refreshQuery(operations, focus, preserveMutationFeedback),
      refreshMaintenance(operations, preserveMutationFeedback),
    ]);
    return queryCurrent && maintenanceCurrent;
  }

  async function refreshQuery(
    operations: RelevanceAuthorizationOperations,
    focus: RelevanceAuthorizationFocus,
    preserveMutationFeedback: boolean,
  ): Promise<boolean> {
    const sequence = querySequence + 1;
    querySequence = sequence;
    queryController?.abort();
    const controller = new AbortController();
    queryController = controller;
    const timeout = window.setTimeout(
      () => controller.abort(),
      QUERY_DEADLINE_MS,
    );
    setQueryLoading(true);
    setQueryError(undefined);
    try {
      const inspection = await operations.inspectRelevanceAuthorizations({
        focus,
        signal: controller.signal,
      });
      if (sequence !== querySequence) return false;
      setRoutes(inspection.routes);
      return true;
    } catch {
      if (sequence !== querySequence) return false;
      setRoutes([]);
      if (preserveMutationFeedback) {
        setError(
          "The command completed, but the current route projection could not be refreshed. Refresh before making another change.",
        );
      } else {
        setQueryError(
          "Core could not inspect relevance permissions for this conversation. No permission change is available until the current routes can be read.",
        );
      }
      return false;
    } finally {
      window.clearTimeout(timeout);
      if (queryController === controller) queryController = undefined;
      if (sequence === querySequence) setQueryLoading(false);
    }
  }

  async function refreshMaintenance(
    operations: RelevanceAuthorizationOperations,
    preserveMutationFeedback: boolean,
  ): Promise<boolean> {
    const sequence = maintenanceSequence + 1;
    maintenanceSequence = sequence;
    maintenanceController?.abort();
    const controller = new AbortController();
    maintenanceController = controller;
    const timeout = window.setTimeout(
      () => controller.abort(),
      QUERY_DEADLINE_MS,
    );
    setMaintenanceLoading(true);
    setMaintenanceError(undefined);
    try {
      const inspection =
        await operations.inspectRelevanceMaintenanceAuthorizations({
          signal: controller.signal,
        });
      if (sequence !== maintenanceSequence) return false;
      setMaintenanceRoutes(inspection.routes);
      return true;
    } catch {
      if (sequence !== maintenanceSequence) return false;
      setMaintenanceRoutes([]);
      if (preserveMutationFeedback) {
        setError(
          "The command completed, but host-managed indexing authority could not be refreshed. Refresh before making another change.",
        );
      } else {
        setMaintenanceError(
          "Core could not inspect host-managed indexing authority. No indexing permission change is available until the exact routes can be read.",
        );
      }
      return false;
    } finally {
      window.clearTimeout(timeout);
      if (maintenanceController === controller) maintenanceController = undefined;
      if (sequence === maintenanceSequence) setMaintenanceLoading(false);
    }
  }

  function reviewRouteAction(
    route: RelevanceAuthorizationRoute,
    action: "grant" | "revoke",
  ): void {
    const digest = route.authorityScopeDigest;
    if (
      digest === undefined ||
      busySourcePluginId() !== undefined ||
      (action === "grant" && route.state !== "permission_needed") ||
      (action === "revoke" && route.state !== "authorized")
    ) {
      return;
    }
    setPendingAction({
      kind: "query",
      action,
      sourcePluginId: route.sourcePluginId,
      authorityScopeDigest: digest,
    });
    setError(undefined);
    setStatus(undefined);
  }

  function reviewMaintenanceAction(
    route: RelevanceMaintenanceAuthorizationRoute,
    action: "grant" | "revoke",
  ): void {
    const digest = route.authorityScopeDigest;
    if (
      digest === undefined ||
      busySourcePluginId() !== undefined ||
      (action === "grant" && route.state !== "permission_needed") ||
      (action === "revoke" && route.state !== "authorized")
    ) {
      return;
    }
    setPendingAction({
      kind: "maintenance",
      action,
      sourcePluginId: route.sourcePluginId,
      authorityScopeDigest: digest,
    });
    setError(undefined);
    setStatus(undefined);
  }

  async function confirmRouteAction(
    route: RelevanceAuthorizationRoute,
  ): Promise<void> {
    const operations = props.operations;
    const focus = props.focus;
    const pending = pendingAction();
    if (
      operations === undefined ||
      focus === undefined ||
      pending === undefined ||
      pending.kind !== "query" ||
      busySourcePluginId() !== undefined ||
      pending.sourcePluginId !== route.sourcePluginId ||
      pending.authorityScopeDigest !== route.authorityScopeDigest ||
      (pending.action === "grant" && route.state !== "permission_needed") ||
      (pending.action === "revoke" && route.state !== "authorized")
    ) {
      return;
    }

    const sequence = mutationSequence + 1;
    mutationSequence = sequence;
    const controller = new AbortController();
    mutationController = controller;
    const timeout = window.setTimeout(
      () => controller.abort(),
      MUTATION_DEADLINE_MS,
    );
    setBusySourcePluginId(route.sourcePluginId);
    setError(undefined);
    setStatus(undefined);
    try {
      const inspection =
        pending.action === "grant"
          ? await operations.grantRelevanceAuthorization({
              focus,
              sourcePluginId: pending.sourcePluginId,
              authorityScopeDigest: pending.authorityScopeDigest,
              authorizeExactScope: true,
              signal: controller.signal,
            })
          : await operations.revokeRelevanceAuthorization({
              focus,
              sourcePluginId: pending.sourcePluginId,
              authorityScopeDigest: pending.authorityScopeDigest,
              revokeExactScope: true,
              signal: controller.signal,
            });
      if (sequence !== mutationSequence) return;
      setRoutes(inspection.routes);
      setPendingAction(undefined);
      setStatus(
        pending.action === "grant"
          ? "The exact relevance route is authorized for this conversation."
          : "The exact relevance route authorization was revoked.",
      );
      try {
        props.onAuthorizationChanged?.();
      } catch {
        // A disposable presentation listener cannot make a confirmed Core
        // mutation uncertain or suppress the explicit projection refresh.
      }
      await refresh(operations, focus, true);
    } catch (caught) {
      if (sequence !== mutationSequence) return;
      const mutationError =
        caught instanceof RelevanceAuthorizationMutationError
          ? caught
          : new RelevanceAuthorizationMutationError(
              "outcome_unknown",
              "The relevance-authorization outcome is unknown. The command was not retried; refresh the current route before deciding again.",
            );
      setPendingAction(undefined);
      setError(mutationError.message);
    } finally {
      window.clearTimeout(timeout);
      if (mutationController === controller) mutationController = undefined;
      if (sequence === mutationSequence) setBusySourcePluginId(undefined);
    }
  }

  async function confirmMaintenanceAction(
    route: RelevanceMaintenanceAuthorizationRoute,
  ): Promise<void> {
    const operations = props.operations;
    const pending = pendingAction();
    if (
      operations === undefined ||
      pending === undefined ||
      pending.kind !== "maintenance" ||
      busySourcePluginId() !== undefined ||
      pending.sourcePluginId !== route.sourcePluginId ||
      pending.authorityScopeDigest !== route.authorityScopeDigest ||
      (pending.action === "grant" && route.state !== "permission_needed") ||
      (pending.action === "revoke" && route.state !== "authorized")
    ) {
      return;
    }
    const sequence = mutationSequence + 1;
    mutationSequence = sequence;
    const controller = new AbortController();
    mutationController = controller;
    const timeout = window.setTimeout(
      () => controller.abort(),
      MUTATION_DEADLINE_MS,
    );
    setBusySourcePluginId(route.sourcePluginId);
    setError(undefined);
    setStatus(undefined);
    try {
      const inspection =
        pending.action === "grant"
          ? await operations.grantRelevanceMaintenanceAuthorization({
              sourcePluginId: pending.sourcePluginId,
              authorityScopeDigest: pending.authorityScopeDigest,
              authorizeExactScope: true,
              signal: controller.signal,
            })
          : await operations.revokeRelevanceMaintenanceAuthorization({
              sourcePluginId: pending.sourcePluginId,
              authorityScopeDigest: pending.authorityScopeDigest,
              revokeExactScope: true,
              signal: controller.signal,
            });
      if (sequence !== mutationSequence) return;
      setMaintenanceRoutes(inspection.routes);
      setPendingAction(undefined);
      setStatus(
        pending.action === "grant"
          ? "Host-managed semantic indexing is authorized for this exact scope."
          : "Host-managed semantic indexing authority was revoked and release is fenced.",
      );
      try {
        props.onAuthorizationChanged?.();
      } catch {
        // Presentation listeners cannot change a confirmed Core outcome.
      }
      await refresh(operations, props.focus, true);
    } catch (caught) {
      if (sequence !== mutationSequence) return;
      const mutationError =
        caught instanceof RelevanceAuthorizationMutationError
          ? caught
          : new RelevanceAuthorizationMutationError(
              "outcome_unknown",
              "The maintenance-authorization outcome is unknown. The command was not retried; refresh before deciding again.",
            );
      setPendingAction(undefined);
      setError(mutationError.message);
    } finally {
      window.clearTimeout(timeout);
      if (mutationController === controller) mutationController = undefined;
      if (sequence === mutationSequence) setBusySourcePluginId(undefined);
    }
  }

  return (
    <section
      class="relevance-permissions system-agenda"
      aria-labelledby="relevance-permissions-title"
      aria-busy={
        queryLoading() ||
        maintenanceLoading() ||
        busySourcePluginId() !== undefined
      }
    >
      <div class="system-agenda__toolbar">
        <div class="system-agenda__toolbar-primary">
          <div
            class="system-agenda__summary"
            aria-label={`${routes().length} relevance permission routes`}
          >
            <span id="relevance-permissions-title">Conversation relevance</span>
            <strong>{routes().length}</strong>
          </div>
        </div>
        <div class="system-agenda__toolbar-actions">
          <UiTooltip label="Reload exact relevance routes from Core">
            {(descriptionId) => (
              <button
                class="system-agenda__icon-action"
                type="button"
                aria-label="Refresh relevance permissions"
                aria-describedby={descriptionId}
                disabled={
                  props.operations === undefined ||
                  queryLoading() ||
                  maintenanceLoading() ||
                  busySourcePluginId() !== undefined
                }
                onClick={() => void refresh()}
              >
                <RefreshIcon />
              </button>
            )}
          </UiTooltip>
        </div>
      </div>

      <p class="system-agenda__help">
        Each source ranks records for only the active conversation. Review its
        exact destination and data egress before authorizing that route. There
        is no blanket authorization.
      </p>

      <Show when={!props.authorityAvailable || props.operations === undefined}>
        <UiAlert severity="warning" title="Trusted command authority unavailable">
          Open Branespace from a fresh trusted launch URL before changing
          relevance permissions.
        </UiAlert>
      </Show>
      <Show when={props.focus === undefined}>
        <UiAlert severity="info" title="No active conversation">
          Open a conversation to inspect the exact routes that can rank its
          content.
        </UiAlert>
      </Show>
      <Show when={error()}>
        {(message) => (
          <UiAlert severity="error" title="Relevance permission unavailable">
            {message()}
          </UiAlert>
        )}
      </Show>
      <Show when={queryError()}>
        {(message) => (
          <UiAlert severity="error" title="Conversation relevance unavailable">
            {message()}
          </UiAlert>
        )}
      </Show>
      <Show when={maintenanceError()}>
        {(message) => (
          <UiAlert severity="error" title="Host-managed indexing unavailable">
            {message()}
          </UiAlert>
        )}
      </Show>
      <Show when={status()}>
        {(message) => (
          <UiAlert severity="success" role="status">
            {message()}
          </UiAlert>
        )}
      </Show>
      <Show when={queryLoading() || maintenanceLoading()}>
        <UiLoadingIndicator
          class="relevance-permissions__loading"
          label="Reading current relevance routes…"
          variant="linear"
        />
      </Show>

      <Show when={props.focus}>
        {(focus) => (
          <p class="relevance-permissions__focus">
            Current conversation <code>{focus().sessionId}</code>
            <Show when={focus().turnId}>
              {(turnId) => <> · turn <code>{turnId()}</code></>}
            </Show>
          </p>
        )}
      </Show>

      <Show
        when={!queryLoading() && routes().length > 0}
        fallback={
          <Show
            when={
              !queryLoading() &&
              queryError() === undefined &&
              props.operations !== undefined &&
              props.focus !== undefined
            }
          >
            <p class="relevance-permissions__empty">
              No activated source exposes a relevance route for this
              conversation.
            </p>
          </Show>
        }
      >
        <div class="relevance-permissions__routes">
          <For each={routes()}>
            {(route) => (
              <RelevanceRouteCard
                route={route}
                moduleName={props.moduleName?.(route.sourcePluginId)}
                busy={busySourcePluginId() !== undefined}
                pending={
                  pendingAction()?.kind === "query" &&
                  pendingAction()?.sourcePluginId === route.sourcePluginId
                    ? pendingAction()
                    : undefined
                }
                onReview={(action) => reviewRouteAction(route, action)}
                onCancel={() => setPendingAction(undefined)}
                onConfirm={() => void confirmRouteAction(route)}
              />
            )}
          </For>
        </div>
      </Show>

      <div class="system-agenda__subheading">
        <div>
          <h3>Host-managed semantic indexing</h3>
          <p>
            This separate permission lets Core read the selected source corpus
            and send its declared semantic material to the exact embedding
            recipient shown below. Model access alone does not authorize indexing.
          </p>
        </div>
        <strong>{maintenanceRoutes().length}</strong>
      </div>
      <Show
        when={!maintenanceLoading() && maintenanceRoutes().length > 0}
        fallback={
          <Show
            when={
              !maintenanceLoading() &&
              maintenanceError() === undefined &&
              props.operations !== undefined
            }
          >
            <p class="relevance-permissions__empty">
              No current Core-local source can request semantic indexing authority.
            </p>
          </Show>
        }
      >
        <div class="relevance-permissions__routes">
          <For each={maintenanceRoutes()}>
            {(route) => (
              <MaintenanceRouteCard
                route={route}
                moduleName={props.moduleName?.(route.sourcePluginId)}
                busy={busySourcePluginId() !== undefined}
                pending={
                  pendingAction()?.kind === "maintenance" &&
                  pendingAction()?.sourcePluginId === route.sourcePluginId
                    ? pendingAction()
                    : undefined
                }
                onReview={(action) => reviewMaintenanceAction(route, action)}
                onCancel={() => setPendingAction(undefined)}
                onConfirm={() => void confirmMaintenanceAction(route)}
              />
            )}
          </For>
        </div>
      </Show>
    </section>
  );
}

function RelevanceRouteCard(props: {
  readonly route: RelevanceAuthorizationRoute;
  readonly moduleName?: string;
  readonly busy: boolean;
  readonly pending?: PendingRouteAction;
  readonly onReview: (action: "grant" | "revoke") => void;
  readonly onCancel: () => void;
  readonly onConfirm: () => void;
}) {
  const route = () => props.route;
  return (
    <article
      class="relevance-permission-route"
      data-source-plugin-id={route().sourcePluginId}
      data-state={route().state}
    >
      <header class="relevance-permission-route__header">
        <div>
          <h4>{props.moduleName ?? route().sourcePluginId}</h4>
          <Show when={props.moduleName}>
            <code>{route().sourcePluginId}</code>
          </Show>
        </div>
        <span class="relevance-permission-route__state" data-state={route().state}>
          {routeStateLabel(route().state)}
        </span>
      </header>

      <Show when={route().authorityId !== undefined}>
        <dl class="relevance-permission-route__facts">
          <Fact label="Authority" value={route().authorityId} />
          <Fact label="Mode" value={route().authorityModeId} />
          <Fact label="Route" value={route().routeKind} />
          <Fact label="Disclosure" value={route().disclosureClass} />
          <Fact label="Destination" value={route().destinationId} />
          <Fact label="Data egress" value={route().dataEgressClass} />
          <Fact label="Exact scope" value={route().authorityScopeDigest} />
        </dl>
      </Show>

      <Show when={route().disclosureClass}>
        {(disclosureClass) => (
          <p
            class="relevance-permission-route__disclosure"
            data-disclosure-class={disclosureClass()}
          >
            <strong>{disclosureLabel(disclosureClass())}</strong>
            <span>{disclosureDetail(disclosureClass())}</span>
          </p>
        )}
      </Show>
      <Show when={route().reasonCode}>
        {(reasonCode) => (
          <p class="relevance-permission-route__reason">
            Core reports <code>{reasonCode()}</code>.
          </p>
        )}
      </Show>

      <Show
        when={props.pending}
        fallback={
          <div class="relevance-permission-route__actions">
            <Show when={route().state === "permission_needed"}>
              <button
                class="system-action"
                type="button"
                disabled={props.busy}
                onClick={() => props.onReview("grant")}
              >
                Authorize exact route
              </button>
            </Show>
            <Show when={route().state === "authorized"}>
              <button
                class="system-action system-action--quiet system-action--danger"
                type="button"
                disabled={props.busy}
                onClick={() => props.onReview("revoke")}
              >
                Revoke exact route
              </button>
            </Show>
          </div>
        }
      >
        {(pending) => (
          <div class="relevance-permission-route__confirmation">
            <strong>
              {pending().action === "grant"
                ? "Confirm this exact route"
                : "Confirm revocation"}
            </strong>
            <p>
              {pending().action === "grant"
                ? "Only this source and the scope shown above will be authorized."
                : "Only this source and the scope shown above will be revoked."}
            </p>
            <div class="relevance-permission-route__actions">
              <button
                class={
                  pending().action === "grant"
                    ? "system-action"
                    : "system-action system-action--danger"
                }
                type="button"
                disabled={props.busy}
                onClick={props.onConfirm}
              >
                {pending().action === "grant"
                  ? "Confirm authorization"
                  : "Confirm revocation"}
              </button>
              <button
                class="system-action system-action--quiet"
                type="button"
                disabled={props.busy}
                onClick={props.onCancel}
              >
                Cancel
              </button>
            </div>
          </div>
        )}
      </Show>
    </article>
  );
}

function MaintenanceRouteCard(props: {
  readonly route: RelevanceMaintenanceAuthorizationRoute;
  readonly moduleName?: string;
  readonly busy: boolean;
  readonly pending?: PendingRouteAction;
  readonly onReview: (action: "grant" | "revoke") => void;
  readonly onCancel: () => void;
  readonly onConfirm: () => void;
}) {
  const route = () => props.route;
  return (
    <article
      class="relevance-permission-route"
      data-maintenance-source-plugin-id={route().sourcePluginId}
      data-state={route().state}
    >
      <header class="relevance-permission-route__header">
        <div>
          <h4>{props.moduleName ?? route().sourcePluginId}</h4>
          <Show when={props.moduleName}>
            <code>{route().sourcePluginId}</code>
          </Show>
        </div>
        <span class="relevance-permission-route__state" data-state={route().state}>
          {routeStateLabel(route().state)}
        </span>
      </header>
      <Show when={route().authorityId !== undefined}>
        <dl class="relevance-permission-route__facts">
          <Fact label="Source authority" value={route().authorityId} />
          <Fact label="Authority mode" value={route().authorityModeId} />
          <Fact label="Index destination" value={route().destinationId} />
          <Fact label="Index egress" value={route().dataEgressClass} />
          <Fact label="Embedding recipient" value={route().embeddingRecipientId} />
          <Fact
            label="Embedding egress"
            value={route().embeddingDataEgressClass}
          />
          <Fact label="Embedding target" value={route().embeddingTargetDigest} />
          <Fact label="Embedding binding" value={route().embeddingBindingDigest} />
          <Fact label="Exact scope" value={route().authorityScopeDigest} />
        </dl>
      </Show>
      <Show when={route().reasonCode}>
        {(reasonCode) => (
          <p class="relevance-permission-route__reason">
            Core reports <code>{reasonCode()}</code>.
          </p>
        )}
      </Show>
      <Show
        when={props.pending}
        fallback={
          <div class="relevance-permission-route__actions">
            <Show when={route().state === "permission_needed"}>
              <button
                class="system-action"
                type="button"
                disabled={props.busy}
                onClick={() => props.onReview("grant")}
              >
                Authorize host-managed indexing
              </button>
            </Show>
            <Show when={route().state === "authorized"}>
              <button
                class="system-action system-action--quiet system-action--danger"
                type="button"
                disabled={props.busy}
                onClick={() => props.onReview("revoke")}
              >
                Revoke host-managed indexing
              </button>
            </Show>
          </div>
        }
      >
        {(pending) => (
          <div class="relevance-permission-route__confirmation">
            <strong>
              {pending().action === "grant"
                ? "Confirm host-managed indexing"
                : "Confirm indexing revocation"}
            </strong>
            <p>
              {pending().action === "grant"
                ? "Only this source, provider, embedding target, recipient, and exact scope will be authorized."
                : "Further acquisition, embedding, publication, and query release for this exact scope will be fenced."}
            </p>
            <div class="relevance-permission-route__actions">
              <button
                class={
                  pending().action === "grant"
                    ? "system-action"
                    : "system-action system-action--danger"
                }
                type="button"
                disabled={props.busy}
                onClick={props.onConfirm}
              >
                {pending().action === "grant"
                  ? "Confirm indexing authority"
                  : "Confirm indexing revocation"}
              </button>
              <button
                class="system-action system-action--quiet"
                type="button"
                disabled={props.busy}
                onClick={props.onCancel}
              >
                Cancel
              </button>
            </div>
          </div>
        )}
      </Show>
    </article>
  );
}

function Fact(props: { readonly label: string; readonly value?: string }) {
  return (
    <Show when={props.value}>
      {(value) => (
        <div>
          <dt>{props.label}</dt>
          <dd><code>{value()}</code></dd>
        </div>
      )}
    </Show>
  );
}

function routeStateLabel(state: RelevanceAuthorizationRoute["state"]): string {
  switch (state) {
    case "authorized":
      return "Authorized";
    case "permission_needed":
      return "Permission needed";
    case "not_participating":
      return "Not participating";
    case "not_declared":
      return "Not declared";
    case "unavailable":
      return "Unavailable";
  }
}

function disclosureLabel(
  disclosureClass: NonNullable<RelevanceAuthorizationRoute["disclosureClass"]>,
): string {
  return disclosureClass === "query_content"
    ? "Conversation content leaves for ranking"
    : "A derived query vector leaves for ranking";
}

function disclosureDetail(
  disclosureClass: NonNullable<RelevanceAuthorizationRoute["disclosureClass"]>,
): string {
  return disclosureClass === "query_content"
    ? "This relevance route sends selected conversation material to the destination shown above."
    : "This relevance route sends a derived query vector, not raw conversation content, to the destination shown above.";
}

function RefreshIcon() {
  return (
    <svg viewBox="0 0 20 20" aria-hidden="true">
      <path d="M15.4 6.1A6.2 6.2 0 1 0 16 12" />
      <path d="M15.4 2.8v3.8h-3.8" />
    </svg>
  );
}
