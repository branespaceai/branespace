import type { AgenticHostOperations } from "../contracts/agentic";
import type { PluginSettingsOperations } from "../contracts/pluginSettings";
import { ShellCompositionWorkspace } from "./ShellCompositionWorkspace";
import { SystemSurface } from "./SystemSurface";

interface SurfaceHostProps {
  pluginSettings: PluginSettingsOperations | undefined;
  agenticHost: AgenticHostOperations | undefined;
}

export function SurfaceHost(props: SurfaceHostProps) {
  return (
    <div class="surface-host" data-shell-surface-host="">
      <SystemSurface pluginSettings={props.pluginSettings} />
      <ShellCompositionWorkspace agenticHost={props.agenticHost} />
    </div>
  );
}
