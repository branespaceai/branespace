import type { PluginSettingsOperations } from "../contracts/pluginSettings";
import { SystemSurface } from "./SystemSurface";

interface SurfaceHostProps {
  pluginSettings: PluginSettingsOperations | undefined;
}

export function SurfaceHost(props: SurfaceHostProps) {
  return (
    <div class="surface-host" data-shell-surface-host="">
      <SystemSurface pluginSettings={props.pluginSettings} />
      <div
        class="contribution-workspace"
        data-frontend-contribution-host=""
        aria-label="Bundled frontend contribution workspace"
      />
    </div>
  );
}
