import { batch, createEffect, createMemo, createSignal, onCleanup, untrack, type Accessor } from "solid-js";
import {
  RelevanceAuthorizationMutationError, type RelevanceAuthorizationFocus, type RelevanceAuthorizationOperations,
  type RelevanceAuthorizationRoute, type RelevanceMaintenanceAuthorizationRoute,
} from "../../../contracts/relevance/relevanceAuthorizations";
import type { OnboardingProfileAuthorization } from "./onboardingHelpers";
import { onboardingAccessRows, type OnboardingAccessRow } from "./onboardingAccessRows";

export function createOnboardingPermissionReview(options: {
  active: Accessor<boolean>;
  profileOnly: Accessor<boolean>;
  focus: Accessor<RelevanceAuthorizationFocus | undefined>;
  operations: Accessor<RelevanceAuthorizationOperations | undefined>;
  profile: OnboardingProfileAuthorization;
  changed: () => void;
}) {
  const focus = createMemo(options.focus, undefined, {
    equals: (a, b) => a?.sessionId === b?.sessionId && a?.turnId === b?.turnId,
  });
  const [queries, setQueries] = createSignal<readonly RelevanceAuthorizationRoute[]>();
  const [indexing, setIndexing] = createSignal<readonly RelevanceMaintenanceAuthorizationRoute[]>();
  const [busy, setBusy] = createSignal(false);
  const [commandError, setCommandError] = createSignal<{ key: string; message: string }>();
  const [selection, select] = createSignal<string>();
  let request: AbortController | undefined;

  const rows = createMemo(() => onboardingAccessRows(options.profile.ready(), options.profileOnly() ? [] : queries() ?? [], options.profileOnly() ? [] : indexing() ?? []));
  const firstPending = () => rows().find(item => !item.allowed &&
    (item.kind === "profile" || item.kind === "embedding" || item.route.state === "permission_needed"))
    ?? rows().find(item => !item.allowed);
  const current = () => rows().find(item => item.key === selection()) ?? firstPending();
  const readIssue = () => {
    if (options.profileOnly()) return;
    if (!options.operations()) return "Reconnect this browser to Branespace to review related-item permissions.";
    if (!focus()) return "Open a conversation to check its related-item permissions.";
    const queryRoutes = queries(), indexingRoutes = indexing();
    if (!queryRoutes || !indexingRoutes) return "Branespace could not check all related-item permissions. Refresh permissions to try again.";
    if (!queryRoutes.length || !indexingRoutes.length) return "Core has no conversation or indexing routes available to verify. Check the source plugins in Settings, then refresh permissions.";
  };
  const ready = () => !busy() && !options.profile.busy() && !readIssue() && !commandError() && rows().every(item => item.allowed);

  function cancel() {
    request?.abort();
    request = undefined;
  }
  createEffect(() => {
    const active = options.active(), profileOnly = options.profileOnly();
    const operations = profileOnly ? undefined : options.operations(), conversation = profileOnly ? undefined : focus();
    cancel();
    batch(() => {
      setQueries(undefined); setIndexing(undefined); setCommandError(undefined); select(undefined); setBusy(false);
    });
    if (active && operations) untrack(() => void refresh(operations, conversation));
  });
  onCleanup(cancel);

  async function refresh(operations = options.operations(), conversation = focus()): Promise<boolean> {
    if (!options.active()) return false;
    if (options.profileOnly()) return true;
    if (!operations) return false;
    cancel();
    const controller = request = new AbortController();
    const signal = controller.signal;
    const timeout = window.setTimeout(() => controller.abort(), 8_000);
    setBusy(true);
    try {
      const [query, maintenance] = await Promise.allSettled([
        conversation ? operations.inspectRelevanceAuthorizations({ focus: conversation, signal }).then(result => signal.aborted ? undefined : result.routes) : undefined,
        operations.inspectRelevanceMaintenanceAuthorizations({ signal }).then(result => signal.aborted ? undefined : result.routes),
      ]);
      if (request !== controller) return false;
      batch(() => {
        setQueries(query.status === "fulfilled" ? query.value : undefined);
        setIndexing(maintenance.status === "fulfilled" ? maintenance.value : undefined);
        if (!readIssue()) setCommandError(undefined);
      });
      return !readIssue();
    } finally {
      window.clearTimeout(timeout);
      if (request === controller) setBusy(false);
    }
  }

  async function allow(decision: OnboardingAccessRow): Promise<void> {
    if (busy() || options.profile.busy() || !options.active() || decision !== current() || decision.allowed) return;
    // Pin the visible row while its read or command is in flight.
    select(decision.key);
    if (decision.kind === "profile") {
      await options.profile.authorize();
      if (options.profile.ready()) select(undefined);
      return;
    }
    const operations = options.operations(), conversation = focus();
    if (!operations || commandError()) return;
    const route = decision.route;
    cancel();
    const controller = request = new AbortController();
    const signal = controller.signal;
    const timeout = window.setTimeout(() => controller.abort(), 12_000);
    setBusy(true);
    try {
      const exact = { sourcePluginId: route.sourcePluginId, authorizeExactScope: true, signal } as const;
      if (decision.kind === "query") {
        if (!conversation || route.state !== "permission_needed" || !route.authorityScopeDigest) return;
        const result = await operations.grantRelevanceAuthorization({ ...exact, focus: conversation, authorityScopeDigest: route.authorityScopeDigest });
        if (request !== controller) return;
        if (signal.aborted) throw new Error();
        setQueries(result.routes);
      } else {
        let result;
        if (decision.kind === "embedding") {
          const permission = decision.route.embeddingPermission;
          if (!permission) return;
          result = await operations.grantRelevanceEmbeddingAuthorization({ ...exact, authorityScopeDigest: permission.authorityScopeDigest, embeddingBindingDigest: permission.bindingDigest });
        } else {
          if (decision.prerequisite || route.state !== "permission_needed" || !route.authorityScopeDigest) return;
          result = await operations.grantRelevanceMaintenanceAuthorization({ ...exact, authorityScopeDigest: route.authorityScopeDigest });
        }
        if (request !== controller) return;
        if (signal.aborted) throw new Error();
        setIndexing(result.routes);
        // The command returns the full indexing projection. Its result can
        // also change which conversation routes are available for ranking.
        window.clearTimeout(timeout);
        if (conversation) {
          const check = window.setTimeout(() => controller.abort(), 8_000);
          try {
            const query = await operations.inspectRelevanceAuthorizations({ focus: conversation, signal });
            if (request === controller) setQueries(signal.aborted ? undefined : query.routes);
          } catch {
            if (request === controller) setQueries(undefined);
          } finally { window.clearTimeout(check); }
        }
      }
    } catch (error) {
      if (request === controller) setCommandError({ key: decision.key, message: error instanceof RelevanceAuthorizationMutationError
        ? error.message : "The permission change could not be confirmed. Refresh permissions to check its outcome." });
      return;
    } finally {
      window.clearTimeout(timeout);
      if (request === controller) setBusy(false);
    }
    if (request === controller) { select(undefined); options.changed(); }
  }
  return { rows, current, select, ready, busy, readIssue, commandError, refresh, allow, focus };
}

export type OnboardingPermissionReview = ReturnType<typeof createOnboardingPermissionReview>;
