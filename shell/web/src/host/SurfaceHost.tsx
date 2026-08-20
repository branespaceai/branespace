import type { AgenticHostOperations } from "../contracts/agentic";
import type { PluginSettingsOperations } from "../contracts/pluginSettings";
import type { PluginLifecycleOperations } from "../contracts/pluginLifecycle";
import type { OnboardingOperations } from "../contracts/onboarding";
import { ShellCompositionWorkspace } from "./ShellCompositionWorkspace";
import { OnboardingWizard } from "./OnboardingWizard";
import { SystemSurface } from "./SystemSurface";

interface SurfaceHostProps {
  pluginSettings: PluginSettingsOperations | undefined;
  pluginLifecycle: PluginLifecycleOperations | undefined;
  agenticHost: AgenticHostOperations | undefined;
  onboarding: (OnboardingOperations & PluginLifecycleOperations) | undefined;
}

export function SurfaceHost(props: SurfaceHostProps) {
  return (
    <div class="surface-host" data-shell-surface-host="">
      <OnboardingWizard
        operations={props.onboarding}
        agenticHost={props.agenticHost}
      />
      <SystemSurface
        compositionPresets={props.onboarding}
        pluginLifecycle={props.pluginLifecycle}
        pluginSettings={props.pluginSettings}
      />
      <ShellCompositionWorkspace agenticHost={props.agenticHost} />
    </div>
  );
}
