import { createEffect, createSignal, on, onCleanup } from "solid-js";
import {
  FunctionToolGrantMutationError,
  type FunctionToolGrantOperations,
  type FunctionToolGrantRequirement,
  type FunctionToolGrantReview,
} from "../contracts/functionToolGrants";
import type { FunctionToolProfile } from "../contracts/functionTools";

const UNKNOWN =
  "The permission change could not be confirmed. Review current permissions before taking another action; the command has not been retried.";

export function createFunctionToolGrantController(props: {
  readonly profile: FunctionToolProfile;
  readonly operations: FunctionToolGrantOperations | undefined;
  readonly onBusyChange?: (busy: boolean) => void;
}) {
  const [allowance, setAllowance] = createSignal(16);
  const [lifetime, setLifetime] = createSignal(1800);
  const [review, setReview] = createSignal<FunctionToolGrantReview>();
  const [expired, setExpired] = createSignal(false);
  const [reading, setReading] = createSignal(false);
  const [mutating, setMutating] = createSignal(false);
  const [notice, setNotice] = createSignal<{
    severity: "warning" | "info";
    text: string;
  }>();
  let generation = 0;
  let request: AbortController | undefined;
  let expiryTimer: number | undefined;
  let expiresAt = 0;
  let uncertain = false;

  function clearReview() {
    window.clearTimeout(expiryTimer);
    expiryTimer = undefined;
    expiresAt = 0;
    setReview(undefined);
    setExpired(false);
  }
  function setBusy(value: boolean) {
    setMutating(value);
    props.onBusyChange?.(value);
  }
  createEffect(
    on(
      () => [
        props.operations,
        props.profile.presetId,
        props.profile.revision,
        allowance(),
        lifetime(),
      ],
      () => {
        generation += 1;
        if (mutating()) uncertain = true;
        request?.abort();
        request = undefined;
        clearReview();
        setReading(false);
        setBusy(false);
        setNotice(
          uncertain ? { severity: "warning", text: UNKNOWN } : undefined,
        );
      },
    ),
  );
  onCleanup(() => {
    generation += 1;
    request?.abort();
    window.clearTimeout(expiryTimer);
    props.onBusyChange?.(false);
  });

  const validPolicy = () =>
    Number.isInteger(allowance()) &&
    allowance() >= 1 &&
    allowance() <= 16 &&
    Number.isInteger(lifetime()) &&
    lifetime() >= 1 &&
    lifetime() <= 3600;
  const writable = () =>
    Boolean(
      props.operations &&
        review() &&
        !expired() &&
        !reading() &&
        !mutating() &&
        !uncertain,
    );

  async function inspect() {
    const operations = props.operations;
    if (!operations || reading() || mutating() || !validPolicy()) return;
    const profile = props.profile;
    const expected = ++generation;
    const started = Date.now();
    request?.abort();
    const active = (request = new AbortController());
    const timeout = window.setTimeout(() => active.abort(), 8_000);
    clearReview();
    setReading(true);
    if (!uncertain) setNotice(undefined);
    try {
      const result = await operations.inspectFunctionToolGrants({
        presetId: profile.presetId,
        expectedRevision: profile.revision,
        computerAllowance: allowance(),
        delegationLifetimeSeconds: lifetime(),
        signal: active.signal,
      });
      if (
        generation !== expected ||
        request !== active ||
        active.signal.aborted
      )
        return;
      const bindings = profile.functionToolBindings;
      const required = result.requirements;
      const modelScope = profile.executionProfile.includes("contextual_")
        ? "model.infer.contextual_tools.authority_scope.v1"
        : "model.infer.tools.authority_scope.v1";
      if (
        result.computerSelectionId !== profile.computerSelectionId ||
        result.presetId !== profile.presetId ||
        result.presetRevision !== profile.revision ||
        result.computerAllowance !== allowance() ||
        result.delegationLifetimeSeconds !== lifetime() ||
        required[0]?.grant.authorityScopeSchemaId !== modelScope ||
        required.some(
          (item) => item.grant.callerPluginId !== profile.agentProviderPluginId,
        ) ||
        required.length !== 2 + bindings.length * 2 ||
        bindings.some(
          (tool, i) =>
            tool.sourceClass !== "remote_mcp" ||
            required[2 + i * 2]?.toolBindingId !== tool.bindingId ||
            required[3 + i * 2]?.toolBindingId !== tool.bindingId,
        )
      )
        throw new Error("Profile permission selection changed.");
      expiresAt = started + result.expiresInSeconds * 1000;
      setExpired(Date.now() >= expiresAt);
      expiryTimer = window.setTimeout(
        () => setExpired(true),
        Math.max(0, expiresAt - Date.now()),
      );
      uncertain = false;
      setNotice(undefined);
      setReview(result);
    } catch {
      if (generation === expected && request === active)
        setNotice({
          severity: "warning",
          text: uncertain
            ? `${UNKNOWN} Current permissions could not be read.`
            : "Permissions could not be reviewed. Check the selected providers. If an MCP catalog expired, discover it again in Connections, then review and save the Profile’s tool choices.",
        });
    } finally {
      window.clearTimeout(timeout);
      if (request === active) {
        request = undefined;
        setReading(false);
      }
    }
  }

  async function change(requirement?: FunctionToolGrantRequirement) {
    const operations = props.operations;
    const captured = review();
    if (!operations || !captured || !writable()) return;
    if (Date.now() >= expiresAt) {
      setExpired(true);
      return;
    }
    if (
      requirement &&
      (!captured.requirements.includes(requirement) ||
        requirement.grantStatus !== "active" ||
        requirement.grantRevision === null)
    )
      return;
    const expected = ++generation;
    const active = (request = new AbortController());
    const timeout = window.setTimeout(() => active.abort(), 15_000);
    setBusy(true);
    setNotice(undefined);
    try {
      const common = {
        presetId: captured.presetId,
        expectedPresetRevision: captured.presetRevision,
        idempotencyKey: crypto.randomUUID(),
        signal: active.signal,
      };
      if (requirement)
        await operations.revokeFunctionToolGrant({
          ...common,
          requirementId: requirement.requirementId,
          expectedGrantRevision: requirement.grantRevision!,
        });
      else
        await operations.authorizeFunctionToolGrants({
          ...common,
          snapshotId: captured.grantRequirementsSnapshotId,
        });
      if (generation !== expected || request !== active) return;
      if (active.signal.aborted)
        throw new FunctionToolGrantMutationError("outcome_unknown");
      setNotice({
        severity: "info",
        text: requirement
          ? "Permission revoked for every consumer of this exact grant. Review current permissions to see the result."
          : "Captured permissions authorized. Review current permissions to see the result.",
      });
    } catch (error) {
      if (generation === expected && request === active) {
        const state =
          error instanceof FunctionToolGrantMutationError
            ? error.state
            : "outcome_unknown";
        uncertain = state === "outcome_unknown";
        setNotice({
          severity: "warning",
          text: uncertain
            ? UNKNOWN
            : state === "conflict"
              ? "The permission review changed or expired. Review current permissions before trying again."
              : "The permission change was refused. Review the Profile and current permissions before trying again.",
        });
      }
    } finally {
      window.clearTimeout(timeout);
      if (request === active) {
        request = undefined;
        clearReview();
        setBusy(false);
      }
    }
  }
  return {
    allowance,
    setAllowance,
    lifetime,
    setLifetime,
    review,
    expired,
    reading,
    mutating,
    notice,
    validPolicy,
    writable,
    inspect,
    authorize: () => change(),
    revoke: change,
  };
}
