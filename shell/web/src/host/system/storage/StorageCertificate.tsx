import { Button, Checkbox, Icon } from "@brane-uikit";
import { Show, createEffect, createSignal, createUniqueId, onCleanup } from "solid-js";

export function StorageCertificate(props: { help: string; value: string; limit: number; disabled: boolean; onChange: (value: string) => void }) {
  const id = createUniqueId();
  const [digest, setDigest] = createSignal("");
  const [error, setError] = createSignal("");
  const [custom, setCustom] = createSignal(!!props.value);
  const [filename, setFilename] = createSignal("");
  let input: HTMLInputElement | undefined;
  let checkbox: HTMLInputElement | undefined;
  let picker: HTMLButtonElement | undefined;
  let sequence = 0;
  let disposed = false;
  onCleanup(() => { disposed = true; ++sequence; });
  createEffect(() => {
    const value = props.value; setDigest("");
    if (!value) return;
    const bytes = Uint8Array.from(atob(value), c => c.charCodeAt(0));
    void crypto.subtle.digest("SHA-256", bytes).then(hash => {
      if (!disposed && props.value === value) setDigest(Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, "0")).join(""));
    });
  });
  async function select(file?: File) {
    const current = ++sequence; props.onChange(""); setError("");
    setFilename(file?.name ?? "");
    input?.setCustomValidity(file ? "Reading certificate…" : "");
    if (!file) return;
    try {
      if (Math.ceil(file.size / 3) * 4 > props.limit) throw new Error();
      const bytes = new Uint8Array(await file.arrayBuffer());
      const pem = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
      const blocks = /-----BEGIN CERTIFICATE-----\s+[A-Za-z0-9+/=\s]+?-----END CERTIFICATE-----/g;
      if (!pem.match(blocks)?.length || pem.replace(blocks, "").trim()) throw new Error();
      if (disposed || current !== sequence) return;
      props.onChange(btoa(String.fromCharCode(...bytes))); input?.setCustomValidity("");
    } catch {
      if (disposed || current !== sequence) return;
      const message = "Select a public PEM certificate or CA bundle up to 18 KiB. Private keys are not accepted.";
      setError(message); input?.setCustomValidity(message);
    }
  }
  function changeTrust(enabled: boolean) {
    if (input) input.value = "";
    void select();
    setCustom(enabled);
  }
  return <div class="storage-setup__certificate">
    <Checkbox class="br-field" checked={custom()} disabled={props.disabled} onChange={changeTrust}>
      <div class="br-checkbox">
        <Checkbox.Input ref={checkbox} aria-label="Use a custom CA certificate" />
        <Checkbox.Control class="br-checkbox__control"><Checkbox.Indicator><Icon name="check" /></Checkbox.Indicator></Checkbox.Control>
        <Checkbox.Label>Use a custom CA certificate</Checkbox.Label>
      </div>
      <Checkbox.Description class="storage-setup__field-help">
        {custom() ? "Select the public CA certificate supplied by your database administrator. A file is required while this option is selected." : "Optional. Default trust is selected, so no certificate file is needed. Enable this only if your database uses a private certificate authority."}
      </Checkbox.Description>
    </Checkbox>
    <Show when={custom()}>
      <div class="storage-setup__certificate-file">
        <label class="br-label" for={id}>Select public CA certificate</label>
        <input ref={input} id={id} hidden type="file" accept=".pem,.crt,.cer" required={!props.value}
          aria-describedby={`${id}-help ${id}-error`} aria-invalid={!!error()} disabled={props.disabled}
          onInvalid={event => { event.preventDefault(); setError(input?.validationMessage || "Select a public CA certificate."); picker?.focus(); }}
          onChange={event => void select(event.currentTarget.files?.[0])} />
        <div class="storage-setup__actions">
          <Button ref={picker} type="button" variant="secondary" disabled={props.disabled}
            aria-describedby={`${id}-filename ${id}-help ${id}-error`} onClick={() => input?.click()}>Choose certificate…</Button>
          <span id={`${id}-filename`} class="storage-setup__field-help">{filename() || (props.value ? "Imported certificate" : "No file selected")}</span>
        </div>
        <p id={`${id}-help`} class="storage-setup__field-help">{props.help}</p>
        <p id={`${id}-error`} class="br-error" role="alert">{error()}</p>
        <Show when={digest()}><p class="storage-setup__certificate-digest">SHA-256 (calculated): <code>{digest()}</code></p></Show>
        <Button type="button" variant="secondary" disabled={props.disabled} onClick={() => { changeTrust(false); checkbox?.focus(); }}>Use default trust</Button>
      </div>
    </Show>
  </div>;
}
