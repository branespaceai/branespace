/** Locale-independent ordering for opaque spatial identities and derived keys. */
export function compareOpaqueSpatialIds(left: string, right: string): number {
  return left < right ? -1 : left > right ? 1 : 0;
}
