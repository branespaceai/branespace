/** Small chart contracts. No DOM, renderer, kernel, or model-provider dependency. */
export type ChartTone = 1 | 2 | 3 | 4;
export type ChartValueFormatter = (value: number) => string;

export interface PieDatum {
  /** Unique and stable even when the label changes. */
  id: string;
  label: string;
  /** Nonnegative, finite values. Zero remains in the legend, not in the pie. */
  value: number;
  tone?: ChartTone;
}

export interface AreaDatum {
  /** Strictly increasing finite positions, e.g. timestamps or sample numbers. */
  x: number;
  label: string;
  /** This small zero-baseline chart accepts nonnegative, finite values. */
  value: number;
}

export const formatChartValue: ChartValueFormatter = (value) =>
  new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(value);

export function formatChartPercent(fraction: number): string {
  if (fraction > 0 && fraction < .001) return "<0.1%";
  return new Intl.NumberFormat(undefined, {
    style: "percent", maximumFractionDigits: 1,
  }).format(fraction);
}
