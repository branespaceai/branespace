import type { SchedulerOperations } from "../../../contracts/agents/scheduling";
import type { OpenRoutingProfileDetails } from "../../../contracts/routing/profileNavigation";
import type { WindowsShellProfile } from "../../../contracts/onboarding/onboarding";
import type { DesktopNotifications } from "../../notifications/desktop";
import type { AgenticHostOperations } from "../../../contracts/agents/agentic";
import type { RunRequestControlsSource } from "../../../contracts/agents/runRequestControls";
import type { FeedbackOperations } from "../../../contracts/feedback/feedback";
import type { OpenFunctionToolProfileDetails } from "../../../contracts/functionTools/profileNavigation";
import type { PluginViewOperations } from "../../../contracts/plugins/pluginViews";
import type { DomainRecordAuthorityOperations } from "../../../contracts/records/domainRecordAuthorities";
import type { DomainRecordOperations } from "../../../contracts/records/domainRecords";
import type { IndexingNoticeSource } from "../../../contracts/relevance/recovery";
import type { SpatialSemanticRecordOperations } from "../../../contracts/relevance/spatial";

export type WorkspaceCommand = "toggle-spatial" | "toggle-safe-mode" | "open-archive";

export interface WorkspaceCommandRequest {
  readonly id: number;
  readonly command: WorkspaceCommand;
}

export interface WorkspaceUtilityState {
  readonly activeSessionId?: string;
  readonly archiveDialogOpen: boolean;
  readonly archivedSessionCount: number;
  readonly busy: boolean;
  readonly safeMode: boolean;
  readonly spatialEnabled: boolean;
}

export type WorkspaceAuthorityState = "active" | "locked" | "suspended";

export interface ShellCompositionWorkspaceProps {
  scheduler?: SchedulerOperations;
  desktopNotifications?: DesktopNotifications;
  agenticHost: AgenticHostOperations | undefined;
  authorityState?: WorkspaceAuthorityState;
  domainRecords?: DomainRecordOperations | undefined;
  domainRecordAuthorities?: DomainRecordAuthorityOperations | undefined;
  pluginViews?: PluginViewOperations | undefined;
  spatialSemanticRecords?: SpatialSemanticRecordOperations | undefined;
  feedback?: FeedbackOperations | undefined;
  compactControls?: boolean;
  coreConfigurationRevision?: number;
  relevanceAuthorizationRevision?: number;
  relevanceIndexRevision?: number;
  preferredInferencePresetId?: string;
  onActivate?: () => void;
  onArchiveDialogClose?: () => void;
  onOpenOperationalStatus?: () => void;
  onOpenPlugins?: () => void;
  onOpenIndexing?: () => void;
  indexingNotice?: IndexingNoticeSource;
  sourceName?: (pluginId: string) => string | undefined;
  onOpenRelevancePermissions?: (category: "query" | "maintenance") => void;
  onOpenFunctionToolProfileDetails?: OpenFunctionToolProfileDetails;
  onOpenProfiles?: (origin: HTMLAnchorElement) => void;
  onOpenRoutingProfileDetails?: OpenRoutingProfileDetails;
  onOpenRunControls?: () => void;
  onReviewWindowsShell?: (profile: WindowsShellProfile) => void;
  runControls?: RunRequestControlsSource;
  onUtilityStateChange?: (state: WorkspaceUtilityState) => void;
  openViewRequest?: number;
  showViewMenu?: boolean;
  spatialEnabledByDefault?: boolean;
  tabMount?: HTMLElement;
  utilityRequest?: WorkspaceCommandRequest;
}
