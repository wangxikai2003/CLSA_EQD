import { BRAND } from '../../utils/brand';

/** QIS visual tokens. Values come from the house brand file. */
export const QIS = {
  navy: BRAND.blue,
  /** Highlight fill / selected chip only. Do not use as a thin chart stroke. */
  gold: BRAND.yellow,
  red: BRAND.citicRed,
  citicRed: BRAND.citicRed,
  green: BRAND.blue,
  blue: BRAND.navy60,
  slate: BRAND.muted,
  muted: BRAND.navy20,
  ink: BRAND.ink,
  grid: BRAND.grid,
} as const;

/** Distinct overlay colors drawn only from the house palette. */
export const QIS_OVERLAY = [
  QIS.navy,
  QIS.red,
  QIS.blue,
  QIS.ink,
  QIS.slate,
  BRAND.navy80,
  BRAND.navy40,
  QIS.muted,
] as const;
