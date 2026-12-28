/**
 * CITIC Securities / CLSA brand tokens.
 * Source: CLSA Brand Guidelines (Interim) + CITIC/CLSA logo guideline.
 * UI and charts must import from this file. Do not invent hex values.
 */

export const BRAND = {
  blue: '#000066',
  yellow: '#FFF100',
  white: '#FFFFFF',
  citicRed: '#D20A10',
  ink: '#1C1C1B',
  /** Navy lightness ladder for extra series on a white plot. */
  navy80: '#1A1A7A',
  navy60: '#333399',
  navy40: '#6666B3',
  navy20: '#B3B3D6',
  grid: '#E2E8F0',
  axis: '#1C1C1B',
  muted: '#64748B',
  surface: '#F1F5F9',
} as const;

export const SEMANTIC = {
  long: BRAND.blue,
  short: BRAND.citicRed,
  profit: BRAND.blue,
  loss: BRAND.citicRed,
  highlight: BRAND.yellow,
  primary: BRAND.blue,
} as const;

/** Multi-series chart colors. Primary is navy; yellow is last because it is weak as a thin stroke. */
export const CHART_SERIES = [
  BRAND.blue,
  BRAND.citicRed,
  BRAND.navy60,
  BRAND.ink,
  BRAND.navy40,
  BRAND.navy80,
  BRAND.navy20,
  BRAND.yellow,
] as const;

export const CHART_GRID = BRAND.grid;
export const CHART_AXIS = BRAND.muted;
export const CHART_TOOLTIP = {
  backgroundColor: 'rgba(255, 255, 255, 0.92)',
  borderColor: BRAND.grid,
  color: BRAND.ink,
  padding: '2px 5px',
  fontSize: '10px',
} as const;

/** Sequential Plotly scale: low near white, mid navy, high ink. */
export const COLORSCALE_NAVY: [number, string][] = [
  [0, '#F4F4FB'],
  [0.5, BRAND.blue],
  [1, BRAND.ink],
];

/** Sequential Plotly scale for yellow-accent surfaces. Mid uses navy so the high end stays readable. */
export const COLORSCALE_HIGHLIGHT: [number, string][] = [
  [0, '#FFFEF0'],
  [0.45, BRAND.yellow],
  [1, BRAND.blue],
];

/** Diverging Plotly scale: loss / zero / profit. */
export const COLORSCALE_DIVERGING: [number, string][] = [
  [0, BRAND.citicRed],
  [0.5, BRAND.white],
  [1, BRAND.blue],
];

export const UI = {
  page: 'min-h-screen font-sans bg-slate-100 selection:bg-[#FFF100] selection:text-[#000066]',
  header: 'bg-[#000066] border-b border-[#000066] sticky top-0 z-50 shadow-md',
  card: 'bg-white rounded-lg border border-slate-200',
  title: 'font-bold text-[#000066]',
  subtitle: 'text-[11px] text-slate-500',
  btnPrimary: 'bg-[#000066] text-white font-bold rounded',
  btnAccent: 'bg-[#FFF100] text-[#000066] font-bold rounded',
  btnDanger: 'bg-[#D20A10] text-white font-bold rounded',
  segmentWrap: 'flex flex-wrap gap-1 bg-slate-100 p-1 rounded-lg w-fit',
  segmentOn: 'bg-[#000066] text-white font-bold',
  segmentOff: 'text-slate-500 hover:text-[#000066]',
  input: 'border border-slate-200 rounded-md bg-slate-50 text-[#000066] font-bold focus:outline-none focus:ring-2 focus:ring-[#000066]',
  pos: 'text-[#000066] font-bold',
  neg: 'text-[#D20A10] font-bold',
} as const;

export function seriesColor(index: number): string {
  return CHART_SERIES[index % CHART_SERIES.length];
}
