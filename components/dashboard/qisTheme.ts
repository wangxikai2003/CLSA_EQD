import { BRAND, CHART_SERIES } from '../../utils/brand';

/** QIS visual tokens. Values come from the house brand file. */
export const QIS = {
  navy: BRAND.blue,
  /** Highlight fill / selected chip. Chart lines use goldStroke. */
  gold: BRAND.yellow,
  /** Readable brand-yellow stroke on a white plot. */
  goldStroke: BRAND.yellowStroke,
  red: BRAND.citicRed,
  citicRed: BRAND.citicRed,
  /** Fourth peer series. Previously remapped to navy, which hid overlays. */
  green: BRAND.yellowStroke,
  /** Light navy. Distinct from QIS.navy; do not pair with QIS.slate on one chart. */
  blue: BRAND.navy40,
  slate: BRAND.muted,
  muted: BRAND.navy20,
  ink: BRAND.ink,
  grid: BRAND.grid,
} as const;

/** Distinct overlay colors. Same order as CHART_SERIES. */
export const QIS_OVERLAY = CHART_SERIES;
