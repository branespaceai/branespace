/** Compare legacy presenter seconds and browser v2 microseconds without changing signed bytes. */
export function presenterTimestampForComparison(value: string): string {
  const match = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{6})?Z$/.exec(value);
  if (match?.[0] !== value) throw new Error("Presenter timestamp is invalid.");
  const seconds = value.slice(0, 19);
  const parsed = Date.parse(`${seconds}Z`);
  if (!Number.isFinite(parsed) || new Date(parsed).toISOString() !== `${seconds}.000Z`) {
    throw new Error("Presenter timestamp is invalid.");
  }
  return value.length === 20 ? `${seconds}.000000Z` : value;
}
