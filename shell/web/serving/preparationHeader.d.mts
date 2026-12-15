import type { IncomingMessage } from "node:http";

export function validPreparationHeader(request: IncomingMessage): boolean;
export function validSetupPreference(request: IncomingMessage): boolean;
