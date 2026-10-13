import { TextField } from "@brane-uikit";
import { Show } from "solid-js";
import { StorageFieldHelp } from "./StorageFields";

export function StoragePasswords(props: {
  runtime: string; operator: string; onRuntime: (value: string) => void; onOperator: (value: string) => void;
  disabled: boolean; runtimeRequired: boolean; operatorRequired: boolean;
}) {
  return <div class="storage-setup__fields">
    <Show when={props.runtimeRequired}><TextField value={props.runtime} onChange={props.onRuntime} disabled={props.disabled}>
      <div class="storage-setup__label"><TextField.Label class="br-label">Runtime account password</TextField.Label><StorageFieldHelp label="Runtime account password" help="Password of the existing everyday database account. It stays in memory until you explicitly create storage, when it is saved in this computer’s OS vault." /></div>
      <TextField.Input class="br-input" type="password" autocomplete="off" required />
    </TextField></Show>
    <Show when={props.operatorRequired}><TextField value={props.operator} onChange={props.onOperator} disabled={props.disabled}>
      <div class="storage-setup__label"><TextField.Label class="br-label">Migration account password</TextField.Label><StorageFieldHelp label="Migration account password" help="Password of the separate account for setup and schema updates. It is saved in the OS vault only when you explicitly create storage." /></div>
      <TextField.Input class="br-input" type="password" autocomplete="off" required />
    </TextField></Show>
  </div>;
}
