import { humanizeCapability } from "../../../ui/providerLabels";
export { humanizeCapability, providerDisplayName, providerOptionLabel } from "../../../ui/providerLabels";
import { Badge, Button, DialogWindow, type DialogWindowProps } from "@brane-uikit";
import { Show, createContext, createSignal, useContext, type JSX } from "solid-js";

import { UiAlert, UiTooltip } from "../../../ui/UiPrimitives";
import { ProfileIconAction } from "../configuration/ProfileControls";

export function ProfileHelpTip(props: { ariaLabel: string; label: string }) {
  return <ProfileIconAction icon="info" label={props.ariaLabel} tooltip={props.label} />;
}

export function ProfileStatus(props: {
  isDefault: boolean;
  availability: "available" | "unavailable" | "indeterminate";
}) {
  const explanation = () => props.availability === "available"
    ? "The configured providers are available. Permissions are checked separately."
    : props.availability === "unavailable" ? "Review this profile’s settings, plugins and connections."
      : "Availability could not be determined. Refresh profiles to try again.";
  return <UiTooltip label={explanation()}>{id =>
    <Badge class="br-badge profile-availability" data-status={props.availability} data-tone={props.availability === "available" ? "success" : props.availability === "unavailable" ? "danger" : "warning"}
      aria-describedby={id} tabIndex={0}>
      {props.availability === "available" ? "Available" : props.availability === "unavailable" ? "Unavailable" : "Unknown"}
    </Badge>
  }</UiTooltip>;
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

export function ProfileError(props: { message: string }): JSX.Element {
  return <UiAlert severity="warning" role="alert">{props.message}</UiAlert>;
}

export function profileErrorMessage(error: unknown): string {
  if (error instanceof DOMException && error.name === "TimeoutError") return "The local request timed out. Try again.";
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
  readonly size?: DialogWindowProps["size"];
  readonly locked?: boolean;
  readonly onClose: () => void;
  readonly children: JSX.Element;
  readonly footer?: JSX.Element;
}) {
  const [closeRequested, setCloseRequested] = createSignal(false);
  const size = () => props.size ?? (props.wizard ? "wide" : "medium");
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
      size={size()} fill={props.wizard && size() === "wide"} footer={props.footer} onClose={requestClose}>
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
