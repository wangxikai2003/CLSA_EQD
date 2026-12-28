import React, { useEffect, useMemo, useState } from 'react';
import { useSyncAgentContext } from '../../hooks/useSyncAgentContext';
import {
  ResponsiveContainer,
  ScatterChart,
  Scatter,
  XAxis,
  YAxis,
  ZAxis,
  CartesianGrid,
  Tooltip,
  Legend,
  BarChart,
  Bar,
  Line,
  ComposedChart,
  ReferenceLine,
  Cell,
  LabelList,
} from 'recharts';
import { CalendarClock, ExternalLink, Info } from 'lucide-react';

const PAYLOAD_URL = '/event-driven/dashboard_payload.json';
const HTML_URL = '/event-driven/earnings_vrp_dashboard.html';

type StatusFilter = 'INVERTED' | 'ALL' | 'NON_INVERTED';
type ModeKey = 'orats' | 'rule_5x';

interface CurvePoint {
  expiration: string;
  t_eff: number;
  obs_iv: number;
  bg_iv: number;
  fitted_iv: number;
  weight: number;
  d_vector?: number[];
}

interface Bridge {
  T0: number;
  T1: number;
  s0: number;
  s1: number;
  total_var_T0: number;
  total_var_T1: number;
  bg_var_segment: number;
  event_var_jump: number;
  s_daily_1d: number;
  event_vol_5s: number;
}

interface IeTrajectoryPoint {
  offset: number;
  obs_date: string;
  ie?: number | null;
  bg_vol?: number | null;
  status?: string | null;
}

interface PostEventCrushPoint {
  offset: number;
  obs_date: string;
  expiration?: string | null;
  atm_iv?: number | null;
  atm_iv_rel?: number | null;
  atm_iv_t0?: number | null;
  status?: string | null;
}

interface PanelRow {
  ticker: string;
  ead_date: string;
  ead_timing?: string;
  t0?: string;
  t1?: string;
  wls_status?: string;
  implied_earning_move?: number | null;
  realised_earning_move?: number | null;
  earning_risk_premium?: number | null;
  surprise_ratio?: number | null;
  std_move?: number | null;
  background_vol?: number | null;
  alpha_bg_var?: number | null;
  beta_jump_var?: number | null;
  r_squared?: number | null;
  num_expiries?: number | null;
  alpha_inf?: number | null;
  gamma_slope?: number | null;
  num_events_covered?: number | null;
  upcoming_eads?: string[];
  curve_points?: CurvePoint[];
  ie_trajectory?: IeTrajectoryPoint[];
  post_event_crush?: PostEventCrushPoint[];
  crush_anchor_expiration?: string | null;
  hist_re_mean?: number | null;
  hist_re_median?: number | null;
  s0?: number | null;
  s1?: number | null;
  T0?: number | null;
  T1?: number | null;
  s_daily_1d?: number | null;
  event_vol_5s?: number | null;
  exp_T1?: string | null;
  bridge?: Bridge | null;
}

interface TickerSummary {
  ticker: string;
  n_events: number;
  n_ok: number;
  mean_implied_earning_move?: number | null;
  mean_realised_earning_move?: number | null;
  mean_earning_risk_premium?: number | null;
  win_rate?: number | null;
  mean_r2?: number | null;
  std_std_move?: number | null;
}

interface ModePayload {
  label?: string;
  description?: string;
  report?: { full_sample?: Record<string, number | null | undefined> };
  ticker_summary: TickerSummary[];
  panel: PanelRow[];
  algorithms?: Record<string, string>;
  n_tickers?: number;
  n_events?: number;
}

interface Payload {
  generated_at?: string;
  universe_note?: string;
  active_default?: ModeKey;
  n_tickers?: number;
  n_events?: number;
  modes?: Partial<Record<ModeKey, ModePayload>>;
  // back-compat
  ticker_summary?: TickerSummary[];
  panel?: PanelRow[];
  algorithms?: Record<string, string>;
  report?: { full_sample?: Record<string, number | null | undefined> };
  model?: { active?: string };
}

const NAVY = '#000066';
const GOLD = '#333399';
const MUTED = '#94a3b8';
const SLATE = '#64748b';
const ROSE = '#D20A10';
const AXIS = '#475569';
/** Trading-session windows for IE Evolution (payload stores up to ~42). */
const IE_LOOKBACK_OPTIONS: { days: number; label: string }[] = [
  { days: 5, label: '1W' },
  { days: 10, label: '2W' },
  { days: 21, label: '1M' },
];
const IE_LOOKBACK_DEFAULT = 21;

const isInvertedOk = (s?: string | null) =>
  !!s && s.startsWith('OK') && !s.includes('NON_INVERTED') && !s.includes('MISSING');

const pct = (x: number | null | undefined, d = 2) =>
  x == null || !Number.isFinite(x) ? '—' : `${(100 * x).toFixed(d)}%`;
const num = (x: number | null | undefined, d = 3) =>
  x == null || !Number.isFinite(x) ? '—' : x.toFixed(d);
const mean = (xs: number[]) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : NaN);
const stdev = (xs: number[]) => {
  if (xs.length < 2) return NaN;
  const m = mean(xs);
  return Math.sqrt(xs.reduce((s, v) => s + (v - m) ** 2, 0) / (xs.length - 1));
};

const Kpi: React.FC<{ label: string; value: string; hint?: string }> = ({ label, value, hint }) => (
  <div className="bg-white border border-slate-200 rounded-lg px-3 py-2 shadow-sm min-w-[120px]">
    <div className="text-[10px] uppercase tracking-wide text-slate-500 font-bold">{label}</div>
    <div className="text-xl font-bold tabular-nums text-[#000066]">{value}</div>
    {hint ? <div className="text-[10px] text-slate-400 mt-0.5">{hint}</div> : null}
  </div>
);

const ChartCard: React.FC<{ title: string; children: React.ReactNode; note?: string; tall?: boolean }> = ({
  title,
  children,
  note,
  tall,
}) => (
  <div className="bg-white border border-slate-200 rounded-lg p-3 shadow-sm">
    <div className="flex items-center justify-between mb-2 gap-2">
      <div className="text-xs font-bold text-[#000066]">{title}</div>
      {note ? <div className="text-[10px] text-slate-400 font-mono">{note}</div> : null}
    </div>
    <div className={tall ? 'h-[320px]' : 'h-[280px]'}>{children}</div>
  </div>
);

const EventDrivenStudyView: React.FC = () => {
  const [payload, setPayload] = useState<Payload | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [mode, setMode] = useState<ModeKey>('orats');
  const [ticker, setTicker] = useState<string>('ALL');
  const [status, setStatus] = useState<StatusFilter>('INVERTED');
  const [showAlgo, setShowAlgo] = useState(false);
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [showExPostRe, setShowExPostRe] = useState(true);
  const [ieLookbackDays, setIeLookbackDays] = useState<number>(IE_LOOKBACK_DEFAULT);

  useEffect(() => {
    const ac = new AbortController();
    setLoading(true);
    setErr(null);
    fetch(PAYLOAD_URL, { signal: ac.signal })
      .then(async (r) => {
        if (!r.ok) throw new Error(`payload HTTP ${r.status}`);
        return r.json() as Promise<Payload>;
      })
      .then((d) => {
        if (ac.signal.aborted) return;
        setPayload(d);
        setMode(d.active_default === 'rule_5x' ? 'rule_5x' : 'orats');
      })
      .catch((e) => {
        if ((e as Error)?.name === 'AbortError' || ac.signal.aborted) return;
        setErr(String(e));
        setPayload(null);
      })
      .finally(() => {
        if (!ac.signal.aborted) setLoading(false);
      });
    return () => ac.abort();
  }, []);

  const modeData: ModePayload | null = useMemo(() => {
    if (!payload) return null;
    if (payload.modes?.[mode]) return payload.modes[mode] as ModePayload;
    // back-compat single-model payload
    return {
      label: payload.model?.active,
      description: undefined,
      report: payload.report,
      ticker_summary: payload.ticker_summary || [],
      panel: payload.panel || [],
      algorithms: payload.algorithms,
    };
  }, [payload, mode]);

  const tickers = useMemo(() => {
    if (!modeData) return [] as string[];
    return [...new Set(modeData.panel.map((r) => r.ticker))].sort();
  }, [modeData]);

  const filtered = useMemo(() => {
    if (!modeData) return [] as PanelRow[];
    return modeData.panel.filter((r) => {
      if (ticker !== 'ALL' && r.ticker !== ticker) return false;
      const inv = isInvertedOk(r.wls_status);
      const nonInv = !!r.wls_status && r.wls_status.includes('NON_INVERTED');
      if (status === 'INVERTED' && !inv) return false;
      if (status === 'NON_INVERTED' && !nonInv) return false;
      return true;
    });
  }, [modeData, ticker, status]);

  const okRows = useMemo(
    () =>
      filtered.filter(
        (r) =>
          isInvertedOk(r.wls_status) &&
          r.implied_earning_move != null &&
          r.realised_earning_move != null
      ),
    [filtered]
  );

  const selectedEvent = useMemo(() => {
    if (!okRows.length) return null as PanelRow | null;
    if (selectedKey) {
      const hit = okRows.find((r) => `${r.ticker}|${r.ead_date}` === selectedKey);
      if (hit) return hit;
    }
    const pool =
      ticker === 'ALL'
        ? okRows
        : okRows.filter((r) => r.ticker === ticker);
    const sorted = [...(pool.length ? pool : okRows)].sort((a, b) =>
      String(b.ead_date).localeCompare(String(a.ead_date))
    );
    return sorted[0] || null;
  }, [okRows, selectedKey, ticker]);

  useEffect(() => {
    // Reset selection when mode/ticker changes to latest OK event.
    setSelectedKey(null);
  }, [mode, ticker]);

  const kpis = useMemo(() => {
    const ie = okRows.map((r) => r.implied_earning_move as number);
    const re = okRows.map((r) => r.realised_earning_move as number);
    const erp = okRows.map((r) => r.earning_risk_premium as number);
    const sm = okRows.map((r) => r.std_move as number).filter((x) => Number.isFinite(x));
    return {
      n: okRows.length,
      meanIE: mean(ie),
      meanRE: mean(re),
      meanERP: mean(erp),
      win: erp.length ? erp.filter((x) => x > 0).length / erp.length : NaN,
      sigmaSm: stdev(sm),
    };
  }, [okRows]);

  useSyncAgentContext({
    viewName: 'EventDrivenStudyView',
    moduleTag: 'event_driven',
    activeRunId: null,
    focusTarget: selectedEvent
      ? `${selectedEvent.ticker}|${selectedEvent.ead_date}`
      : ticker !== 'ALL'
        ? ticker
        : null,
    activeParams: {
      mode,
      ticker_filter: ticker,
      // UI dropdown label — NOT the strip's wls_status field
      status_filter: status,
      status_filter_meaning:
        status === 'INVERTED'
          ? 'show strips with wls_status starting OK and without NON_INVERTED (is_inverted_ok_status)'
          : status === 'NON_INVERTED'
            ? 'show strips whose wls_status contains NON_INVERTED'
            : 'show all strips',
      selected_ticker: selectedEvent?.ticker ?? null,
      selected_ead: selectedEvent?.ead_date ?? null,
      selected_wls_status: selectedEvent?.wls_status ?? null,
    },
    kpiSummary: {
      loading,
      err: err || null,
      n_filtered: filtered.length,
      n_ok_rows: okRows.length,
      background_vol: selectedEvent?.background_vol ?? null,
      alpha_bg_var: selectedEvent?.alpha_bg_var ?? null,
      implied_earning_move: selectedEvent?.implied_earning_move ?? null,
      beta_jump_var: selectedEvent?.beta_jump_var ?? null,
      realised_earning_move: selectedEvent?.realised_earning_move ?? null,
      earning_risk_premium: selectedEvent?.earning_risk_premium ?? null,
      r_squared: selectedEvent?.r_squared ?? null,
      num_expiries: selectedEvent?.num_expiries ?? null,
      n_curve_points: selectedEvent?.curve_points?.length ?? null,
      sample_mean_IE: Number.isFinite(kpis.meanIE) ? kpis.meanIE : null,
      sample_mean_RE: Number.isFinite(kpis.meanRE) ? kpis.meanRE : null,
      sample_mean_ERP: Number.isFinite(kpis.meanERP) ? kpis.meanERP : null,
    },
  });

  const scatterIeRe = useMemo(
    () =>
      okRows.map((r) => {
        const ie = 100 * (r.implied_earning_move as number);
        const re = 100 * (r.realised_earning_move as number);
        return {
          x: re,
          y: ie,
          re,
          ie,
          erpPos: ie >= re,
          ticker: r.ticker,
          ead: String(r.ead_date).slice(0, 10),
        };
      }),
    [okRows]
  );

  const regimeData = useMemo(
    () =>
      filtered
        .filter(
          (r) =>
            isInvertedOk(r.wls_status) &&
            r.background_vol != null &&
            Number.isFinite(r.background_vol) &&
            r.implied_earning_move != null &&
            Number.isFinite(r.implied_earning_move)
        )
        .map((r) => {
          const bg = 100 * (r.background_vol as number);
          const ie = 100 * (r.implied_earning_move as number);
          const erp = r.earning_risk_premium;
          const erpPos = erp != null && Number.isFinite(erp) ? erp > 0 : null;
          return {
            x: bg,
            y: ie,
            bg,
            ie,
            erpPos,
            ticker: r.ticker,
            ead: String(r.ead_date).slice(0, 10),
            selected:
              selectedEvent != null &&
              r.ticker === selectedEvent.ticker &&
              String(r.ead_date).slice(0, 10) === String(selectedEvent.ead_date).slice(0, 10),
          };
        }),
    [filtered, selectedEvent]
  );
  const regimePos = useMemo(() => regimeData.filter((d) => d.erpPos === true), [regimeData]);
  const regimeNeg = useMemo(() => regimeData.filter((d) => d.erpPos === false), [regimeData]);
  const regimeUnk = useMemo(() => regimeData.filter((d) => d.erpPos == null), [regimeData]);

  const trackData = useMemo(() => {
    const pool =
      ticker === 'ALL'
        ? okRows.filter((r) => r.ticker === (selectedEvent?.ticker || okRows[0]?.ticker))
        : okRows.filter((r) => r.ticker === ticker);
    return [...pool]
      .sort((a, b) => String(a.ead_date).localeCompare(String(b.ead_date)))
      .map((r) => {
        const ie = 100 * (r.implied_earning_move as number);
        const re = 100 * (r.realised_earning_move as number);
        const erp = ie - re;
        return {
          d: String(r.ead_date).slice(0, 10),
          ie,
          re,
          erp,
          reFill: erp > 0 ? SLATE : ROSE,
        };
      });
  }, [okRows, ticker, selectedEvent]);

  const erpFocusTicker = useMemo(() => {
    if (ticker !== 'ALL') return ticker;
    return selectedEvent?.ticker || okRows[0]?.ticker || null;
  }, [ticker, selectedEvent, okRows]);

  const erpBars = useMemo(() => {
    // Scope to one ticker — ALL mixed EADs collided on the date axis (the bug).
    const rows = okRows
      .filter((r) => !erpFocusTicker || r.ticker === erpFocusTicker)
      .sort((a, b) => String(a.ead_date).localeCompare(String(b.ead_date)));
    return rows.map((r) => {
      const ead = String(r.ead_date).slice(0, 10);
      const ie = r.implied_earning_move;
      const re = r.realised_earning_move;
      const erp =
        r.earning_risk_premium != null && Number.isFinite(r.earning_risk_premium)
          ? 100 * (r.earning_risk_premium as number)
          : ie != null && re != null && Number.isFinite(ie) && Number.isFinite(re)
            ? 100 * ((ie as number) - (re as number))
            : NaN;
      return {
        key: `${r.ticker}|${ead}`,
        label: ead.slice(5), // MM-DD
        ead,
        ticker: r.ticker,
        erp,
        ie: ie != null && Number.isFinite(ie) ? 100 * (ie as number) : null,
        re: re != null && Number.isFinite(re) ? 100 * (re as number) : null,
        selected:
          selectedEvent != null &&
          r.ticker === selectedEvent.ticker &&
          ead === String(selectedEvent.ead_date).slice(0, 10),
      };
    });
  }, [okRows, erpFocusTicker, selectedEvent]);

  const postEventCrush = useMemo(() => {
    const pts = selectedEvent?.post_event_crush || [];
    return [...pts]
      .filter((p) => Number.isFinite(p.offset))
      .sort((a, b) => a.offset - b.offset)
      .map((p) => ({
        offset: p.offset,
        obs: String(p.obs_date || '').slice(0, 10),
        atm: p.atm_iv != null && Number.isFinite(p.atm_iv) ? 100 * p.atm_iv : null,
        rel: p.atm_iv_rel != null && Number.isFinite(p.atm_iv_rel) ? 100 * p.atm_iv_rel : null,
        exp: p.expiration ? String(p.expiration).slice(0, 10) : '',
        status: p.status || '',
      }));
  }, [selectedEvent]);

  const curveSeries = useMemo(() => {
    const pts = selectedEvent?.curve_points || [];
    return [...pts]
      .filter((p) => Number.isFinite(p.t_eff))
      .sort((a, b) => a.t_eff - b.t_eff)
      .map((p) => {
        const obs = 100 * p.obs_iv;
        const bg = 100 * p.bg_iv;
        const fit = 100 * p.fitted_iv;
        // Event vol contribution at this tenor: √max(fit² − bg², 0) ≡ √(Σ D_m β_m / T).
        const evtVar = Math.max((p.fitted_iv || 0) ** 2 - (p.bg_iv || 0) ** 2, 0);
        const eventVol = 100 * Math.sqrt(evtVar);
        return {
          // Category axis = expiration (ordered by t_eff). Keep t_eff for tooltip.
          exp: String(p.expiration).slice(5, 10), // MM-DD for readability
          expFull: String(p.expiration).slice(0, 10),
          tEff: p.t_eff,
          obs,
          bg,
          fit,
          eventVol: Number.isFinite(eventVol) ? eventVol : null,
          w: Math.max(p.weight || 1, 0.1),
        };
      });
  }, [selectedEvent]);

  /** Rule-5× waterfall in variance bps (×10,000); floating segments sum toward T1. */
  const waterfallBars = useMemo(() => {
    const b = selectedEvent?.bridge;
    if (!b) return [] as {
      name: string;
      base: number;
      rise: number;
      fill: string;
      share: number;
      bps: number;
    }[];
    const t0 = Number(b.total_var_T0) || 0;
    const bg = Number(b.bg_var_segment) || 0;
    const jump = Number(b.event_var_jump) || 0;
    const t1 = Number(b.total_var_T1) || 0;
    const toBps = (v: number) => 10000 * v;
    const share = (v: number) => (t1 > 0 ? (100 * v) / t1 : NaN);
    const t0b = toBps(t0);
    const bgb = toBps(bg);
    const jb = toBps(jump);
    const t1b = toBps(t1);
    return [
      { name: 'T0 Total', base: 0, rise: t0b, fill: MUTED, share: share(t0), bps: t0b },
      { name: 'Normal Diff', base: t0b, rise: bgb, fill: NAVY, share: share(bg), bps: bgb },
      { name: 'Event Jump', base: t0b + bgb, rise: jb, fill: GOLD, share: share(jump), bps: jb },
      { name: 'T1 Total', base: 0, rise: t1b, fill: SLATE, share: 100, bps: t1b },
    ];
  }, [selectedEvent]);

  const trajMaxLookback = useMemo(() => {
    const pts = selectedEvent?.ie_trajectory || [];
    if (!pts.length) return 0;
    return Math.max(0, ...pts.map((p) => (Number.isFinite(p.offset) ? -p.offset : 0)));
  }, [selectedEvent]);

  const effectiveIeLookback = useMemo(() => {
    if (trajMaxLookback <= 0) return ieLookbackDays;
    return Math.min(ieLookbackDays, trajMaxLookback);
  }, [ieLookbackDays, trajMaxLookback]);

  const ieEvolution = useMemo(() => {
    const pts = selectedEvent?.ie_trajectory || [];
    return [...pts]
      .filter((p) => Number.isFinite(p.offset) && p.offset >= -effectiveIeLookback)
      .sort((a, b) => a.offset - b.offset)
      .map((p) => ({
        offset: p.offset,
        obs: String(p.obs_date || '').slice(0, 10),
        ie: p.ie != null && Number.isFinite(p.ie) ? 100 * p.ie : null,
        bg: p.bg_vol != null && Number.isFinite(p.bg_vol) ? 100 * p.bg_vol : null,
        status: p.status || '',
      }));
  }, [selectedEvent, effectiveIeLookback]);

  const histRePct = useMemo(() => {
    if (!selectedEvent) return null as number | null;
    const fromRow = selectedEvent.hist_re_mean;
    if (fromRow != null && Number.isFinite(fromRow)) return 100 * fromRow;
    // Fallback: mean of prior same-ticker REs in this mode panel (ex-ante).
    const tkr = selectedEvent.ticker;
    const ead = String(selectedEvent.ead_date);
    const prior = (modeData?.panel || [])
      .filter((r) => r.ticker === tkr && String(r.ead_date) < ead)
      .map((r) => r.realised_earning_move)
      .filter((x): x is number => x != null && Number.isFinite(x));
    if (!prior.length) return null;
    return 100 * mean(prior.slice(-8));
  }, [selectedEvent, modeData]);

  const exPostRePct = useMemo(() => {
    const re = selectedEvent?.realised_earning_move;
    return re != null && Number.isFinite(re) ? 100 * re : null;
  }, [selectedEvent]);

  const crossMode = useMemo(() => {
    if (!payload?.modes || !selectedEvent) return null;
    const key = `${selectedEvent.ticker}|${String(selectedEvent.ead_date).slice(0, 10)}`;
    const find = (m: ModeKey) =>
      (payload.modes?.[m]?.panel || []).find(
        (r) => `${r.ticker}|${String(r.ead_date).slice(0, 10)}` === key
      );
    const orats = find('orats');
    const rule = find('rule_5x');
    const ieO = orats?.implied_earning_move;
    const ieR = rule?.implied_earning_move;
    if (ieO == null || ieR == null || !Number.isFinite(ieO) || !Number.isFinite(ieR)) return null;
    const gap = Math.abs(ieO - ieR);
    return {
      ieOrats: ieO,
      ieRule: ieR,
      gap,
      dislocation: gap > 0.015,
    };
  }, [payload, selectedEvent]);

  const summaryRows = useMemo(() => {
    if (!modeData) return [] as TickerSummary[];
    if (ticker === 'ALL') return modeData.ticker_summary;
    return modeData.ticker_summary.filter((r) => r.ticker === ticker);
  }, [modeData, ticker]);

  const formula =
    modeData?.description ||
    (mode === 'orats'
      ? 'σ²_ATM(T) = α_∞ + γ·T^(-0.5) + (1/T)·Σ D_m·β_m'
      : 's₁²T₁ = s₀²T₀ + s²(T₁−T₀−1/365) + (5s)²(1/365)');

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <div>
            <div className="text-sm font-bold text-[#000066] flex items-center gap-1.5">
              <CalendarClock className="w-4 h-4" /> Event Driven Study
            </div>
            <div className="text-[11px] text-slate-500">Dual-mode earnings IE vs RE (C2C)</div>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setShowAlgo((v) => !v)}
            className="text-[11px] px-2 py-1 rounded border border-slate-200 bg-white text-slate-600 hover:bg-slate-50 flex items-center gap-1"
          >
            <Info className="w-3.5 h-3.5" /> Formula Dict
          </button>
          <a
            href={HTML_URL}
            target="_blank"
            rel="noreferrer"
            className="text-[11px] px-2 py-1 rounded border border-slate-200 bg-white text-slate-600 hover:bg-slate-50 flex items-center gap-1"
          >
            <ExternalLink className="w-3.5 h-3.5" /> Static page
          </a>
        </div>
      </div>

      <div className="flex gap-1 p-1 bg-slate-100 rounded-lg w-fit">
        {(
          [
            ['orats', 'ORATS Multi-Event'],
            ['rule_5x', 'Rule-Based (5× Daily Vol)'],
          ] as const
        ).map(([k, label]) => (
          <button
            key={k}
            type="button"
            onClick={() => setMode(k)}
            className={`text-xs px-3 py-1.5 rounded-md font-bold transition ${
              mode === k ? 'bg-white text-[#000066] shadow-sm' : 'text-slate-500 hover:text-slate-700'
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      <div className="bg-[#000066]/[0.04] border border-[#000066]/20 rounded-lg px-3 py-2 text-[12px] text-[#000066] font-mono">
        {formula}
      </div>

      {showAlgo && modeData?.algorithms && (
        <div className="bg-slate-50 border border-slate-200 rounded-lg p-3 space-y-2 max-h-[240px] overflow-auto text-[11px]">
          {Object.entries(modeData.algorithms).map(([k, v]) => (
            <div key={k}>
              <span className="font-bold text-[#000066]">{k}: </span>
              <span className="text-slate-600">{v}</span>
            </div>
          ))}
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <label className="text-[11px] text-slate-500 font-bold">Ticker</label>
        <select
          className="text-xs border border-slate-200 rounded px-2 py-1 bg-white"
          value={ticker}
          onChange={(e) => setTicker(e.target.value)}
        >
          <option value="ALL">ALL</option>
          {tickers.map((t) => (
            <option key={t} value={t}>
              {t}
            </option>
          ))}
        </select>
        <label className="text-[11px] text-slate-500 font-bold ml-2">Status</label>
        <select
          className="text-xs border border-slate-200 rounded px-2 py-1 bg-white"
          value={status}
          onChange={(e) => setStatus(e.target.value as StatusFilter)}
        >
          <option value="INVERTED">OK Inverted Only</option>
          <option value="ALL">All</option>
          <option value="NON_INVERTED">Non-Inverted</option>
        </select>
        <button
          type="button"
          className="text-[11px] text-slate-500 underline"
          onClick={() => {
            setTicker('ALL');
            setStatus('INVERTED');
          }}
        >
          Reset
        </button>
        <div className="text-[10px] text-slate-400 font-mono ml-auto">
          {modeData?.n_tickers ?? '—'} tickers · {modeData?.n_events ?? '—'} events · gen{' '}
          {payload?.generated_at?.slice(0, 19) ?? '—'}
        </div>
      </div>

      {loading && (
        <div className="text-xs text-slate-400 py-10 text-center flex items-center justify-center gap-2">
          <span className="inline-block h-2 w-2 rounded-full bg-[#000066] animate-pulse" />
          Loading earnings ERP panel…
        </div>
      )}
      {err && (
        <div className="text-xs text-[#D20A10] bg-[#D20A10]/10 border border-[#D20A10]/20 rounded-lg px-3 py-2">{err}</div>
      )}

      {!loading && modeData && (
        <>
          <div className="flex flex-wrap gap-2">
            <Kpi label="Valid Events (N)" value={String(kpis.n)} hint={modeData.label} />
            <Kpi label="Mean IE" value={pct(kpis.meanIE)} hint={mode === 'rule_5x' ? '5s' : '√β₁'} />
            <Kpi label="Mean RE (C2C)" value={pct(kpis.meanRE)} hint="|ln S_t1/S_t0|" />
            <Kpi label="Mean ERP" value={pct(kpis.meanERP)} hint="IE − RE" />
            <Kpi label="Win Rate" value={pct(kpis.win, 1)} hint="ERP &gt; 0" />
            <Kpi label="σ(StdMove)" value={num(kpis.sigmaSm, 2)} hint="&lt;1 ⇒ rich" />
          </div>

          <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
            <ChartCard
              tall
              title={
                mode === 'orats'
                  ? `Term Structure · ${selectedEvent ? `${selectedEvent.ticker} ${String(selectedEvent.ead_date).slice(0, 10)}` : '—'}`
                  : `Variance Waterfall · ${selectedEvent ? `${selectedEvent.ticker} ${String(selectedEvent.ead_date).slice(0, 10)}` : '—'}`
              }
              note={
                mode === 'orats'
                  ? 'X=Expiration · Y=ATM IV% · Event Vol=√(fit²−bg²)'
                  : 'T0→T1 variance bridge · bps + % of T1'
              }
            >
              {mode === 'orats' ? (
                curveSeries.length ? (
                  <ResponsiveContainer width="100%" height="100%">
                    <ComposedChart data={curveSeries} margin={{ top: 28, right: 12, left: 8, bottom: 28 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                      <XAxis
                        dataKey="exp"
                        type="category"
                        tick={{ fontSize: 9, fill: AXIS }}
                        interval="preserveStartEnd"
                        minTickGap={8}
                        angle={-30}
                        textAnchor="end"
                        height={48}
                        label={{ value: 'Expiration (ordered by T_eff)', position: 'insideBottom', offset: -16, fontSize: 11, fill: AXIS, fontWeight: 600 }}
                      />
                      <YAxis
                        tick={{ fontSize: 10, fill: AXIS }}
                        unit="%"
                        width={48}
                        label={{ value: 'ATM IV %', angle: -90, position: 'insideLeft', offset: 4, fontSize: 11, fill: AXIS, fontWeight: 600 }}
                      />
                      <ZAxis dataKey="w" range={[36, 120]} />
                      <Tooltip
                        contentStyle={{ fontSize: 11 }}
                        formatter={(v: number, name: string) => [
                          v == null ? '—' : `${Number(v).toFixed(2)}%`,
                          name,
                        ]}
                        labelFormatter={(_, p) => {
                          const row = p?.[0]?.payload;
                          return row ? `${row.expFull} · T_eff=${Number(row.tEff).toFixed(3)}y` : '';
                        }}
                      />
                      <Legend verticalAlign="top" align="right" height={22} wrapperStyle={{ fontSize: 10 }} />
                      <Scatter name="Obs ATM IV" dataKey="obs" fill={NAVY} fillOpacity={0.8} />
                      <Line type="monotone" dataKey="bg" name="Bg IV" stroke={SLATE} strokeDasharray="5 4" dot={false} strokeWidth={1.8} />
                      <Line type="stepAfter" dataKey="fit" name="Fitted IV" stroke={GOLD} dot={false} strokeWidth={2} />
                      <Line
                        type="monotone"
                        dataKey="eventVol"
                        name="Event Vol"
                        stroke={ROSE}
                        strokeDasharray="2 3"
                        dot={{ r: 2.5, fill: ROSE, stroke: ROSE }}
                        strokeWidth={1.8}
                        connectNulls={false}
                      />
                    </ComposedChart>
                  </ResponsiveContainer>
                ) : (
                  <div className="h-full flex items-center justify-center text-xs text-slate-400">No curve_points for selection</div>
                )
              ) : waterfallBars.length ? (
                <div className="h-full flex flex-col">
                  <div className="text-[10px] text-slate-600 mb-1 leading-snug">
                    把 T1 总方差拆成：已在 T0 里的背景方差 → 跨事件窗口的背景增量 → 事件日 jump（= IE²）。柱顶 % 是该段占 T1 的比重。
                  </div>
                  <div className="text-[11px] text-[#000066] mb-1 font-mono font-bold">
                    Daily vol s={pct(selectedEvent?.s_daily_1d)} · Event 5s=
                    {pct(selectedEvent?.event_vol_5s ?? selectedEvent?.implied_earning_move)} · Y in
                    variance bps
                  </div>
                  <div className="flex-1 min-h-0">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={waterfallBars} margin={{ top: 28, right: 12, left: 8, bottom: 28 }}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                        <XAxis
                          dataKey="name"
                          tick={{ fontSize: 10, fill: AXIS }}
                          label={{
                            value: 'Variance bridge components',
                            position: 'insideBottom',
                            offset: -12,
                            fontSize: 11,
                            fill: AXIS,
                            fontWeight: 600,
                          }}
                        />
                        <YAxis
                          tick={{ fontSize: 10, fill: AXIS }}
                          width={52}
                          label={{
                            value: 'Variance (bps)',
                            angle: -90,
                            position: 'insideLeft',
                            offset: 4,
                            fontSize: 11,
                            fill: AXIS,
                            fontWeight: 600,
                          }}
                        />
                        <Tooltip
                          contentStyle={{ fontSize: 11 }}
                          formatter={(v: number, name: string, ctx: { payload?: { share?: number; bps?: number; name?: string } }) => {
                            if (name === 'base') return [null, null];
                            const share = ctx?.payload?.share;
                            const bps = ctx?.payload?.bps ?? v;
                            const shareTxt =
                              share != null && Number.isFinite(share) ? ` · ${share.toFixed(1)}% of T1` : '';
                            return [`${Number(bps).toFixed(1)} bps${shareTxt}`, ctx?.payload?.name || 'Component'];
                          }}
                        />
                        <Bar dataKey="base" stackId="wf" fill="transparent" legendType="none" isAnimationActive={false} />
                        <Bar dataKey="rise" stackId="wf" name="Variance bps" radius={[3, 3, 0, 0]}>
                          {waterfallBars.map((d, i) => (
                            <Cell key={i} fill={d.fill} />
                          ))}
                          <LabelList
                            dataKey="share"
                            position="top"
                            formatter={(v: number) => (v == null || !Number.isFinite(v) ? '' : `${v.toFixed(0)}%`)}
                            style={{ fontSize: 10, fill: AXIS, fontWeight: 600 }}
                          />
                        </Bar>
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                </div>
              ) : (
                <div className="h-full flex items-center justify-center text-xs text-slate-400">No bridge for selection</div>
              )}
            </ChartCard>

            <ChartCard title="Vol Regime · BgVol vs IE" note="navy ERP&gt;0 · red ERP≤0 · gold=selected">
              {regimeData.length ? (
                <ResponsiveContainer width="100%" height="100%">
                  <ScatterChart margin={{ top: 28, right: 12, left: 10, bottom: 32 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                    <XAxis
                      type="number"
                      dataKey="x"
                      name="BgVol"
                      unit="%"
                      domain={[0, 'auto']}
                      allowDataOverflow={false}
                      tick={{ fontSize: 10, fill: AXIS }}
                      label={{ value: 'BgVol % (annualized)', position: 'insideBottom', offset: -14, fontSize: 11, fill: AXIS, fontWeight: 600 }}
                    />
                    <YAxis
                      type="number"
                      dataKey="y"
                      name="IE"
                      unit="%"
                      domain={[0, 'auto']}
                      allowDataOverflow={false}
                      width={52}
                      tick={{ fontSize: 10, fill: AXIS }}
                      label={{ value: 'IE %', angle: -90, position: 'insideLeft', offset: 6, fontSize: 11, fill: AXIS, fontWeight: 600 }}
                    />
                    <Tooltip
                      contentStyle={{ fontSize: 11 }}
                      cursor={{ strokeDasharray: '3 3' }}
                      formatter={(v: number, name: string) => {
                        const label = name === 'BgVol' || name === 'x' ? 'BgVol' : 'IE';
                        return [`${Number(v).toFixed(2)}%`, label];
                      }}
                      labelFormatter={(_, p) => {
                        const row = p?.[0]?.payload;
                        return row ? `${row.ticker} · ${row.ead}` : '';
                      }}
                    />
                    <Legend verticalAlign="top" align="right" height={22} wrapperStyle={{ fontSize: 10 }} />
                    {regimePos.length ? (
                      <Scatter name="ERP > 0" data={regimePos} fill={NAVY} fillOpacity={0.8} isAnimationActive={false} />
                    ) : null}
                    {regimeNeg.length ? (
                      <Scatter name="ERP ≤ 0" data={regimeNeg} fill={ROSE} fillOpacity={0.85} isAnimationActive={false} />
                    ) : null}
                    {regimeUnk.length ? (
                      <Scatter name="ERP n/a" data={regimeUnk} fill={MUTED} fillOpacity={0.7} isAnimationActive={false} />
                    ) : null}
                    {regimeData.some((d) => d.selected) ? (
                      <Scatter
                        name="Selected"
                        data={regimeData.filter((d) => d.selected)}
                        fill={GOLD}
                        fillOpacity={1}
                        isAnimationActive={false}
                      />
                    ) : null}
                  </ScatterChart>
                </ResponsiveContainer>
              ) : (
                <div className="h-full flex items-center justify-center text-xs text-slate-400">No regime points for filter</div>
              )}
            </ChartCard>

            <ChartCard
              title={`Quarterly Track · ${trackData.length ? (ticker === 'ALL' ? selectedEvent?.ticker : ticker) : '—'}`}
              note="Grouped bars · IE navy · RE slate/rose"
            >
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={trackData} margin={{ top: 28, right: 12, left: 8, bottom: 28 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis
                    dataKey="d"
                    tick={{ fontSize: 10, fill: AXIS }}
                    minTickGap={20}
                    label={{ value: 'Earnings date', position: 'insideBottom', offset: -12, fontSize: 11, fill: AXIS, fontWeight: 600 }}
                  />
                  <YAxis
                    tick={{ fontSize: 10, fill: AXIS }}
                    unit="%"
                    width={44}
                    label={{ value: 'Move %', angle: -90, position: 'insideLeft', offset: 4, fontSize: 11, fill: AXIS, fontWeight: 600 }}
                  />
                  <Tooltip
                    contentStyle={{ fontSize: 11 }}
                    formatter={(v: number, name: string, ctx: { payload?: { erp?: number } }) => {
                      const erp = ctx?.payload?.erp;
                      const erpTxt =
                        erp != null && Number.isFinite(erp) ? ` · ERP ${erp >= 0 ? '+' : ''}${erp.toFixed(2)}%` : '';
                      return [`${Number(v).toFixed(2)}%${name === 'IE %' ? erpTxt : ''}`, name];
                    }}
                  />
                  <Legend verticalAlign="top" align="right" height={22} wrapperStyle={{ fontSize: 10 }} />
                  <Bar dataKey="ie" name="IE %" fill={NAVY} radius={[2, 2, 0, 0]} maxBarSize={16} />
                  <Bar dataKey="re" name="RE %" radius={[2, 2, 0, 0]} maxBarSize={16}>
                    {trackData.map((d, i) => (
                      <Cell key={i} fill={d.reFill} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </ChartCard>

            <ChartCard title="IE vs RE (C2C) %" note="X=RE · Y=IE">
              <ResponsiveContainer width="100%" height="100%">
                <ScatterChart margin={{ top: 28, right: 12, left: 10, bottom: 32 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis
                    type="number"
                    dataKey="x"
                    name="RE"
                    unit="%"
                    domain={[0, 'auto']}
                    tick={{ fontSize: 10, fill: AXIS }}
                    label={{ value: 'RE (C2C) %', position: 'insideBottom', offset: -14, fontSize: 11, fill: AXIS, fontWeight: 600 }}
                  />
                  <YAxis
                    type="number"
                    dataKey="y"
                    name="IE"
                    unit="%"
                    domain={[0, 'auto']}
                    width={52}
                    tick={{ fontSize: 10, fill: AXIS }}
                    label={{ value: 'IE %', angle: -90, position: 'insideLeft', offset: 6, fontSize: 11, fill: AXIS, fontWeight: 600 }}
                  />
                  <Tooltip contentStyle={{ fontSize: 11 }} cursor={{ strokeDasharray: '3 3' }} />
                  <Legend verticalAlign="top" align="right" height={22} wrapperStyle={{ fontSize: 10 }} />
                  <ReferenceLine
                    segment={[
                      { x: 0, y: 0 },
                      {
                        x: Math.max(40, ...scatterIeRe.map((d) => d.re), 0),
                        y: Math.max(40, ...scatterIeRe.map((d) => d.ie), 0),
                      },
                    ]}
                    stroke={MUTED}
                    strokeDasharray="4 4"
                    ifOverflow="extendDomain"
                  />
                  <Scatter
                    name="ERP ≥ 0"
                    data={scatterIeRe.filter((d) => d.erpPos)}
                    fill={NAVY}
                    fillOpacity={0.75}
                    isAnimationActive={false}
                  />
                  <Scatter
                    name="ERP &lt; 0"
                    data={scatterIeRe.filter((d) => !d.erpPos)}
                    fill={ROSE}
                    fillOpacity={0.85}
                    isAnimationActive={false}
                  />
                </ScatterChart>
              </ResponsiveContainer>
            </ChartCard>
          </div>

          <ChartCard
            tall
            title={`IE Evolution · ${selectedEvent ? `${selectedEvent.ticker} ${String(selectedEvent.ead_date).slice(0, 10)}` : '—'}`}
            note={`X=days to t0 · window=${effectiveIeLookback}d (avail ${trajMaxLookback})`}
          >
            {ieEvolution.length ? (
              <div className="h-full flex flex-col">
                <div className="flex items-center justify-end flex-wrap gap-3 mb-1">
                  <div className="flex items-center gap-1">
                    <span className="text-[10px] text-slate-500">Lookback</span>
                    <div className="flex gap-0.5 p-0.5 bg-slate-100 rounded">
                      {IE_LOOKBACK_OPTIONS.map((opt) => {
                        const truncated = trajMaxLookback > 0 && opt.days > trajMaxLookback;
                        const active = ieLookbackDays === opt.days;
                        return (
                          <button
                            key={opt.days}
                            type="button"
                            title={
                              truncated
                                ? `${opt.label} · payload has ${trajMaxLookback}d — showing max available`
                                : `${opt.label} · ${opt.days} trading days`
                            }
                            onClick={() => setIeLookbackDays(opt.days)}
                            className={`text-[10px] px-1.5 py-0.5 rounded ${
                              active
                                ? 'bg-white text-[#000066] shadow-sm font-bold'
                                : 'text-slate-500 hover:text-slate-700'
                            }`}
                          >
                            {opt.label}
                            {truncated && active ? '*' : ''}
                          </button>
                        );
                      })}
                    </div>
                    {trajMaxLookback > 0 && ieLookbackDays > trajMaxLookback ? (
                      <span className="text-[10px] text-[#000066]">avail {trajMaxLookback}d</span>
                    ) : null}
                  </div>
                  <label className="text-[10px] text-slate-500 flex items-center gap-1 cursor-pointer">
                    <input
                      type="checkbox"
                      className="accent-[#000066]"
                      checked={showExPostRe}
                      onChange={(e) => setShowExPostRe(e.target.checked)}
                    />
                    Show Ex-Post RE
                  </label>
                </div>
                <div className="flex-1 min-h-0">
                  <ResponsiveContainer width="100%" height="100%">
                    <ComposedChart data={ieEvolution} margin={{ top: 20, right: 48, left: 8, bottom: 28 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                      <XAxis
                        dataKey="offset"
                        type="number"
                        domain={[-effectiveIeLookback, 0]}
                        tick={{ fontSize: 10, fill: AXIS }}
                        label={{
                          value: 'Trading days to t0',
                          position: 'insideBottom',
                          offset: -12,
                          fontSize: 11,
                          fill: AXIS,
                          fontWeight: 600,
                        }}
                      />
                      <YAxis
                        yAxisId="ie"
                        tick={{ fontSize: 10, fill: AXIS }}
                        unit="%"
                        width={48}
                        label={{
                          value: 'IE %',
                          angle: -90,
                          position: 'insideLeft',
                          offset: 4,
                          fontSize: 11,
                          fill: AXIS,
                          fontWeight: 600,
                        }}
                      />
                      <YAxis
                        yAxisId="bg"
                        orientation="right"
                        tick={{ fontSize: 10, fill: SLATE }}
                        unit="%"
                        width={48}
                        label={{
                          value: 'BgVol %',
                          angle: 90,
                          position: 'insideRight',
                          offset: 4,
                          fontSize: 11,
                          fill: SLATE,
                          fontWeight: 600,
                        }}
                      />
                      <Tooltip
                        contentStyle={{ fontSize: 11 }}
                        formatter={(v: number, name: string) => [
                          v == null || !Number.isFinite(v) ? '—' : `${Number(v).toFixed(2)}%`,
                          name,
                        ]}
                        labelFormatter={(_, p) => {
                          const row = p?.[0]?.payload;
                          return row
                            ? `offset=${row.offset} · ${row.obs}${row.status ? ` · ${row.status}` : ''}`
                            : '';
                        }}
                      />
                      <Legend verticalAlign="top" align="right" height={22} wrapperStyle={{ fontSize: 10 }} />
                      <ReferenceLine yAxisId="ie" x={0} stroke={MUTED} strokeDasharray="3 3" />
                      {histRePct != null ? (
                        <ReferenceLine
                          yAxisId="ie"
                          y={histRePct}
                          stroke={GOLD}
                          strokeDasharray="2 4"
                          label={{
                            value: `Hist 8Q RE ${histRePct.toFixed(1)}%`,
                            position: 'insideTopLeft',
                            fill: GOLD,
                            fontSize: 10,
                          }}
                        />
                      ) : null}
                      {showExPostRe && exPostRePct != null ? (
                        <ReferenceLine
                          yAxisId="ie"
                          y={exPostRePct}
                          stroke={ROSE}
                          strokeDasharray="6 3"
                          label={{
                            value: `Ex-Post RE ${exPostRePct.toFixed(1)}%`,
                            position: 'insideBottomLeft',
                            fill: ROSE,
                            fontSize: 10,
                          }}
                        />
                      ) : null}
                      <Line
                        yAxisId="ie"
                        type="monotone"
                        dataKey="ie"
                        name="IE %"
                        stroke={NAVY}
                        strokeWidth={2.2}
                        connectNulls={false}
                        dot={{ r: 3.5, fill: GOLD, stroke: NAVY }}
                      />
                      <Line
                        yAxisId="bg"
                        type="monotone"
                        dataKey="bg"
                        name="BgVol %"
                        stroke={SLATE}
                        strokeDasharray="5 4"
                        strokeWidth={1.6}
                        connectNulls={false}
                        dot={false}
                      />
                    </ComposedChart>
                  </ResponsiveContainer>
                </div>
              </div>
            ) : (
              <div className="h-full flex items-center justify-center text-xs text-slate-400">
                No ie_trajectory for selection
              </div>
            )}
          </ChartCard>

          <ChartCard
            title={`ERP (IE − RE) · ${erpFocusTicker || '—'}`}
            note="One ticker · click bar to select · navy ERP≥0"
          >
            {erpBars.length ? (
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={erpBars} margin={{ top: 20, right: 12, left: 8, bottom: 36 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis
                    dataKey="label"
                    tick={{ fontSize: 10, fill: AXIS }}
                    minTickGap={12}
                    label={{
                      value: `${erpFocusTicker || ''} earnings date (MM-DD)`,
                      position: 'insideBottom',
                      offset: -18,
                      fontSize: 11,
                      fill: AXIS,
                      fontWeight: 600,
                    }}
                  />
                  <YAxis
                    tick={{ fontSize: 10, fill: AXIS }}
                    width={44}
                    unit="%"
                    label={{ value: 'ERP %', angle: -90, position: 'insideLeft', offset: 4, fontSize: 11, fill: AXIS, fontWeight: 600 }}
                  />
                  <Tooltip
                    contentStyle={{ fontSize: 11 }}
                    formatter={(v: number, name: string) => [
                      v == null || !Number.isFinite(v) ? '—' : `${Number(v).toFixed(2)}%`,
                      name,
                    ]}
                    labelFormatter={(_, p) => {
                      const row = p?.[0]?.payload;
                      return row ? `${row.ticker} · ${row.ead}` : '';
                    }}
                  />
                  <ReferenceLine y={0} stroke={MUTED} />
                  <Bar
                    dataKey="erp"
                    name="ERP %"
                    maxBarSize={18}
                    radius={[2, 2, 0, 0]}
                    cursor="pointer"
                    onClick={(data) => {
                      const row = (data as { payload?: { key?: string } })?.payload;
                      if (row?.key) setSelectedKey(row.key);
                    }}
                  >
                    {erpBars.map((d) => (
                      <Cell
                        key={d.key}
                        fill={d.selected ? GOLD : Number.isFinite(d.erp) && d.erp >= 0 ? NAVY : ROSE}
                        stroke={d.selected ? NAVY : undefined}
                        strokeWidth={d.selected ? 1.5 : 0}
                      />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            ) : (
              <div className="h-full flex items-center justify-center text-xs text-slate-400">
                No ERP rows for {erpFocusTicker || 'selection'}
              </div>
            )}
          </ChartCard>

          <ChartCard
            tall
            title={`Post-event Crush · ${selectedEvent ? `${selectedEvent.ticker} ${String(selectedEvent.ead_date).slice(0, 10)}` : '—'}`}
            note={
              selectedEvent?.crush_anchor_expiration
                ? `Straddle exp ${String(selectedEvent.crush_anchor_expiration).slice(0, 10)} · ATM & vs t0`
                : 'Fixed post-event expiry ATM around t0'
            }
          >
            {postEventCrush.length ? (
              <ResponsiveContainer width="100%" height="100%">
                <ComposedChart data={postEventCrush} margin={{ top: 20, right: 48, left: 8, bottom: 28 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis
                    dataKey="offset"
                    type="number"
                    domain={['dataMin', 'dataMax']}
                    tick={{ fontSize: 10, fill: AXIS }}
                    label={{
                      value: 'Trading days from t0 (0=t0, >0 post-event)',
                      position: 'insideBottom',
                      offset: -12,
                      fontSize: 11,
                      fill: AXIS,
                      fontWeight: 600,
                    }}
                  />
                  <YAxis
                    yAxisId="atm"
                    tick={{ fontSize: 10, fill: AXIS }}
                    unit="%"
                    width={48}
                    label={{
                      value: 'Straddle ATM %',
                      angle: -90,
                      position: 'insideLeft',
                      offset: 4,
                      fontSize: 11,
                      fill: AXIS,
                      fontWeight: 600,
                    }}
                  />
                  <YAxis
                    yAxisId="rel"
                    orientation="right"
                    tick={{ fontSize: 10, fill: SLATE }}
                    unit="%"
                    width={48}
                    label={{
                      value: 'ATM / ATM(t0) %',
                      angle: 90,
                      position: 'insideRight',
                      offset: 4,
                      fontSize: 11,
                      fill: SLATE,
                      fontWeight: 600,
                    }}
                  />
                  <Tooltip
                    contentStyle={{ fontSize: 11 }}
                    formatter={(v: number, name: string) => [
                      v == null || !Number.isFinite(v) ? '—' : `${Number(v).toFixed(2)}%`,
                      name,
                    ]}
                    labelFormatter={(_, p) => {
                      const row = p?.[0]?.payload;
                      return row
                        ? `offset=${row.offset} · ${row.obs}${row.exp ? ` · exp ${row.exp}` : ''}${
                            row.status ? ` · ${row.status}` : ''
                          }`
                        : '';
                    }}
                  />
                  <Legend verticalAlign="top" align="right" height={22} wrapperStyle={{ fontSize: 10 }} />
                  <ReferenceLine yAxisId="atm" x={0} stroke={MUTED} strokeDasharray="3 3" />
                  <ReferenceLine yAxisId="rel" y={100} stroke={GOLD} strokeDasharray="2 4" />
                  <Line
                    yAxisId="atm"
                    type="monotone"
                    dataKey="atm"
                    name="Straddle ATM %"
                    stroke={NAVY}
                    strokeWidth={2.2}
                    connectNulls={false}
                    dot={{ r: 3.5, fill: GOLD, stroke: NAVY }}
                  />
                  <Line
                    yAxisId="rel"
                    type="monotone"
                    dataKey="rel"
                    name="ATM / t0 %"
                    stroke={SLATE}
                    strokeDasharray="5 4"
                    strokeWidth={1.6}
                    connectNulls={false}
                    dot={false}
                  />
                </ComposedChart>
              </ResponsiveContainer>
            ) : (
              <div className="h-full flex items-center justify-center text-xs text-slate-400">
                No post_event_crush for selection — enrich payload to populate
              </div>
            )}
          </ChartCard>

          <div className="bg-white border border-slate-200 rounded-lg p-3 shadow-sm space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-xs font-bold text-[#000066]">Event Panel · click row to inspect</h3>
              {crossMode ? (
                <div className="flex items-center gap-2 text-[11px]">
                  <span className="px-2 py-0.5 rounded border border-slate-200 bg-slate-50 tabular-nums">
                    ORATS IE <span className="font-bold text-[#000066]">{pct(crossMode.ieOrats)}</span>
                  </span>
                  <span className="px-2 py-0.5 rounded border border-slate-200 bg-slate-50 tabular-nums">
                    Rule 5× IE <span className="font-bold text-[#000066]">{pct(crossMode.ieRule)}</span>
                  </span>
                  <span
                    className={`px-2 py-0.5 rounded font-bold ${
                      crossMode.dislocation
                        ? 'bg-[#D20A10]/10 text-[#D20A10] border border-[#D20A10]/20'
                        : 'bg-[#000066]/5 text-[#000066] border border-[#000066]/20'
                    }`}
                  >
                    {crossMode.dislocation
                      ? `Front-End Dislocation · Δ ${(100 * crossMode.gap).toFixed(1)}%`
                      : `Aligned · Δ ${(100 * crossMode.gap).toFixed(1)}%`}
                  </span>
                </div>
              ) : selectedEvent ? (
                <span className="text-[10px] text-slate-400">Cross-mode IE unavailable for selection</span>
              ) : null}
            </div>
            <div className="overflow-auto max-h-[380px] border border-slate-100 rounded-md">
              <table className="w-full text-[11px] whitespace-nowrap min-w-[1100px]">
                <thead className="bg-slate-50 sticky top-0">
                  <tr className="text-right text-slate-500">
                    {(mode === 'orats'
                      ? ['Ticker', 'EAD', 'Timing', 'IE', 'RE', 'ERP', 'BgVol', 'α∞', 'γ', 'Nexp', 'EADs', 'R²', 'Status']
                      : ['Ticker', 'EAD', 'Timing', 'IE(5s)', 'RE', 'ERP', 'BgVol', 's0', 's1', 'T0', 'T1', 's_1d', 'Status']
                    ).map((h, i) => (
                      <th key={h} className={`px-2 py-1.5 font-bold ${i < 3 ? 'text-left' : ''}`}>
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {[...filtered]
                    .sort((a, b) => String(b.ead_date).localeCompare(String(a.ead_date)))
                    .map((r, i) => {
                      const key = `${r.ticker}|${r.ead_date}`;
                      const active = selectedEvent && `${selectedEvent.ticker}|${selectedEvent.ead_date}` === key;
                      return (
                        <tr
                          key={`${key}-${i}`}
                          className={`border-t border-slate-100 cursor-pointer ${active ? 'bg-[#FFF100]/40' : 'hover:bg-slate-50'}`}
                          onClick={() => setSelectedKey(key)}
                        >
                          <td className="px-2 py-1.5 text-left font-bold text-[#000066]">{r.ticker}</td>
                          <td className="px-2 py-1.5 text-left font-mono">{String(r.ead_date).slice(0, 10)}</td>
                          <td className="px-2 py-1.5 text-left">{r.ead_timing ?? '—'}</td>
                          <td className="px-2 py-1.5 text-right tabular-nums">{pct(r.implied_earning_move)}</td>
                          <td className="px-2 py-1.5 text-right tabular-nums">{pct(r.realised_earning_move)}</td>
                          <td
                            className={`px-2 py-1.5 text-right tabular-nums font-bold ${
                              (r.earning_risk_premium ?? 0) < 0 ? 'text-[#D20A10]' : 'text-[#000066]'
                            }`}
                          >
                            {pct(r.earning_risk_premium)}
                          </td>
                          <td className="px-2 py-1.5 text-right tabular-nums">{pct(r.background_vol)}</td>
                          {mode === 'orats' ? (
                            <>
                              <td className="px-2 py-1.5 text-right tabular-nums">{num(r.alpha_inf, 4)}</td>
                              <td className="px-2 py-1.5 text-right tabular-nums">{num(r.gamma_slope, 4)}</td>
                              <td className="px-2 py-1.5 text-right tabular-nums">{r.num_expiries ?? '—'}</td>
                              <td className="px-2 py-1.5 text-right tabular-nums">{r.num_events_covered ?? r.upcoming_eads?.length ?? '—'}</td>
                              <td className="px-2 py-1.5 text-right tabular-nums">{num(r.r_squared, 3)}</td>
                            </>
                          ) : (
                            <>
                              <td className="px-2 py-1.5 text-right tabular-nums">{pct(r.s0)}</td>
                              <td className="px-2 py-1.5 text-right tabular-nums">{pct(r.s1)}</td>
                              <td className="px-2 py-1.5 text-right tabular-nums">{num(r.T0, 4)}</td>
                              <td className="px-2 py-1.5 text-right tabular-nums">{num(r.T1, 4)}</td>
                              <td className="px-2 py-1.5 text-right tabular-nums">{pct(r.s_daily_1d)}</td>
                            </>
                          )}
                          <td className="px-2 py-1.5 text-left">
                            <span
                              className={`px-1.5 py-0.5 rounded text-[10px] font-bold ${
                                isInvertedOk(r.wls_status)
                                  ? 'bg-[#000066]/5 text-[#000066]'
                                  : r.wls_status?.includes('NON_INVERTED')
                                    ? 'bg-[#FFF100]/40 text-[#000066]'
                                    : 'bg-[#D20A10]/10 text-[#D20A10]'
                              }`}
                            >
                              {r.wls_status ?? '—'}
                            </span>
                          </td>
                        </tr>
                      );
                    })}
                </tbody>
              </table>
            </div>
          </div>

          <div className="bg-white border border-slate-200 rounded-lg p-3 shadow-sm space-y-2">
            <h3 className="text-xs font-bold text-[#000066]">Ticker Summary</h3>
            <div className="overflow-auto max-h-[280px] border border-slate-100 rounded-md">
              <table className="w-full text-[11px] whitespace-nowrap">
                <thead className="bg-slate-50 sticky top-0">
                  <tr className="text-right text-slate-500">
                    {['Ticker', 'N', 'OK', 'Mean IE', 'Mean RE', 'Mean ERP', 'Win', 'Mean R²', 'σ(Std)'].map((h, i) => (
                      <th key={h} className={`px-2 py-1.5 font-bold ${i === 0 ? 'text-left' : ''}`}>
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {summaryRows.map((r) => (
                    <tr
                      key={r.ticker}
                      className="border-t border-slate-100 hover:bg-slate-50 cursor-pointer"
                      onClick={() => setTicker(r.ticker)}
                    >
                      <td className="px-2 py-1.5 text-left font-bold text-[#000066]">{r.ticker}</td>
                      <td className="px-2 py-1.5 text-right tabular-nums">{r.n_events}</td>
                      <td className="px-2 py-1.5 text-right tabular-nums">{r.n_ok}</td>
                      <td className="px-2 py-1.5 text-right tabular-nums">{pct(r.mean_implied_earning_move)}</td>
                      <td className="px-2 py-1.5 text-right tabular-nums">{pct(r.mean_realised_earning_move)}</td>
                      <td
                        className={`px-2 py-1.5 text-right tabular-nums font-bold ${
                          (r.mean_earning_risk_premium ?? 0) < 0 ? 'text-[#D20A10]' : 'text-[#000066]'
                        }`}
                      >
                        {pct(r.mean_earning_risk_premium)}
                      </td>
                      <td className="px-2 py-1.5 text-right tabular-nums">{pct(r.win_rate, 1)}</td>
                      <td className="px-2 py-1.5 text-right tabular-nums">{num(r.mean_r2, 3)}</td>
                      <td className="px-2 py-1.5 text-right tabular-nums">{num(r.std_std_move, 2)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="text-[10px] text-slate-400 font-mono">
            {payload?.universe_note} · mean IE {pct(modeData.report?.full_sample?.mean_implied_earning_move as number)} ·
            win {pct(modeData.report?.full_sample?.win_rate as number, 1)}
          </div>
        </>
      )}
    </div>
  );
};

export default EventDrivenStudyView;
