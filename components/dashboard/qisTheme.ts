/** QIS visual tokens, aligned with Vanilla / Vol Surface / Event. */
export const QIS = {
  navy: '#000066',
  gold: '#EAB308',
  red: '#dc2626',
  citicRed: '#E20000',
  green: '#16a34a',
  blue: '#2563eb',
  slate: '#64748b',
  muted: '#94a3b8',
  ink: '#334155',
  grid: '#e2e8f0',
} as const;

/** Distinct overlay colors drawn only from the house palette. Gold stays on the primary NAV. */
export const QIS_OVERLAY = [
  QIS.navy,
  QIS.red,
  QIS.blue,
  QIS.green,
  QIS.slate,
  QIS.citicRed,
  QIS.ink,
  QIS.muted,
] as const;
