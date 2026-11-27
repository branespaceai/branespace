import type { Disposable } from "../../../composition/contracts";
import type { DomainRecordOperations } from "../../../contracts/records/domainRecords";
import type { DomainRecordAuthorityOperations } from "../../../contracts/records/domainRecordAuthorities";
import type { PluginViewOperations } from "../../../contracts/plugins/pluginViews";
import type { FeedbackOperations } from "../../../contracts/feedback/feedback";
import type { FilePreviewSlot } from "../../../host/contextualViews/FilePreviewHost";
import { type SpatialSemanticRecordOperations } from "../../../contracts/relevance/spatial";

export interface SpatialModuleOptions {
  readonly filePreviewSlot?: FilePreviewSlot;
  readonly domainRecords?: () => DomainRecordOperations | undefined;
  readonly domainRecordAuthorities?: () => DomainRecordAuthorityOperations | undefined;
  readonly pluginViews?: () => PluginViewOperations | undefined;
  readonly semanticRecords?: () => SpatialSemanticRecordOperations | undefined;
  readonly feedback?: () => FeedbackOperations | undefined;
  readonly subscribeSessionChanges?: (listener: () => void) => Disposable;
  readonly subscribeFeedbackInvalidation?: (listener: () => void) => Disposable;
  readonly catalogRevision?: () => number;
  readonly sourceName?: (pluginId: string) => string | undefined;
  /** Name in the workspace's already-loaded conversation catalog. */
  readonly conversationName?: (sessionId: string) => string | undefined;
  readonly onOpenOperationalStatus?: () => void;
  readonly onOpenPlugins?: () => void;
  readonly onOpenIndexing?: () => void;
  readonly onOpenRelevancePermissions?: (category: "query" | "maintenance") => void;
  readonly subscribeRelevanceAuthorizationInvalidation?: (listener: (reason?: "index" | "authorization") => void) => Disposable;
}
