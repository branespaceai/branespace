export type StatusState = "pass" | "warn" | "fail";

export interface StatusCheck {
  name: string;
  state: StatusState;
  detail: string;
}

export interface KernelStatus {
  healthy: boolean;
  checks: StatusCheck[];
}
