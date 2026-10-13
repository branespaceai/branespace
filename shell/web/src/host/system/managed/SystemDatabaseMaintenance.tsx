import { SegmentedControl } from "@brane-uikit";
import { For, Show, createEffect, createMemo, createSignal, onCleanup } from "solid-js";
import { UiAlert, UiAsyncButton } from "../../ui/UiPrimitives";

const INTRO = "Use this walkthrough after updating Core or its database provider, or when startup asks you to run storage-maintain. It updates this Personal Core’s existing database; it does not select a different database.";
const PLATFORMS = [
  { value: "macos", label: "macOS", terminal: "On macOS, press Command + Space, type Terminal, then press Return." },
  { value: "windows", label: "Windows", terminal: "On Windows, open Start, search for PowerShell and open it. The examples below use PowerShell, not Command Prompt." },
  { value: "linux", label: "Linux", terminal: "On Linux, open Terminal from your applications menu. The commands below use a POSIX shell, such as Bash." },
] as const;
type HostPlatform = typeof PLATFORMS[number]["value"];
const WINDOWS_LIMITATION = "Database maintenance is not available on Windows in this Core build yet. The PowerShell commands below are previews, so command copying is disabled. Use this workflow on a macOS or Linux Core host until Windows maintenance is supported.";
const INSTALLED_LAUNCH_LIMITATION = "Before stopping Core, keep the complete launch instructions supplied for this installation. This build has no simplified start command, and this page cannot recover the release files and options needed by shell launch. If you do not have those instructions, leave Core running and ask whoever installed it for them.";
const RECOVERY = [
  "If the command says Core is still active, stop its original launcher and any other Branespace commands using this home, then try again. Closing the browser is not enough.",
  "If maintenance is interrupted, keep the same Core/provider version and rerun the maintenance command after resolving the reported problem. Do not downgrade, delete the home or repeat onboarding to bypass an error.",
  "If it still fails, keep the terminal’s error message for troubleshooting. Restart only after maintenance reports success.",
];

interface MaintenanceStep {
  title: string;
  paragraphs: string[];
  command?: string;
  copyLabel?: string;
  after?: string;
}

export function SystemDatabaseMaintenance(props: { home: string; providerId: string }) {
  const [platform, setPlatform] = createSignal<HostPlatform>(initialPlatform());
  const [installation, setInstallation] = createSignal("cli");
  const windows = () => platform() === "windows";
  const source = () => installation() === "source";
  const interpreter = () => windows() ? ".\\.venv\\Scripts\\python.exe" : ".venv/bin/python";
  const homeArgument = () => shellQuote(props.home, platform());
  const command = () => `${source() ? `${interpreter()} -m branespace` : "branespace"} storage-maintain --home ${homeArgument()}`;
  const steps = createMemo<MaintenanceStep[]>(() => [
    {
      title: "Prepare your terminal",
      paragraphs: [
        "Save your work, wait for running agents to finish and pause queued prompts. Copy this walkthrough into a text editor before stopping Core; this page may disconnect.",
        `Open a terminal on the computer running this Core, using the same computer account you normally use for Branespace. ${PLATFORMS.find(option => option.value === platform())!.terminal}`,
        source()
          ? `Open a terminal in your Branespace project folder (the one containing .venv and branespace). In an IDE, use its Terminal tab. If your Core run configuration uses a different Python path, use that path instead of ${interpreter()} in the command below.`
          : "Use the branespace command supplied by your installation. If the command is not found, repair the installation’s command shortcut before continuing.",
      ],
    },
    {
      title: "Stop Core completely",
      paragraphs: [
        source()
          ? "Core is the background process serving Branespace. If you started it in a terminal, return to that terminal, press Control + C and wait for the command prompt. In an IDE, click Stop for the Core run configuration and wait for it to finish."
          : "If this Core was started with branespace shell launch, stop that launcher with the command below. Wait for the launcher to exit completely before continuing. If Core was started with branespace serve in a terminal, press Control + C in that terminal and wait for the command prompt instead.",
      ],
      command: source() ? undefined : `branespace shell shutdown --home ${homeArgument()}`,
      copyLabel: "Copy shutdown command",
      after: "Closing the browser does not stop Core. Stop the launcher, including its supervisor, and any other Branespace commands using this home. Keep your database server running."
        + (source() ? " A separately started Vite Web Shell can stay running." : ""),
    },
    {
      title: "Run database maintenance",
      paragraphs: [windows()
        ? "This is a preview of the PowerShell command format for this Core’s home. Do not run it: Windows maintenance is not available in this build."
        : "Paste this command into your terminal and press Return. It already contains this Core’s home path."],
      command: command(),
      copyLabel: "Copy maintenance command",
      after: "Wait for “Core storage maintenance settled at …” and “Forward migrations applied this run: …”, followed by the command prompt. A count of 0 is normal when no schema changes are needed.",
    },
    {
      title: "Start Core again",
      paragraphs: [
        source()
          ? "In your IDE, select the same Core run configuration and click Run. In the terminal that originally started Core, use Up Arrow to find your original serve or shell launch command, check it, then press Return."
          : "After maintenance succeeds, run your installation’s complete branespace shell launch command again with the same release files and options. If this Core was started directly with branespace serve, repeat that complete command instead.",
        source()
          ? "Keep the original command’s home, plugin folders, ports, Shell URL and environment settings so Branespace reopens the same instance. The storage-maintain command does not start Core."
          : "Keep the same Core home, selected provider and launch options so Branespace reopens this instance. The storage-maintain command does not start Core.",
      ],
    },
    {
      title: "Reconnect and check",
      paragraphs: [
        source()
          ? "Reopen your usual Branespace browser tab or bookmark. If it cannot reconnect, open the new Branespace launch link printed in Core’s terminal."
          : "Once the installed Shell is running, reopen your usual browser tab or use this command. Opening it does not grant a new browser access.",
        ...(source() ? [] : [`If the browser asks to connect, explicitly pair that browser profile with: branespace shell pair --home ${homeArgument()}`]),
      ],
      command: source() ? undefined : `branespace shell open --home ${homeArgument()}`,
      copyLabel: "Copy open command",
      after: "Go to Settings → Managed Hosts → Database, click Check database and look for “Connection verified”. Confirm the same Core home, then expand Provider and storage identity and check the provider. Review any paused prompt queues before choosing Resume.",
    },
  ]);
  const walkthrough = () => [
    "Branespace database maintenance", `Core home: ${props.home}`, `Database provider: ${props.providerId}`,
    `Host operating system: ${PLATFORMS.find(option => option.value === platform())!.label}`, INTRO,
    ...(windows() ? [WINDOWS_LIMITATION] : []),
    ...(source() ? [] : [INSTALLED_LAUNCH_LIMITATION]),
    ...steps().map((step, index) => [
      `${index + 1}. ${step.title}`, ...step.paragraphs, step.command, step.after,
    ].filter(Boolean).join("\n\n")),
    "If maintenance does not finish", ...RECOVERY,
  ].join("\n\n");

  return <div class="managed-hosts__maintenance">
    <p>{INTRO}</p>
    <div class="managed-hosts__copy">
      <h4>Core host operating system</h4>
      <SegmentedControl class="br-segmented" aria-label="Core host operating system" value={platform()}
        onChange={value => { if (PLATFORMS.some(option => option.value === value)) setPlatform(value as HostPlatform); }}>
        <For each={PLATFORMS}>{option => <SegmentedControl.Item class="br-segmented__item" value={option.value}>
          <SegmentedControl.ItemInput /><SegmentedControl.ItemLabel class="br-segmented__label">{option.label}</SegmentedControl.ItemLabel>
        </SegmentedControl.Item>}</For>
        <SegmentedControl.Indicator class="br-segmented__indicator" />
      </SegmentedControl>
      <p>Choose the operating system of the computer running Core. The commands keep this Core’s home path; switching platforms does not move or convert it.</p>
    </div>
    <Show when={windows()}><UiAlert severity="warning" title="Windows command preview">{WINDOWS_LIMITATION}</UiAlert></Show>
    <div class="managed-hosts__copy">
      <h4>How do you run Branespace?</h4>
      <SegmentedControl class="br-segmented" aria-label="Branespace installation" value={installation()}
        onChange={setInstallation}>
        <For each={[{ value: "cli", label: "Installed command" }, { value: "source", label: "Development" }]}>{option =>
          <SegmentedControl.Item class="br-segmented__item" value={option.value}>
            <SegmentedControl.ItemInput /><SegmentedControl.ItemLabel class="br-segmented__label">{option.label}</SegmentedControl.ItemLabel>
          </SegmentedControl.Item>
        }</For>
        <SegmentedControl.Indicator class="br-segmented__indicator" />
      </SegmentedControl>
    </div>
    <Show when={!source()}><UiAlert severity="warning" title="Keep your launch instructions">{INSTALLED_LAUNCH_LIMITATION}</UiAlert></Show>
    <CopyMaintenanceText label="Copy walkthrough" text={walkthrough()}
      primary
      success="Walkthrough copied. Paste it into a text editor before stopping Core." />
    <ol class="managed-hosts__maintenance-steps">
      <For each={steps()}>{step => <li>
        <h4>{step.title}</h4>
        <For each={step.paragraphs}>{paragraph => <p>{paragraph}</p>}</For>
        <Show when={step.command}>{text => <div class="managed-hosts__copy">
          <pre class="managed-hosts__command"><code>{text()}</code></pre>
          <CopyMaintenanceText label={step.copyLabel!} text={text()}
            disabled={windows()}
            success="Command copied. Paste it into your terminal when you reach this step." />
        </div>}</Show>
        <Show when={step.after}>{text => <p>{text()}</p>}</Show>
      </li>}</For>
    </ol>
    <UiAlert severity="info" title="If maintenance does not finish">
      <For each={RECOVERY}>{paragraph => <p>{paragraph}</p>}</For>
    </UiAlert>
    <p>To choose a different database, set up a new Core home. Maintenance does not move existing data between databases. Managed team databases are maintained by their administrator through a separate workflow.</p>
  </div>;
}

function CopyMaintenanceText(props: { label: string; text: string; success: string; disabled?: boolean; primary?: boolean }) {
  const [copied, setCopied] = createSignal(false);
  const [error, setError] = createSignal(false);
  let disposed = false;
  onCleanup(() => { disposed = true; });
  createEffect(() => { props.text; setCopied(false); setError(false); });
  async function copy() {
    setCopied(false); setError(false);
    const text = props.text;
    try {
      await navigator.clipboard.writeText(text);
      if (!disposed && props.text === text) setCopied(true);
    } catch { if (!disposed && props.text === text) setError(true); }
  }
  return <div class="managed-hosts__copy">
    <div class="managed-hosts__actions">
      <UiAsyncButton variant={props.primary ? "primary" : "secondary"} disabled={props.disabled} onClick={copy}>{props.label}</UiAsyncButton>
      <Show when={copied()}><span class="br-caption" role="status">{props.success}</span></Show>
    </div>
    <Show when={error()}><UiAlert severity="warning" role="alert">Could not copy. Select the instructions or command and copy them manually.</UiAlert></Show>
  </div>;
}

function shellQuote(value: string, platform: HostPlatform) {
  return `'${value.replaceAll("'", platform === "windows" ? "''" : "'\\''")}'`;
}

function initialPlatform(): HostPlatform {
  const platform = navigator.platform.toLowerCase();
  return platform.startsWith("win") ? "windows" : platform.startsWith("mac") ? "macos" : "linux";
}
