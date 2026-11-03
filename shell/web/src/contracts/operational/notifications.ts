export interface LocalNotification {
  readonly id: string;
  readonly revision: number;
  readonly sourceKind: "kernel" | "plugin";
  readonly sourceId: string;
  readonly title: string;
  readonly body: string;
  readonly severity: "info" | "success" | "warning" | "error";
  readonly createdAt: string;
  readonly readAt: string | null;
  readonly dismissedAt: string | null;
}

export interface NotificationPage {
  readonly revision: number;
  readonly items: readonly LocalNotification[];
  readonly unreadCount: number;
  readonly nextCursor: string | null;
  readonly observedAt: string;
}

export interface BackgroundWork {
  readonly key: string;
  readonly kind: "agent_turn" | "relevance_index" | "memory_revectorization" | "job";
  readonly title: string;
  readonly ownerState: string;
  readonly jobState: string | null;
  readonly sessionId: string | null;
  readonly turnId: string | null;
  readonly jobId: string | null;
  readonly runId: string | null;
  readonly moveId: string | null;
  readonly sourcePluginId: string | null;
  readonly ownerPluginId: string | null;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly progress: { readonly unit: "source_revisions"; readonly completed: number; readonly total: number } | null;
}

export interface BackgroundWorkPage {
  readonly items: readonly BackgroundWork[];
  readonly totalCount: number;
  readonly hasMore: boolean;
  readonly nextCursor: string | null;
  readonly observedAt: string;
}

export interface NotificationOperations {
  listNotifications(options?: { limit?: 1 | 50; before?: string; includeDismissed?: boolean; attention?: "unread" | "dismissed"; signal?: AbortSignal }): Promise<NotificationPage>;
  changeNotificationAttention(id: string, action: "read" | "dismiss", signal?: AbortSignal): Promise<LocalNotification>;
  changeNotificationAttentionBatch(options: { action: "read" | "dismiss"; throughRevision: number; before?: string; signal?: AbortSignal }): Promise<NotificationAttentionBatch>;
  listBackgroundWork(options?: { cursor?: string; signal?: AbortSignal }): Promise<BackgroundWorkPage>;
}

export interface NotificationAttentionBatch {
  readonly action: "read" | "dismiss";
  readonly throughRevision: number;
  readonly changedCount: number;
  readonly unreadCount: number;
  readonly revision: number;
  readonly nextCursor: string | null;
}
