import { createEffect, createSignal, on, onCleanup } from "solid-js";
import {
  FunctionToolGrantMutationError,
  FunctionToolCatalogReadinessError,
  FunctionToolProfileToolsChangedError,
  type FunctionToolGrantOperations,
  type FunctionToolGrantRequirement,
  type FunctionToolGrantReview,
} from "../../contracts/functionTools/functionToolGrants";
import type {
  AgenticRunDefaultsSnapshot,
  AgenticRunDefaultsSource,
} from "../../contracts/agents/agenticRunDefaults";
import type { FunctionToolProfile } from "../../contracts/functionTools/functionTools";
import { functionToolGrantReviewMatchesProfile } from "../../presenter/functionToolGrantReview";

const UNKNOWN =
  "The permission change could not be confirmed. Review current permissions before taking another action; the command has not been retried.";
const CHANGED =
  "The permissions or saved Run settings changed. Review the current permissions below, then choose Allow again.";

export function createFunctionToolGrantController(props: {
  readonly profile: FunctionToolProfile;
  readonly operations: FunctionToolGrantOperations | undefined;
  readonly onBusyChange?: (busy: boolean) => void;
  readonly runDefaults?: AgenticRunDefaultsSource;
}) {
  const [defaults, setDefaults] = createSignal(props.runDefaults?.getSnapshot());
  const [review, setReview] = createSignal<FunctionToolGrantReview>();
  const [expired, setExpired] = createSignal(false);
  const [reading, setReading] = createSignal(false);
  const [checkingDefaults, setCheckingDefaults] = createSignal(false);
  const [checkingTools, setCheckingTools] = createSignal(false);
  const [toolsChanged, setToolsChanged] = createSignal(false);
  const [mutating, setMutating] = createSignal(false);
  const [notice, setNotice] = createSignal<{
    severity: "warning" | "info";
    text: string;
  }>();
  let generation = 0;
  let request: AbortController | undefined;
  let settingsRequest: AbortController | undefined;
  let expiryTimer: number | undefined;
  let expiresAt = 0;
  let reviewedDefaults: string | undefined;
  let uncertain = false;
  let postingRequest: AbortController | undefined;

  const allowance = () => defaults()?.defaults.computerAllowance;
  const lifetime = () => defaults()?.defaults.delegationLifetimeSeconds;
  const validPolicy = () => validDefaults(defaults());

  function clearReview() {
    window.clearTimeout(expiryTimer);
    expiryTimer = undefined;
    expiresAt = 0;
    reviewedDefaults = undefined;
    setReview(undefined);
    setExpired(false);
  }
  function setBusy(value: boolean) {
    setMutating(value);
    props.onBusyChange?.(value);
  }
  function invalidate() {
    generation += 1;
    if (request && postingRequest === request) uncertain = true;
    request?.abort();
    request = undefined;
    settingsRequest = undefined;
    clearReview();
    setReading(false);
    setCheckingDefaults(false);
    setCheckingTools(false);
    setToolsChanged(false);
    setBusy(false);
    setNotice(uncertain ? { severity: "warning", text: UNKNOWN } : undefined);
  }
  createEffect(on(
    () => [props.operations, props.profile, props.runDefaults],
    () => {
      invalidate();
      const source = props.runDefaults;
      setDefaults(source?.getSnapshot());
      const subscription = source?.subscribe(() => {
        const next = source.getSnapshot();
        if (defaultsKey(next) === defaultsKey(defaults())) return;
        setDefaults(next);
        // A refresh may publish its own newly read defaults. Its caller must
        // compare them with the displayed consent before issuing any command.
        if (request && settingsRequest === request) clearReview();
        else invalidate();
      });
      onCleanup(() => subscription?.dispose());
    },
  ));
  onCleanup(() => {
    generation += 1;
    request?.abort();
    window.clearTimeout(expiryTimer);
    props.onBusyChange?.(false);
  });

  const writable = () => Boolean(
    props.operations && props.runDefaults && review() && validPolicy() &&
    !reading() && !mutating() && !uncertain,
  );
  const revocable = () => writable() && !expired() && Date.now() < expiresAt;

  function current(expected: number, active: AbortController) {
    return generation === expected && request === active && !active.signal.aborted;
  }
  async function readDefaults(
    source: AgenticRunDefaultsSource,
    expected: number,
    active: AbortController,
  ) {
    setCheckingDefaults(true);
    settingsRequest = active;
    try {
      const result = await source.refresh({ signal: active.signal });
      if (!current(expected, active)) return;
      if (!validDefaults(result) || defaultsKey(source.getSnapshot()) !== defaultsKey(result))
        throw new Error("Saved Run settings are unavailable.");
      setDefaults(result);
      return result;
    } finally {
      if (settingsRequest === active) settingsRequest = undefined;
      if (current(expected, active)) setCheckingDefaults(false);
    }
  }
  async function readReview(
    operations: FunctionToolGrantOperations,
    profile: FunctionToolProfile,
    capturedDefaults: AgenticRunDefaultsSnapshot,
    expected: number,
    active: AbortController,
  ) {
    setCheckingTools(true);
    await operations.refreshFunctionToolCatalogs({
      presetId: profile.presetId,
      expectedRevision: profile.revision,
      signal: active.signal,
    });
    if (!current(expected, active)) return;
    setCheckingTools(false);
    const started = Date.now();
    const result = await operations.inspectFunctionToolGrants({
      presetId: profile.presetId,
      expectedRevision: profile.revision,
      computerAllowance: capturedDefaults.defaults.computerAllowance,
      delegationLifetimeSeconds: capturedDefaults.defaults.delegationLifetimeSeconds,
      signal: active.signal,
    });
    if (!current(expected, active)) return;
    if (!functionToolGrantReviewMatchesProfile(result, profile,
      capturedDefaults.defaults.computerAllowance,
      capturedDefaults.defaults.delegationLifetimeSeconds))
      throw new Error("Profile permission selection changed.");
    window.clearTimeout(expiryTimer);
    expiresAt = started + result.expiresInSeconds * 1000;
    setExpired(Date.now() >= expiresAt);
    expiryTimer = window.setTimeout(() => setExpired(true), Math.max(0, expiresAt - Date.now()));
    reviewedDefaults = defaultsKey(capturedDefaults);
    setReview(result);
    return result;
  }
  function readFailure(error: unknown) {
    clearReview();
    if (error instanceof FunctionToolProfileToolsChangedError) setToolsChanged(true);
    const message = error instanceof FunctionToolProfileToolsChangedError ||
      error instanceof FunctionToolCatalogReadinessError ? error.message
      : "Permissions could not be reviewed. Check the saved Run settings, selected providers and connections, then try reviewing again.";
    setNotice({ severity: "warning", text: uncertain ? `${UNKNOWN} ${message}` : message });
  }

  async function inspect() {
    const operations = props.operations;
    const source = props.runDefaults;
    if (!operations || !source || reading() || mutating()) return;
    const profile = props.profile;
    const expected = ++generation;
    request?.abort();
    const active = (request = new AbortController());
    clearReview();
    setReading(true);
    if (!uncertain) setNotice(undefined);
    try {
      const saved = await readDefaults(source, expected, active);
      if (!saved || !current(expected, active)) return;
      const result = await readReview(operations, profile, saved, expected, active);
      if (!result || !current(expected, active)) return;
      uncertain = false;
      setToolsChanged(false);
      setNotice(undefined);
    } catch (error) {
      if (current(expected, active)) readFailure(error);
    } finally {
      if (request === active) {
        request = undefined;
        setReading(false);
        setCheckingDefaults(false);
        setCheckingTools(false);
      }
    }
  }

  async function change(requirement?: FunctionToolGrantRequirement) {
    const operations = props.operations;
    const source = props.runDefaults;
    const captured = review();
    const capturedDefaults = reviewedDefaults;
    if (!operations || !source || !captured || !writable()) return;
    if (requirement && (!revocable() || !captured.requirements.includes(requirement) ||
      requirement.grantStatus !== "active" || requirement.grantRevision === null)) return;
    const profile = props.profile;
    const expected = ++generation;
    const active = (request = new AbortController());
    let timeout: number | undefined;
    let attempted = false;
    setBusy(true);
    setNotice(undefined);
    try {
      let selected = captured;
      if (!requirement) {
        setReading(true);
        const saved = await readDefaults(source, expected, active);
        if (!saved || !current(expected, active)) return;
        const changedDefaults = capturedDefaults !== defaultsKey(saved);
        const fresh = await readReview(operations, profile, saved, expected, active);
        if (!fresh || !current(expected, active)) return;
        selected = fresh;
        if (selected.requirements.every((item) => item.grantStatus === "active")) {
          setNotice({ severity: "info", text: "These permissions are already allowed." });
          return;
        }
        if (changedDefaults || consentTarget(captured) !== consentTarget(selected)) {
          setNotice({ severity: "warning", text: CHANGED });
          return;
        }
        if (Date.now() >= expiresAt) {
          setExpired(true);
          setNotice({ severity: "warning", text: "The current permission check took too long. Choose Allow again to check it afresh." });
          return;
        }
        setReading(false);
      }
      if (!current(expected, active)) return;
      postingRequest = active;
      attempted = true;
      // Authorize repeats the same three preparations as the measured 17s
      // review, plus grant writes. Waiting for its receipt extends no Core TTL.
      const receiptWaitMs = requirement ? 15_000 : 60_000;
      timeout = window.setTimeout(() => active.abort(), receiptWaitMs);
      const common = {
        presetId: selected.presetId,
        expectedPresetRevision: selected.presetRevision,
        idempotencyKey: crypto.randomUUID(),
        signal: active.signal,
      };
      if (requirement)
        await operations.revokeFunctionToolGrant({ ...common,
          requirementId: requirement.requirementId,
          expectedGrantRevision: requirement.grantRevision!,
        });
      else
        await operations.authorizeFunctionToolGrants({ ...common,
          snapshotId: selected.grantRequirementsSnapshotId,
        });
      if (generation !== expected || request !== active) return;
      if (active.signal.aborted) throw new FunctionToolGrantMutationError("outcome_unknown");
      setNotice({ severity: "info", text: requirement
        ? "Permission revoked for every consumer of this exact grant. Review current permissions to see the result."
        : "Permissions allowed. You can return to your conversation.",
      });
    } catch (error) {
      if (generation === expected && request === active) {
        if (!attempted || error instanceof FunctionToolProfileToolsChangedError) readFailure(error);
        else {
          const state = error instanceof FunctionToolGrantMutationError ? error.state : "outcome_unknown";
          uncertain = state === "outcome_unknown";
          setNotice({ severity: "warning", text: uncertain ? UNKNOWN : state === "conflict"
            ? "The permission review changed or expired. Review current permissions before trying again."
            : "The permission change was refused. Review the Profile and current permissions before trying again.",
          });
        }
      }
    } finally {
      window.clearTimeout(timeout);
      if (postingRequest === active) postingRequest = undefined;
      if (request === active) {
        request = undefined;
        if (attempted) clearReview();
        setReading(false);
        setCheckingDefaults(false);
        setCheckingTools(false);
        setBusy(false);
      }
    }
  }
  return {
    allowance, lifetime, review, expired, reading, checkingDefaults, checkingTools,
    mutating, notice, toolsChanged, validPolicy, writable, revocable, inspect,
    authorize: () => change(), revoke: change,
  };
}

function validDefaults(value: AgenticRunDefaultsSnapshot | undefined): value is AgenticRunDefaultsSnapshot {
  const policy = value?.defaults;
  return Boolean(policy && Number.isInteger(policy.computerAllowance) &&
    policy.computerAllowance >= 1 && policy.computerAllowance <= 16 &&
    Number.isInteger(policy.delegationLifetimeSeconds) &&
    policy.delegationLifetimeSeconds >= 1 && policy.delegationLifetimeSeconds <= 3600);
}
function defaultsKey(value: AgenticRunDefaultsSnapshot | undefined) {
  return JSON.stringify(value);
}
function consentTarget(value: FunctionToolGrantReview) {
  const { grantRequirementsSnapshotId: _snapshot, expiresInSeconds: _ttl, requirements, ...target } = value;
  return JSON.stringify({ ...target, requirements: requirements.map(({ requirementId: _id, ...item }) => item) });
}
