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
  RunRequestControlsSnapshot,
  RunRequestControlsSource,
} from "../../contracts/agents/runRequestControls";
import type { FunctionToolProfile } from "../../contracts/functionTools/functionTools";
import { functionToolGrantReviewMatchesProfile } from "../../presenter/functionToolGrantReview";

const UNKNOWN =
  "The permission change could not be confirmed. Review current permissions before taking another action; the command has not been retried.";
const CHANGED =
  "The permissions or saved Run controls changed. Review the current permissions below, then choose Allow again.";

export function createFunctionToolGrantController(props: {
  readonly profile: FunctionToolProfile;
  readonly operations: FunctionToolGrantOperations | undefined;
  readonly onBusyChange?: (busy: boolean) => void;
  readonly runControls?: RunRequestControlsSource;
}) {
  const [controls, setControls] = createSignal(props.runControls?.getSnapshot());
  const [review, setReview] = createSignal<FunctionToolGrantReview>();
  const [expired, setExpired] = createSignal(false);
  const [reading, setReading] = createSignal(false);
  const [checkingControls, setCheckingDefaults] = createSignal(false);
  const [checkingTools, setCheckingTools] = createSignal(false);
  const [toolsChanged, setToolsChanged] = createSignal(false);
  const [catalogBlocker, setCatalogBlocker] = createSignal<{ profile: FunctionToolProfile; target: NonNullable<FunctionToolCatalogReadinessError["target"]> }>();
  const [mutating, setMutating] = createSignal(false);
  const [authorizationConfirmed, setAuthorizationConfirmed] = createSignal(false);
  const [notice, setNotice] = createSignal<{
    severity: "warning" | "info";
    text: string;
  }>();
  let generation = 0;
  let request: AbortController | undefined;
  let settingsRequest: AbortController | undefined;
  let expiryTimer: number | undefined;
  let expiresAt = 0;
  let reviewedControls: string | undefined;
  let uncertain = false;
  let postingRequest: AbortController | undefined;

  const allowance = () => controls()?.controls.computerAllowance;
  const lifetime = () => controls()?.controls.delegationLifetimeSeconds;
  const validPolicy = () => validControls(controls());

  function clearReview() {
    window.clearTimeout(expiryTimer);
    expiryTimer = undefined;
    expiresAt = 0;
    reviewedControls = undefined;
    setReview(undefined);
    setExpired(false);
  }
  function setBusy(value: boolean) {
    setMutating(value);
    props.onBusyChange?.(value);
  }
  function invalidate() {
    setAuthorizationConfirmed(false);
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
    setCatalogBlocker(undefined);
    setBusy(false);
    setNotice(uncertain ? { severity: "warning", text: UNKNOWN } : undefined);
  }
  createEffect(on(
    () => [props.operations, props.profile, props.runControls],
    () => {
      invalidate();
      const source = props.runControls;
      setControls(source?.getSnapshot());
      const subscription = source?.subscribe(() => {
        const next = source.getSnapshot();
        if (controlsKey(next) === controlsKey(controls())) return;
        setControls(next);
        // A refresh may publish its own newly read controls. Its caller must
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
    props.operations && props.runControls && review() && validPolicy() &&
    !reading() && !mutating() && !uncertain,
  );
  const revocable = () => writable() && !expired() && Date.now() < expiresAt;

  function current(expected: number, active: AbortController) {
    return generation === expected && request === active && !active.signal.aborted;
  }
  async function readControls(
    source: RunRequestControlsSource,
    expected: number,
    active: AbortController,
  ) {
    setCheckingDefaults(true);
    settingsRequest = active;
    try {
      const result = await source.refresh({ signal: active.signal });
      if (!current(expected, active)) return;
      if (!validControls(result) || controlsKey(source.getSnapshot()) !== controlsKey(result))
        throw new Error("Saved Run controls are unavailable.");
      setControls(result);
      return result;
    } finally {
      if (settingsRequest === active) settingsRequest = undefined;
      if (current(expected, active)) setCheckingDefaults(false);
    }
  }
  async function readReview(
    operations: FunctionToolGrantOperations,
    profile: FunctionToolProfile,
    capturedControls: RunRequestControlsSnapshot,
    expected: number,
    active: AbortController,
  ) {
    setCatalogBlocker(undefined);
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
      profile,
      presetId: profile.presetId,
      expectedRevision: profile.revision,
      computerAllowance: capturedControls.controls.computerAllowance,
      delegationLifetimeSeconds: capturedControls.controls.delegationLifetimeSeconds,
      signal: active.signal,
    });
    if (!current(expected, active)) return;
    if (!functionToolGrantReviewMatchesProfile(result, profile,
      capturedControls.controls.computerAllowance,
      capturedControls.controls.delegationLifetimeSeconds))
      throw new Error("Profile permission selection changed.");
    window.clearTimeout(expiryTimer);
    expiresAt = started + result.expiresInSeconds * 1000;
    setExpired(Date.now() >= expiresAt);
    expiryTimer = window.setTimeout(() => setExpired(true), Math.max(0, expiresAt - Date.now()));
    reviewedControls = controlsKey(capturedControls);
    setReview(result);
    return result;
  }
  function readFailure(error: unknown) {
    clearReview();
    setCatalogBlocker(error instanceof FunctionToolCatalogReadinessError && error.state !== "catalog_caller_unavailable" && error.target
      ? { profile: props.profile, target: error.target } : undefined);
    if (error instanceof FunctionToolProfileToolsChangedError) setToolsChanged(true);
    const message = error instanceof FunctionToolProfileToolsChangedError ||
      error instanceof FunctionToolCatalogReadinessError ? error.message
      : "Permissions could not be reviewed. Check the saved Run controls, selected providers and connections, then try reviewing again.";
    setNotice({ severity: "warning", text: uncertain ? `${UNKNOWN} ${message}` : message });
  }

  async function inspect() {
    const operations = props.operations;
    const source = props.runControls;
    if (!operations || !source || reading() || mutating()) return;
    setAuthorizationConfirmed(false);
    const profile = props.profile;
    const expected = ++generation;
    request?.abort();
    const active = (request = new AbortController());
    clearReview();
    setReading(true);
    if (!uncertain) setNotice(undefined);
    try {
      const saved = await readControls(source, expected, active);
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
    const source = props.runControls;
    const captured = review();
    const capturedControls = reviewedControls;
    if (!operations || !source || !captured || !writable()) return;
    if (requirement && (!revocable() || !captured.requirements.includes(requirement) ||
      (requirement.grantStatus !== "active" && requirement.grantStatus !== "historical") ||
      requirement.grantRevision === null)) return;
    if (!requirement && captured.requirements.some(item => item.grantStatus === "historical")) return;
    setAuthorizationConfirmed(false);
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
        const saved = await readControls(source, expected, active);
        if (!saved || !current(expected, active)) return;
        const changedControls = capturedControls !== controlsKey(saved);
        const fresh = await readReview(operations, profile, saved, expected, active);
        if (!fresh || !current(expected, active)) return;
        selected = fresh;
        if (selected.requirements.some(item => item.grantStatus === "historical")) return;
        if (selected.requirements.every((item) => item.grantStatus === "active")) {
          setNotice({ severity: "info", text: "These permissions are already allowed." });
          return;
        }
        if (changedControls || consentTarget(captured) !== consentTarget(selected)) {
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
      setAuthorizationConfirmed(!requirement);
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
    allowance, lifetime, review, expired, reading, checkingControls, checkingTools,
    catalogTarget: () => catalogBlocker()?.profile === props.profile ? catalogBlocker()?.target : undefined,
    mutating, authorizationConfirmed, notice, toolsChanged, validPolicy, writable, revocable, inspect,
    authorize: () => change(), revoke: change,
  };
}

function validControls(value: RunRequestControlsSnapshot | undefined): value is RunRequestControlsSnapshot {
  const policy = value?.controls;
  return Boolean(policy && Number.isSafeInteger(policy.computerAllowance) &&
    policy.computerAllowance >= 1 &&
    Number.isSafeInteger(policy.delegationLifetimeSeconds) &&
    policy.delegationLifetimeSeconds >= 1);
}
function controlsKey(value: RunRequestControlsSnapshot | undefined) {
  return JSON.stringify(value);
}
function consentTarget(value: FunctionToolGrantReview) {
  const { grantRequirementsSnapshotId: _snapshot, expiresInSeconds: _ttl, requirements, ...target } = value;
  return JSON.stringify({ ...target, requirements: requirements.map(({ requirementId: _id, ...item }) => item) });
}
