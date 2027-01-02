import { Button, DialogWindow, Tabs, TextField } from "@brane-uikit";
import {
  For,
  Show,
  createEffect,
  createMemo,
  untrack,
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
import { UiAlert, UiAsyncButton } from "../ui/UiPrimitives";
import { RelevancePermissionDetails } from "./RelevancePermissionDetails";
import { PermissionIconAction, PermissionSharing, PermissionState, permissionKindLabel, type PermissionKind, type PermissionRoute, type PermissionSelection } from "./RelevancePermissionPresentation";

const QUERY_DEADLINE_MS = 8_000;
const MUTATION_DEADLINE_MS = 12_000;

interface PendingRouteAction {
  readonly kind: "query" | "maintenance";
  readonly action: "grant" | "revoke" | "grant_embedding";
  readonly reviewedState: PermissionRoute["route"]["state"];
  readonly sourcePluginId: string;
  readonly authorityScopeDigest: string;
  readonly embeddingBindingDigest?: string;
}

interface MaintenanceDetailRead {
  readonly sourcePluginId: string;
  readonly operations: RelevanceAuthorizationOperations;
  readonly route?: RelevanceMaintenanceAuthorizationRoute;
  readonly loading: boolean;
  readonly current: boolean;
  readonly error?: string;
}

export interface RelevanceRouteNavigationRequest {
  readonly id: string;
  readonly category: PermissionKind;
  readonly sourcePluginId: string;
  readonly focus?: RelevanceAuthorizationFocus;
}

interface SystemRelevancePermissionsPanelProps {
  readonly active: boolean;
  readonly authorityAvailable: boolean;
  readonly operations: RelevanceAuthorizationOperations | undefined;
  readonly focus: RelevanceAuthorizationFocus | undefined;
  readonly routeRequest?: RelevanceRouteNavigationRequest;
  readonly onRouteClose?: () => void;
  readonly categoryRequest?: { readonly id: number; readonly category: PermissionKind };
  readonly moduleName?: (pluginId: string) => string | undefined;
  readonly onAuthorizationChanged?: () => void;
  readonly onReadinessChanged?: (state: { ready: boolean; busy: boolean }) => void;
  readonly onOpenDataAuthority?: () => void;
  readonly onOpenPlugins?: () => void;
  readonly onOpenModuleSettings?: (pluginId: string) => void;
}

export function SystemRelevancePermissionsPanel(
  props: SystemRelevancePermissionsPanelProps,
) {
  // Workspace polling replaces snapshots even when the authorization focus is
  // unchanged. Only a different session or turn requires a new inspection.
  const authorizationFocus = createMemo(() => props.routeRequest ? props.routeRequest.focus : props.focus, undefined, {
    equals: (previous, next) => previous?.sessionId === next?.sessionId
      && previous?.turnId === next?.turnId,
  });
  const [routes, setRoutes] = createSignal<
    readonly RelevanceAuthorizationRoute[]
  >([]);
  const [maintenanceRoutes, setMaintenanceRoutes] = createSignal<
    readonly RelevanceMaintenanceAuthorizationRoute[]
  >([]);
  const [queryLoading, setQueryLoading] = createSignal(false);
  const [maintenanceLoading, setMaintenanceLoading] = createSignal(false);
  const [maintenanceListCurrent, setMaintenanceListCurrent] = createSignal(false);
  const [busySourcePluginId, setBusySourcePluginId] = createSignal<string>();
  const [pendingAction, setPendingAction] =
    createSignal<PendingRouteAction>();
  const [error, setError] = createSignal<string>();
  const [queryError, setQueryError] = createSignal<string>();
  const [maintenanceError, setMaintenanceError] = createSignal<string>();
  const [maintenanceDetail, setMaintenanceDetail] = createSignal<MaintenanceDetailRead>();
  const [status, setStatus] = createSignal<string>();
  const [section, setSection] = createSignal<PermissionKind>(authorizationFocus() ? "query" : "maintenance");
  const [search, setSearch] = createSignal("");
  const [selected, setSelected] = createSignal<PermissionSelection>();
  const [feedbackOwner, setFeedbackOwner] = createSignal<PermissionSelection>();
  const [needsRefresh, setNeedsRefresh] = createSignal(false);
  const canManage = () => props.active && props.authorityAvailable && props.operations !== undefined;
  const loading = () => queryLoading() || maintenanceLoading() || !!currentMaintenanceDetail()?.loading;
  const busy = () => busySourcePluginId() !== undefined;
  const locked = (kind: PermissionKind) => !canManage() || busy() || needsRefresh()
    || (kind === "query" ? queryLoading() || !!queryError() || !authorizationFocus()
      : currentMaintenanceDetail() ? !currentMaintenanceDetail()!.current
        : !maintenanceListCurrent() || maintenanceLoading() || !!maintenanceError());
  createEffect(() => props.onReadinessChanged?.({
    busy: busy() || loading(),
    ready: canManage() && !!authorizationFocus() && !busy() && !loading() && !needsRefresh() &&
      !queryError() && !maintenanceError() && !currentMaintenanceDetail()?.error && !error() &&
      routes().length > 0 && maintenanceListCurrent() && maintenanceRoutes().length > 0 &&
      routes().every(route => ["authorized", "not_declared", "not_participating"].includes(route.state)) &&
      maintenanceRoutes().every(route => route.state === "authorized"),
  }));
  const moduleLabel = (id: string) => props.moduleName?.(id)?.trim() || id;
  const currentRoutes = createMemo<readonly PermissionRoute[]>(() => section() === "query"
    ? routes().map(route => ({ kind: "query", route }))
    : maintenanceRoutes().map(route => ({ kind: "maintenance", route })));
  const visibleRoutes = createMemo(() => currentRoutes().filter(({ route }) =>
    `${moduleLabel(route.sourcePluginId)} ${route.sourcePluginId} ${route.destinationId ?? ""}`.toLowerCase().includes(search().trim().toLowerCase())));
  const [closedRouteRequest, setClosedRouteRequest] = createSignal<string>();
  const requestedRoute = () => props.active && props.routeRequest?.id !== closedRouteRequest() ? props.routeRequest : undefined;
  const selectedIdentity = () => {
    const request = requestedRoute();
    return request ? { kind: request.category, sourcePluginId: request.sourcePluginId } : selected();
  };
  const currentMaintenanceDetail = () => {
    const identity = selectedIdentity(), detail = maintenanceDetail();
    return identity?.kind === "maintenance" && detail?.sourcePluginId === identity.sourcePluginId
      && detail.operations === props.operations ? detail : undefined;
  };
  const detailsLoading = () => selectedIdentity()?.kind === "maintenance"
    ? currentMaintenanceDetail()?.loading ?? maintenanceLoading() : queryLoading();
  const detailsError = () => selectedIdentity()?.kind === "maintenance"
    ? currentMaintenanceDetail() ? currentMaintenanceDetail()!.error : maintenanceError() : queryError();
  createEffect(() => {
    const request = props.routeRequest;
    if (!request) return;
    setSection(request.category); setSearch(""); setSelected(undefined); setPendingAction(undefined);
  });
  const selectedRoute = createMemo<PermissionRoute | undefined>(() => {
    const selection = selectedIdentity();
    if (!selection) return;
    if (selection.kind === "query") {
      const route = routes().find(item => item.sourcePluginId === selection.sourcePluginId);
      return route ? { kind: "query", route } : undefined;
    }
    const detail = currentMaintenanceDetail();
    const route = detail ? detail.route : maintenanceRoutes().find(item => item.sourcePluginId === selection.sourcePluginId);
    return route ? { kind: "maintenance", route } : undefined;
  });
  const dialogOwnsFeedback = () => selectedRoute()?.kind === feedbackOwner()?.kind
    && selectedRoute()?.route.sourcePluginId === feedbackOwner()?.sourcePluginId && feedbackOwner() !== undefined;
  const selectedPending = () => pendingAction()?.kind === selectedRoute()?.kind
    && pendingAction()?.sourcePluginId === selectedRoute()?.route.sourcePluginId ? pendingAction() : undefined;
  function closeDetails() { dismissDetails(true); }
  function leaveDetails() { dismissDetails(false); }
  function dismissDetails(returnToSetup: boolean) {
    if (busy()) return;
    cancelMaintenanceDetail();
    setSelected(undefined); setPendingAction(undefined);
    const request = requestedRoute();
    if (request) { setClosedRouteRequest(request.id); if (returnToSetup) props.onRouteClose?.(); }
    if (request?.category === "maintenance" && returnToSetup && !props.onRouteClose && canManage() && !maintenanceListCurrent()) {
      void refresh(props.operations, authorizationFocus(), true);
    }
  }
  function changeSection(value: string) { if (!busy()) { setSection(value as PermissionKind); setSearch(""); } }

  let previousCategoryRequest: number | undefined;
  createEffect(() => {
    const request = props.categoryRequest;
    if (props.routeRequest || !props.active || busy() || !request || request.id === previousCategoryRequest) return;
    previousCategoryRequest = request.id;
    setSection(request.category);
    setSearch("");
    setSelected(undefined);
    setPendingAction(undefined);
  });

  createEffect(() => {
    if (selected()?.kind === "query" && !selectedRoute()) {
      setSelected(undefined);
      setPendingAction(undefined);
    }
  });

  let querySequence = 0;
  let maintenanceSequence = 0;
  let mutationSequence = 0;
  let queryController: AbortController | undefined;
  let maintenanceController: AbortController | undefined;
  let mutationController: AbortController | undefined;
  let detailSequence = 0;
  let detailController: AbortController | undefined;
  let previousFocusKey = "";
  let previousOperations: RelevanceAuthorizationOperations | undefined;

  createEffect(() => {
    const focus = authorizationFocus();
    const focusKey = `${props.routeRequest?.id ?? ""}/${focus?.sessionId ?? ""}/${focus?.turnId ?? ""}`;
    const operations = props.operations;
    const active = props.active;

    if (operations !== previousOperations) {
      maintenanceSequence += 1;
      maintenanceController?.abort(); maintenanceController = undefined;
      setMaintenanceLoading(false); setMaintenanceListCurrent(false);
      setMaintenanceRoutes([]); setMaintenanceError(undefined);
    }
    if (focusKey !== previousFocusKey || operations !== previousOperations) {
      cancelMaintenanceDetail();
      previousFocusKey = focusKey;
      previousOperations = operations;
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
      setSelected(undefined);
      setFeedbackOwner(undefined);
      setNeedsRefresh(false);
      setError(undefined);
      setQueryError(undefined);
      setStatus(undefined);
    }

    if (!props.authorityAvailable || operations === undefined) {
      cancelMaintenanceDetail();
      querySequence += 1;
      maintenanceSequence += 1;
      mutationSequence += 1;
      queryController?.abort(); maintenanceController?.abort(); mutationController?.abort();
      queryController = undefined; maintenanceController = undefined; mutationController = undefined;
      setRoutes([]); setMaintenanceRoutes([]);
      setMaintenanceListCurrent(false);
      setQueryLoading(false); setMaintenanceLoading(false); setBusySourcePluginId(undefined);
      setPendingAction(undefined); setSelected(undefined); setFeedbackOwner(undefined);
      setError(undefined); setStatus(undefined); setQueryError(undefined); setMaintenanceError(undefined);
      setNeedsRefresh(false);
      return;
    }
    if (!active) {
      cancelMaintenanceDetail();
      querySequence += 1;
      maintenanceSequence += 1;
      queryController?.abort();
      maintenanceController?.abort();
      queryController = undefined;
      maintenanceController = undefined;
      setQueryLoading(false);
      setMaintenanceLoading(false);
      setMaintenanceListCurrent(false);
      setSelected(undefined); setPendingAction(undefined);
      return;
    }
    untrack(() => {
      const request = requestedRoute();
      if (request?.category === "maintenance") void refreshMaintenanceDetail(operations, request.sourcePluginId);
      else void refresh(operations, focus);
    });
  });

  onCleanup(() => {
    cancelMaintenanceDetail();
    querySequence += 1;
    maintenanceSequence += 1;
    mutationSequence += 1;
    queryController?.abort();
    maintenanceController?.abort();
    mutationController?.abort();
  });

  async function refresh(
    operations = props.operations,
    focus = authorizationFocus(),
    preserveMutationFeedback = false,
  ): Promise<boolean> {
    if (operations === undefined || !canManage()) return false;
    cancelMaintenanceDetail();
    setPendingAction(undefined);
    if (!preserveMutationFeedback) {
      setError(undefined);
      setStatus(undefined);
    }
    const [queryCurrent, maintenanceCurrent] = await Promise.all([
      focus === undefined
        ? Promise.resolve(true)
        : refreshQuery(operations, focus),
      refreshMaintenance(operations),
    ]);
    if (queryCurrent && maintenanceCurrent) setNeedsRefresh(false);
    return queryCurrent && maintenanceCurrent;
  }

  async function refreshQuery(
    operations: RelevanceAuthorizationOperations,
    focus: RelevanceAuthorizationFocus,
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
      // Keep the inspected item open. A failed read is not evidence that the
      // route disappeared; queryError/needsRefresh fence its former actions.
      setQueryError("Branespace could not load permissions for this conversation. Refresh permissions to try again. Indexing permissions can still be managed separately.");
      return false;
    } finally {
      window.clearTimeout(timeout);
      if (queryController === controller) queryController = undefined;
      if (sequence === querySequence) setQueryLoading(false);
    }
  }

  async function refreshMaintenance(
    operations: RelevanceAuthorizationOperations,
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
    setMaintenanceListCurrent(false);
    setMaintenanceError(undefined);
    try {
      const inspection =
        await operations.inspectRelevanceMaintenanceAuthorizations({
          signal: controller.signal,
        });
      if (sequence !== maintenanceSequence) return false;
      const detail = currentMaintenanceDetail();
      setMaintenanceRoutes(detail?.current
        ? replaceMaintenanceSource(inspection.routes, detail.sourcePluginId, detail.route) : inspection.routes);
      setMaintenanceListCurrent(true);
      return true;
    } catch {
      if (sequence !== maintenanceSequence) return false;
      setMaintenanceError("Branespace could not load indexing permissions. Refresh permissions to try again. Conversation permissions can still be managed separately.");
      return false;
    } finally {
      window.clearTimeout(timeout);
      if (maintenanceController === controller) maintenanceController = undefined;
      if (sequence === maintenanceSequence) setMaintenanceLoading(false);
    }
  }

  function replaceMaintenanceSource(
    routes: readonly RelevanceMaintenanceAuthorizationRoute[], sourcePluginId: string,
    route: RelevanceMaintenanceAuthorizationRoute | undefined,
  ) {
    return [...routes.filter(item => item.sourcePluginId !== sourcePluginId), ...(route ? [route] : [])]
      .sort((a, b) => a.sourcePluginId.localeCompare(b.sourcePluginId));
  }

  function cancelMaintenanceDetail() {
    detailSequence += 1;
    detailController?.abort();
    detailController = undefined;
    setMaintenanceDetail(undefined);
  }

  async function refreshMaintenanceDetail(operations: RelevanceAuthorizationOperations, sourcePluginId: string): Promise<boolean> {
    if (!canManage()) return false;
    const previous = currentMaintenanceDetail()?.route ?? maintenanceRoutes().find(route => route.sourcePluginId === sourcePluginId);
    const sequence = ++detailSequence;
    detailController?.abort();
    const controller = detailController = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), QUERY_DEADLINE_MS);
    setMaintenanceDetail({ sourcePluginId, operations, route: previous, loading: true, current: false });
    const isCurrent = () => sequence === detailSequence && canManage() && operations === props.operations
      && selectedIdentity()?.kind === "maintenance" && selectedIdentity()?.sourcePluginId === sourcePluginId;
    try {
      const inspection = await operations.inspectRelevanceMaintenanceAuthorizations({ sourcePluginId, signal: controller.signal });
      if (!isCurrent()) return false;
      if (controller.signal.aborted) throw new Error("Permission inspection timed out.");
      if (inspection.routes.some(route => route.sourcePluginId !== sourcePluginId) || inspection.routes.length > 1) {
        throw new TypeError("The selected permission source changed.");
      }
      const route = inspection.routes[0];
      setMaintenanceRoutes(previous => replaceMaintenanceSource(previous, sourcePluginId, route));
      setMaintenanceDetail({ sourcePluginId, operations, route, loading: false, current: true });
      // A read of this exact owner can settle its prior uncertain permission
      // presentation; it cannot settle another owner's error or the full list.
      if (feedbackOwner()?.kind === "maintenance" && feedbackOwner()?.sourcePluginId === sourcePluginId) setNeedsRefresh(false);
      return true;
    } catch {
      if (!isCurrent()) return false;
      setMaintenanceDetail({ sourcePluginId, operations, route: previous, loading: false, current: false,
        error: controller.signal.aborted
          ? "This indexing permission check timed out. Refresh this dialog to try again."
          : "Branespace could not load this module’s indexing permission. Refresh this dialog to try again." });
      return false;
    } finally {
      window.clearTimeout(timeout);
      if (detailController === controller) detailController = undefined;
    }
  }

  async function refreshDetails() {
    const identity = selectedIdentity(), operations = props.operations;
    if (identity?.kind !== "maintenance" || !operations) return refresh();
    setPendingAction(undefined);
    if (!feedbackOwner() || (feedbackOwner()?.kind === "maintenance" && feedbackOwner()?.sourcePluginId === identity.sourcePluginId)) {
      setError(undefined); setStatus(undefined);
    }
    return refreshMaintenanceDetail(operations, identity.sourcePluginId);
  }

  function reviewRouteAction(
    route: RelevanceAuthorizationRoute,
    action: "grant" | "revoke",
  ): void {
    const digest = route.authorityScopeDigest;
    if (
      digest === undefined ||
      locked("query") ||
      (action === "grant" && route.state !== "permission_needed") ||
      (action === "revoke" && route.state !== "authorized" && route.state !== "permission_needed")
    ) {
      return;
    }
    setPendingAction({
      kind: "query",
      action,
      reviewedState: route.state,
      sourcePluginId: route.sourcePluginId,
      authorityScopeDigest: digest,
    });
    setError(undefined);
    setStatus(undefined);
  }

  function reviewMaintenanceAction(
    route: RelevanceMaintenanceAuthorizationRoute,
    action: "grant" | "revoke" | "grant_embedding",
  ): void {
    const digest = action === "grant_embedding" ? route.embeddingPermission?.authorityScopeDigest : route.authorityScopeDigest;
    if (
      digest === undefined ||
      locked("maintenance") ||
      (action === "grant" && route.state !== "permission_needed") ||
      (action === "revoke" && route.state !== "authorized" && route.state !== "permission_needed")
    ) {
      return;
    }
    setPendingAction({
      kind: "maintenance",
      action,
      reviewedState: route.state,
      sourcePluginId: route.sourcePluginId,
      authorityScopeDigest: digest,
      embeddingBindingDigest: action === "grant_embedding" ? route.embeddingPermission?.bindingDigest : undefined,
    });
    setError(undefined);
    setStatus(undefined);
  }

  async function confirmRouteAction(
    route: RelevanceAuthorizationRoute,
  ): Promise<void> {
    const operations = props.operations;
    const focus = authorizationFocus();
    const pending = pendingAction();
    if (
      operations === undefined ||
      focus === undefined ||
      pending === undefined ||
      pending.kind !== "query" ||
      pending.action === "grant_embedding" ||
      locked("query") ||
      pending.sourcePluginId !== route.sourcePluginId ||
      pending.authorityScopeDigest !== route.authorityScopeDigest ||
      (pending.action === "grant" && route.state !== "permission_needed") ||
      pending.reviewedState !== route.state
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
    setFeedbackOwner({ kind: pending.kind, sourcePluginId: pending.sourcePluginId });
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
          ? "The exact relevance route is authorized until revoked or its binding changes."
          : pending.reviewedState === "permission_needed"
            ? "The reviewed route had no active permission at the last check. Review the current status before authorizing."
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
      setNeedsRefresh(mutationError.outcome !== "refused");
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
      locked("maintenance") ||
      pending.sourcePluginId !== route.sourcePluginId ||
      pending.authorityScopeDigest !== (pending.action === "grant_embedding" ? route.embeddingPermission?.authorityScopeDigest : route.authorityScopeDigest) ||
      (pending.action === "grant_embedding" && (!pending.embeddingBindingDigest || pending.embeddingBindingDigest !== route.embeddingPermission?.bindingDigest)) ||
      (pending.action === "grant" && route.state !== "permission_needed") ||
      pending.reviewedState !== route.state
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
    setFeedbackOwner({ kind: pending.kind, sourcePluginId: pending.sourcePluginId });
    setError(undefined);
    setStatus(undefined);
    try {
      const inspection = pending.action === "grant_embedding"
        ? await operations.grantRelevanceEmbeddingAuthorization({
            sourcePluginId: pending.sourcePluginId,
            authorityScopeDigest: pending.authorityScopeDigest,
            embeddingBindingDigest: pending.embeddingBindingDigest!,
            authorizeExactScope: true,
            signal: controller.signal,
          })
        : pending.action === "grant"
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
      setMaintenanceError(undefined);
      setMaintenanceListCurrent(true);
      cancelMaintenanceDetail();
      setPendingAction(undefined);
      setStatus(
        pending.action === "grant_embedding"
          ? "Embedding model access is authorized. Review and authorize semantic indexing separately."
          : pending.action === "grant"
          ? "Host-managed semantic indexing is authorized for this exact scope."
          : pending.reviewedState === "permission_needed"
            ? "The reviewed indexing scope had no active permission at the last check. Review the current status before authorizing."
            : "Host-managed semantic indexing authority was revoked and release is fenced.",
      );
      try {
        props.onAuthorizationChanged?.();
      } catch {
        // Presentation listeners cannot change a confirmed Core outcome.
      }
      const focus = authorizationFocus();
      await Promise.all([
        focus === undefined ? Promise.resolve(true) : refreshQuery(operations, focus),
        refreshMaintenanceDetail(operations, pending.sourcePluginId),
      ]);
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
      setNeedsRefresh(mutationError.outcome !== "refused");
    } finally {
      window.clearTimeout(timeout);
      if (mutationController === controller) mutationController = undefined;
      if (sequence === mutationSequence) setBusySourcePluginId(undefined);
    }
  }

  return <section class="relevance-permissions system-agenda" aria-label="Relevance permissions">
    <Tabs class="br-tabs relevance-permissions__tabs" value={section()} onChange={changeSection}>
      <Tabs.List class="br-tab-list" aria-label="Permission categories">
        <Tabs.Trigger class="br-tab" value="query" disabled={busy()}>Conversation relevance</Tabs.Trigger>
        <Tabs.Trigger class="br-tab" value="maintenance" disabled={busy()}>Semantic indexing</Tabs.Trigger>
        <Tabs.Indicator class="br-tab-indicator" />
      </Tabs.List>
      <div class="system-agenda__toolbar">
        <TextField class="br-field relevance-permissions__search" value={search()} onChange={setSearch}>
          <TextField.Input class="br-input" type="search" aria-label="Search permissions" placeholder="Find a module or destination…" />
        </TextField>
        <div class="system-agenda__toolbar-actions">
          <PermissionIconAction label="About these permissions" icon="info" tooltip={section() === "query"
            ? "Each source ranks records for the active conversation. Review its exact destination and the data it receives before authorizing that route. Permissions are granted individually."
            : "Semantic indexing reads the selected source corpus and sends declared material to its embedding provider. It has a separate permission from conversation ranking and model access."} />
          <PermissionIconAction label="Refresh relevance permissions" icon="reset" tooltip="Reload conversation and indexing permissions"
            busy={loading()} disabled={!canManage() || loading() || busy()} onClick={() => void refresh()} />
        </div>
      </div>
      <Show when={!canManage()}><UiAlert severity="warning" title="Browser access unavailable">Reconnect this browser to Branespace before changing permissions.</UiAlert></Show>
      <Show when={!dialogOwnsFeedback() && error()}>{message => <UiAlert severity="error" title="Permission change needs attention">{message()}</UiAlert>}</Show>
      <Show when={!dialogOwnsFeedback() && feedbackOwner()?.kind === section() && status()}>{message => <UiAlert severity="success" role="status">{message()}</UiAlert>}</Show>
      <For each={["query", "maintenance"] as const}>{kind =>
        <Tabs.Content class="relevance-permissions__panel" value={kind}>
          <Show when={kind === "query" ? queryError() : maintenanceError()}>{message =>
            <UiAlert severity="error" title={kind === "query" ? "Conversation relevance unavailable" : "Semantic indexing unavailable"}>{message()}</UiAlert>
          }</Show>
          <Show when={visibleRoutes().length > 0} fallback={<Show when={canManage() && !(kind === "query" ? queryLoading() || queryError() : maintenanceLoading() || maintenanceError())}>
            <p class="system-empty">{search().trim() ? "No permission routes match your search."
              : kind === "query" && !authorizationFocus() ? "No active conversation. Open a conversation to review the sources that can rank its content."
              : kind === "query" ? "No activated source exposes a relevance route for this conversation."
              : "No local source currently offers semantic indexing."}</p>
          </Show>}>
            <div class="system-inventory__scroll" tabIndex={0}>
              <table class="system-inventory__table relevance-permissions__table" aria-label={`${permissionKindLabel(kind)} permissions`} aria-busy={kind === "query" ? queryLoading() : maintenanceLoading()}>
                <thead><tr><th scope="col">Module</th><th scope="col">Data sharing</th><th scope="col">Status</th><th scope="col" class="relevance-permissions__actions-heading">Actions</th></tr></thead>
                <tbody><For each={visibleRoutes()}>{selection => <tr data-source-plugin-id={selection.route.sourcePluginId} data-state={selection.route.state}>
                  <td>{moduleLabel(selection.route.sourcePluginId)}</td>
                  <td><PermissionSharing selection={selection} /></td>
                  <td><PermissionState state={selection.route.state} embeddingNeeded={selection.kind === "maintenance" && !!selection.route.embeddingPermission}
                    settingsReviewNeeded={selection.kind === "maintenance" && !!selection.route.settingsReview} /></td>
                  <td><div class="relevance-permissions__row-actions"><PermissionIconAction label="Review permission" tooltip={`Review ${moduleLabel(selection.route.sourcePluginId)} ${permissionKindLabel(kind).toLowerCase()} permission`}
                    icon="edit" primary disabled={!canManage() || busy()} onClick={() => { cancelMaintenanceDetail(); setSelected({ kind, sourcePluginId: selection.route.sourcePluginId }); setPendingAction(undefined); }} /></div></td>
                </tr>}</For></tbody>
              </table>
            </div>
          </Show>
          <Show when={canManage() && !(kind === "query" ? queryError() || queryLoading() : maintenanceError() || maintenanceLoading())}>
            <p class="relevance-permissions__count">Permission routes: <strong>{visibleRoutes().length}</strong><Show when={visibleRoutes().length !== currentRoutes().length}> of {currentRoutes().length}</Show></p>
          </Show>
        </Tabs.Content>
      }</For>
    </Tabs>
    <Show when={selectedIdentity() && !selectedRoute()}>
      <DialogWindow title="Review permission" size="medium" closeLabel="Close permission details" onClose={closeDetails}
        footer={<Button variant="secondary" onClick={closeDetails}>{requestedRoute() ? "Back to setup" : "Close"}</Button>}>
        <Show when={detailsLoading()} fallback={<UiAlert severity="warning" title="Permission route unavailable">
          {!canManage() ? "Reconnect to review this permission."
            : selectedIdentity()?.kind === "query" && !authorizationFocus() ? "This conversation is unavailable. Return to setup to inspect its current permissions."
            : detailsError() ?? "The selected module’s permission route could not be read. Return to setup or refresh permissions to try again."}
        </UiAlert>}><p role="status">Reading permissions…</p></Show>
        <Button variant="secondary" disabled={!canManage() || detailsLoading()} onClick={() => void refreshDetails()}>Refresh permissions</Button>
      </DialogWindow>
    </Show>
    <Show when={selectedRoute()}>{selection => <DialogWindow title={`${moduleLabel(selection().route.sourcePluginId)} permission`}
      size="medium" closeLabel="Close permission details" closeDisabled={busy()} onClose={closeDetails}
      headerActions={<PermissionIconAction label="Refresh permission details" icon="reset" tooltip="Reload permissions before reviewing this exact scope"
        busy={detailsLoading()} disabled={!canManage() || detailsLoading() || busy()} onClick={() => void refreshDetails()} />}
      footer={<Show when={requestedRoute() || (dialogOwnsFeedback() && (error() || status())) || selectedPending()
        || (selection().kind === "maintenance" && (selection().route as RelevanceMaintenanceAuthorizationRoute).embeddingPermission)
        || selection().route.state === "permission_needed" || selection().route.state === "authorized"
        || (selection().route.state === "unavailable" && (props.onOpenDataAuthority || props.onOpenPlugins || props.onOpenModuleSettings))}>
        <div class="relevance-permission-footer">
        <Show when={dialogOwnsFeedback() && error()}>{message => <UiAlert severity="error" title="Permission change needs attention">{message()}</UiAlert>}</Show>
        <Show when={dialogOwnsFeedback() && status()}>{message => <UiAlert severity="success" role="status">{message()}</UiAlert>}</Show>
        <Show when={selectedPending()}>{pending => <UiAlert severity="warning" title={pending().action !== "revoke" ? "Confirm this exact permission" : "Confirm revocation"}>
          {pending().action === "grant_embedding"
            ? `Allow the displayed relevance module to send ${(selection().route as RelevanceMaintenanceAuthorizationRoute).embeddingPermission?.includesImages ? "text and generated image content" : "text"} to this exact embedding model and provider. This permission persists until revoked; it does not authorize source indexing or conversation searches.`
            : pending().action === "revoke" && pending().reviewedState === "permission_needed"
            ? "Revoke any saved permission for this exact scope, including a newer approval. This affects every use of this scope."
            : pending().kind === "query"
            ? `Only this source and the scope shown above will be ${pending().action === "grant" ? "authorized" : "revoked"}.`
            : pending().action === "grant" ? "Only this source, provider, embedding target, recipient, and exact scope will be authorized."
            : "Further acquisition, embedding, publication, and query release for this exact scope will be fenced."}
        </UiAlert>}</Show>
        <div class="relevance-permission-actions">
          <Show when={requestedRoute()}><Button variant="secondary" disabled={busy()} onClick={closeDetails}>Back to setup</Button></Show>
          <Show when={props.onOpenModuleSettings && selection().kind === "maintenance" && (selection().route as RelevanceMaintenanceAuthorizationRoute).settingsReview}>{review =>
            <Button variant="primary" disabled={busy()} onClick={() => { const pluginId = review().pluginId; leaveDetails(); props.onOpenModuleSettings?.(pluginId); }}>Open module settings</Button>
          }</Show>
          <Show when={selection().route.state === "unavailable" && !(selection().kind === "maintenance" && ((selection().route as RelevanceMaintenanceAuthorizationRoute).embeddingPermission || (props.onOpenModuleSettings && (selection().route as RelevanceMaintenanceAuthorizationRoute).settingsReview)))}>
            <Show when={props.onOpenDataAuthority}><Button variant="secondary" disabled={busy()} onClick={() => { leaveDetails(); props.onOpenDataAuthority?.(); }}>Data locations</Button></Show>
            <Show when={props.onOpenPlugins}><Button variant="secondary" disabled={busy()} onClick={() => { leaveDetails(); props.onOpenPlugins?.(); }}>Plugins Manager</Button></Show>
          </Show>
          <Show when={selectedPending()} fallback={<>
            <Show when={selection().kind === "maintenance" ? (selection().route as RelevanceMaintenanceAuthorizationRoute).embeddingPermission : undefined}>
              <Button variant="primary" disabled={locked("maintenance")} onClick={() => reviewMaintenanceAction(selection().route as RelevanceMaintenanceAuthorizationRoute, "grant_embedding")}>Authorize embedding model</Button>
            </Show>
            <Show when={selection().kind === "query" && selection().route.state === "authorized"
              && maintenanceRoutes().some(route => route.sourcePluginId === selection().route.sourcePluginId && route.state !== "authorized")}>
              <Button variant="primary" disabled={busy()} onClick={() => { leaveDetails(); changeSection("maintenance"); }}>Review semantic indexing</Button>
            </Show>
            <Show when={selection().route.state === "permission_needed" || selection().route.state === "authorized"}>
              <Button variant={selection().route.state === "authorized" ? "quiet" : "primary"} class={selection().route.state === "authorized" ? "relevance-permission-action--danger" : undefined}
                disabled={locked(selection().kind) || !selection().route.authorityScopeDigest}
                onClick={() => { const item = selection(); const action = item.route.state === "authorized" ? "revoke" : "grant";
                  if (item.kind === "query") reviewRouteAction(item.route, action); else reviewMaintenanceAction(item.route, action); }}>
                {selection().kind === "query" ? selection().route.state === "authorized" ? "Revoke exact route" : "Authorize exact route"
                  : selection().route.state === "authorized" ? "Revoke host-managed indexing" : "Authorize host-managed indexing"}
              </Button>
            </Show>
          </>}>{pending => <>
            <Button variant="secondary" disabled={busy()} onClick={() => setPendingAction(undefined)}>Cancel</Button>
            <UiAsyncButton variant={pending().action !== "revoke" ? "primary" : "quiet"}
              class={`system-action${pending().action === "revoke" ? " relevance-permission-action--danger" : ""}`} disabled={locked(selection().kind)}
              onClick={() => { const item = selection(); return item.kind === "query" ? confirmRouteAction(item.route) : confirmMaintenanceAction(item.route); }}>
              {pending().action === "grant_embedding" ? "Confirm model access" : pending().kind === "query" ? pending().action === "grant" ? "Confirm authorization" : "Confirm revocation"
                : pending().action === "grant" ? "Confirm indexing authority" : "Confirm indexing revocation"}
            </UiAsyncButton>
          </>}</Show>
        </div>
      </div></Show>}>
      <Show when={detailsError()}>{message =>
        <UiAlert severity="error" title="Permission details could not be refreshed">
          {message()} Previously loaded details remain visible. Refresh this dialog before making another permission change.
        </UiAlert>
      }</Show>
      <RelevancePermissionDetails selection={selection()} moduleName={moduleLabel(selection().route.sourcePluginId)}
        settingsModuleName={selection().kind === "maintenance" && (selection().route as RelevanceMaintenanceAuthorizationRoute).settingsReview
          ? moduleLabel((selection().route as RelevanceMaintenanceAuthorizationRoute).settingsReview!.pluginId) : undefined}
        focus={authorizationFocus()} reviewing={selectedPending() !== undefined} reviewDisabled={locked(selection().kind)}
        onReviewSaved={() => {
          const item = selection();
          if (item.route.state !== "permission_needed") return;
          if (item.kind === "query") reviewRouteAction(item.route, "revoke");
          else reviewMaintenanceAction(item.route, "revoke");
        }} />
    </DialogWindow>}</Show>
  </section>;
}
