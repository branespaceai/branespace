import { Badge, Button, DialogWindow } from "@brane-uikit";
import { Show, createContext, createSignal, useContext, type JSX } from "solid-js";

import { UiAlert } from "../../../ui/UiPrimitives";
import { ProfileIconAction } from "../configuration/ProfileControls";

export function ProfileHelpTip(props: { ariaLabel: string; label: string }) {
  return <ProfileIconAction icon="info" label={props.ariaLabel} tooltip={props.label} />;
}

export function ProfileStatus(props: {
  isDefault: boolean;
  availability: "available" | "unavailable" | "indeterminate";
}) {
  return <Badge class="br-badge profile-availability" data-status={props.availability} data-tone={props.availability === "available" ? "success" : props.availability === "unavailable" ? "danger" : "warning"}>
    {props.availability === "available" ? "Active" : props.availability === "unavailable" ? "Unavailable" : "Unknown"}
  </Badge>;
}

export function sequentialModelKey(
  providerId: string,
  modelId: string,
): string {
  return `${providerId}|${modelId}`;
}

export function computerOptionLabel(option: {
  readonly resourceReference: string;
  readonly descriptor: Readonly<Record<string, unknown>>;
}): string {
  const label = option.descriptor.display_label;
  if (typeof label === "string" && label.trim()) return label;
  const platform = option.descriptor.platform_family;
  const architecture = option.descriptor.architecture;
  const fallback = [platform, architecture]
    .filter((value): value is string => typeof value === "string" && !!value)
    .map(humanizeCapability)
    .join(" · ");
  return fallback || `Computer ${shortIdentity(option.resourceReference)}`;
}

export function providerDisplayName(
  providerId: string,
  pluginId: string,
): string {
  const haystack = `${providerId} ${pluginId}`.toLowerCase();
  if (haystack.includes("openai")) return "OpenAI";
  if (haystack.includes("ollama")) return "Ollama";
  if (haystack.includes("agentic_engine")) {
    return "Branespace Agentic Engine";
  }
  const meaningfulParts = pluginId
    .split(".")
    .filter(
      (part) =>
        part !== "ai" &&
        part !== "branespace" &&
        part !== "provider" &&
        part !== "core",
    )
    .slice(-2);
  const providerTail = providerId.split(".").at(-1);
  if (
    providerTail &&
    providerTail !== "default" &&
    !meaningfulParts.includes(providerTail)
  ) {
    meaningfulParts.push(providerTail);
  }
  return humanizeCapability(meaningfulParts.join(".") || providerId);
}

export function providerOptionLabel(
  provider: { readonly providerId: string; readonly providerPluginId: string },
  peers: readonly {
    readonly providerId: string;
    readonly providerPluginId: string;
  }[],
): string {
  const base = providerDisplayName(
    provider.providerId,
    provider.providerPluginId,
  );
  if (
    provider.providerPluginId === "ai.branespace.core.agentic_engine" &&
    provider.providerId === "ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host"
  ) {
    return `${base} — Full agentic engine`;
  }
  const duplicateCount = peers.filter(
    (peer) =>
      providerDisplayName(peer.providerId, peer.providerPluginId) === base,
  ).length;
  if (duplicateCount < 2) return base;
  const suffix = provider.providerId.split(".").at(-1);
  return suffix ? `${base} — ${humanizeCapability(suffix)}` : base;
}

export function humanizeCapability(value: string): string {
  return value
    .split(/[._-]+/u)
    .filter(Boolean)
    .map((part) => part[0]?.toUpperCase() + part.slice(1))
    .join(" ");
}

export function ProfileError(props: { message: string }): JSX.Element {
  return <UiAlert severity="warning" role="alert">{props.message}</UiAlert>;
}

export function profileErrorMessage(error: unknown): string {
  if (error instanceof Error && error.message) return error.message;
  return "Core returned an unavailable or invalid profile projection.";
}

export function shortIdentity(value: string): string {
  if (value.length <= 14) return value;
  return `${value.slice(0, 8)}…${value.slice(-4)}`;
}

const ProfileDialogContext = createContext<{ requestClose: () => void; notice: () => string | undefined }>();
export const useProfileDialog = () => useContext(ProfileDialogContext);

export function ProfileDialog(props: {
  readonly title: string;
  readonly description?: string;
  readonly alertMessage?: string;
  readonly closeLabel: string;
  readonly danger?: boolean;
  readonly wizard?: boolean;
  readonly locked?: boolean;
  readonly onClose: () => void;
  readonly children: JSX.Element;
  readonly footer?: JSX.Element;
}) {
  const [closeRequested, setCloseRequested] = createSignal(false);
  const requestClose = () => {
    if (props.locked) return;
    if (props.wizard) setCloseRequested(true);
    else props.onClose();
  };
  return <ProfileDialogContext.Provider value={{ requestClose, notice: () => props.alertMessage }}>
    <DialogWindow class={`profile-subdialog ${props.wizard ? "profile-subdialog--wizard" : ""}`} title={props.title}
      description={props.wizard ? undefined : props.description} closeLabel={props.closeLabel}
      titleAccessory={props.wizard && props.description ? <ProfileHelpTip ariaLabel="About profile setup" label={props.description} /> : undefined}
      closeDisabled={props.locked} dismissOnOutside={!props.wizard}
      size={props.wizard ? "wide" : "medium"} fill={props.wizard} footer={props.footer} onClose={requestClose}>
      <Show when={!props.wizard && props.alertMessage}>{message => <ProfileError message={message()} />}</Show>
      {props.children}
    </DialogWindow>
    <Show when={closeRequested()}>
      <DialogWindow role="alertdialog" size="small" title="Close profile setup?"
        description="Your unsaved profile changes will be discarded. Changes already saved will remain."
        closeLabel="Continue editing" dismissOnOutside={false} closeDisabled={props.locked} onClose={() => setCloseRequested(false)}>
        <div class="br-dialog__actions">
          <Button variant="secondary" onClick={() => setCloseRequested(false)}>Continue editing</Button>
          <Button variant="primary" disabled={props.locked} onClick={props.onClose}>Close setup</Button>
        </div>
      </DialogWindow>
    </Show>
  </ProfileDialogContext.Provider>;
}
