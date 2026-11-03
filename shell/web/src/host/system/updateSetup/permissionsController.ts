import { createMemo, createSignal, onCleanup } from "solid-js";
import { withDeadline } from "../../../composition/lifecycle";
import { UpdatePermissionAuthorizationError, type UpdatePermissionEntry, type UpdatePermissionOperations,
  type UpdatePermissionReview, type UpdateSetupContext } from "../../../contracts/plugins/updateSetup";

type Phase = "idle" | "reviewing" | "review" | "applying" | "complete" | "stopped";
export type PermissionResult = "pending" | "applying" | "authorized" | "already_active" | "rejected" | "unknown";

/** Disposable consent presentation. Existing owners validate and issue every grant. */
export function createUpdatePermissionsController(options: {
  operations(): UpdatePermissionOperations | undefined;
  enabled(): boolean;
  context(signal: AbortSignal): Promise<UpdateSetupContext>;
}) {
  const [opened, setOpened] = createSignal(false);
  const [phase, setPhase] = createSignal<Phase>("idle");
  const [review, setReview] = createSignal<UpdatePermissionReview>();
  const [selected, setSelected] = createSignal<readonly string[]>([]);
  const [results, setResults] = createSignal<Readonly<Record<string, PermissionResult>>>({});
  const [message, setMessage] = createSignal<string>();
  const [stopRequested, setStopRequested] = createSignal(false);
  const eligible = createMemo(() => review()?.entries.filter(row => row.state === "eligible") ?? []);
  const attention = createMemo(() => review()?.entries.filter(row => row.state === "needs_attention") ?? []);
  const readyCount = createMemo(() => review()?.entries.filter(row => row.state === "ready").length ?? 0);
  const completedCount = createMemo(() => Object.values(results()).filter(value => value === "authorized" || value === "already_active").length);
  let generation = 0, expiresAt = 0;
  let request: AbortController | undefined;
  let expiryTimer: ReturnType<typeof setTimeout> | undefined;
  let disposed = false;
  const available = () => !!options.operations() && options.enabled();
  const busy = () => phase() === "reviewing" || phase() === "applying";
  const canAllow = () => available() && phase() === "review" && selected().length > 0;
  function result(ownerKey: string, value: PermissionResult) { setResults(previous => ({ ...previous, [ownerKey]: value })); }
  function clearExpiry() { if (expiryTimer !== undefined) clearTimeout(expiryTimer); expiryTimer = undefined; }

  async function startReview() {
    if (disposed || busy() || !available()) return;
    const operations = options.operations()!, current = ++generation;
    request?.abort(); clearExpiry();
    const active = request = new AbortController(), startedAt = performance.now();
    setOpened(true); setPhase("reviewing"); setReview(undefined); setSelected([]); setResults({}); setMessage(undefined); setStopRequested(false);
    const currentRequest = () => !disposed && generation === current && !active.signal.aborted && available() && operations === options.operations();
    try {
      const context = await options.context(active.signal);
      if (!currentRequest()) return;
      const value = await withDeadline(operations.review({ ...context, signal: active.signal }), 30_000, "Review current permissions");
      if (!currentRequest()) return;
      setReview(value);
      expiresAt = startedAt + value.expiresInSeconds * 1_000;
      if (performance.now() >= expiresAt) { stopExpired(); return; }
      setSelected(value.entries.filter(row => row.state === "eligible" && !row.requirements.some(requirement => requirement.grantStatus === "revoked")).map(row => row.ownerKey));
      setPhase("review");
      expiryTimer = setTimeout(() => {
        if (generation === current && phase() === "review") stopExpired();
      }, expiresAt - performance.now());
    } catch {
      active.abort();
      if (!disposed && generation === current) {
        setPhase("stopped"); setMessage("Permissions could not be reviewed. Check the current setup, then review again. No access was changed by this review.");
      }
    } finally { if (request === active) request = undefined; }
  }
  function stopExpired() {
    setPhase("stopped"); setMessage("This permission review expired. Review the current access again before allowing it.");
  }
  async function allow() {
    if (!canAllow()) return;
    if (performance.now() >= expiresAt) { stopExpired(); return; }
    const value = review()!, operations = options.operations()!, current = generation;
    const queue = eligible().filter(row => selected().includes(row.ownerKey));
    clearExpiry(); setPhase("applying"); setStopRequested(false); setMessage(undefined);
    setResults(Object.fromEntries(queue.map(row => [row.ownerKey, "pending"])));
    for (const entry of queue) {
      if (disposed || generation !== current) return;
      if (stopRequested() || !available() || operations !== options.operations()) break;
      if (performance.now() >= expiresAt) { stopExpired(); return; }
      const active = request = new AbortController();
      result(entry.ownerKey, "applying");
      try {
        const response = await withDeadline(operations.authorize({ reviewId: value.reviewId, ownerKey: entry.ownerKey,
          idempotencyKey: crypto.randomUUID(), signal: active.signal }), 30_000, "Allow reviewed permissions");
        if (disposed || generation !== current) return;
        if (response.ownerKey !== entry.ownerKey) throw new Error("Permission result owner changed.");
        result(entry.ownerKey, response.state);
      } catch (error) {
        active.abort();
        if (disposed || generation !== current) return;
        const rejected = error instanceof UpdatePermissionAuthorizationError && error.disposition === "rejected";
        result(entry.ownerKey, rejected ? "rejected" : "unknown"); setPhase("stopped");
        setMessage(rejected ? "This review changed or expired. Remaining permissions were not changed. Check current setup and review again."
          : "The last permission result could not be confirmed. Remaining permissions were stopped. Check current setup before reviewing again; no request was repeated.");
        return;
      } finally { if (request === active) request = undefined; }
    }
    if (disposed || generation !== current) return;
    const remaining = Object.values(results()).some(value => value === "pending");
    setPhase(remaining ? "stopped" : "complete");
    setMessage(remaining ? "Stopped after the current request. Completed permissions are retained; remaining permissions were not changed."
      : "The selected permissions are current. Check setup for any remaining settings or sign-in steps.");
  }
  function cancelRemaining() { if (phase() === "applying") setStopRequested(true); }
  function close(): boolean {
    if (phase() === "applying") { cancelRemaining(); return false; }
    generation += 1; clearExpiry(); request?.abort(); request = undefined;
    setOpened(false); setPhase("idle"); setReview(undefined); setResults({}); setSelected([]); setMessage(undefined);
    return true;
  }
  function invalidate() {
    if (!opened()) return;
    generation += 1; clearExpiry(); request?.abort(); request = undefined;
    setResults(previous => Object.fromEntries(Object.entries(previous).map(([key, value]) => [key, value === "applying" ? "unknown" : value])));
    setPhase("stopped"); setStopRequested(true);
    setMessage("Branespace access changed. Check current setup, then review permissions again. Completed results are retained; no request will resume automatically.");
  }
  function select(entry: UpdatePermissionEntry, checked: boolean) {
    if (phase() !== "review" || entry.state !== "eligible") return;
    setSelected(previous => checked ? [...new Set([...previous, entry.ownerKey])] : previous.filter(key => key !== entry.ownerKey));
  }
  onCleanup(() => { disposed = true; generation += 1; clearExpiry(); request?.abort(); });
  return { opened, phase, review, eligible, attention, readyCount, selected, results, message, completedCount,
    available, busy, canAllow, stopRequested, startReview, allow, select, close, invalidate, cancelRemaining };
}
export type UpdatePermissionsController = ReturnType<typeof createUpdatePermissionsController>;
