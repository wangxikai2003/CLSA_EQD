import React, { useEffect, useMemo, useState } from 'react';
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
  ReferenceLine,
  Cell,
} from 'recharts';
import { CalendarClock, ExternalLink, Info } from 'lucide-react';

const PAYLOAD_URL = '/event-driven/dashboard_payload.json';
const HTML_URL = '/event-driven/earnings_vrp_dashboard.html';

type StatusFilter = 'INVERTED' | 'ALL' | 'NON_INVERTED';

interface PanelRow {
  ticker: string;
  ead_date: string;
  ead_timing?: string;
  t0?: string;
  t1?: string;
  wls_status?: string;
  implied_earning_move?: number | null;
  realised_earning_move?: number | null;
  realised_idio_move?: number | null;
  earning_risk_premium?: number | null;
  surprise_ratio?: number | null;
  std_move?: number | null;
  background_vol?: number | null;
  alpha_bg_var?: number | null;
  beta_jump_var?: number | null;
  beta_tstat?: number | null;
  r_squared?: number | null;
  num_expiries?: number | null;
  delta_t_eff?: number | null;
  alpha_floor_hit?: boolean;
  calendar_source?: string;
}

interface TickerSummary {
  ticker: string;
  n_events: number;
  n_ok: number;
  mean_implied_earning_move?: number | null;
  mean_realised_earning_move?: number | null;
  mean_earning_risk_premium?: number | null;
  win_rate?: number | null;
  mean_background_vol?: number | null;
  mean_r2?: number | null;
  std_std_move?: number | null;
}

interface Payload {
  generated_at?: string;
  universe_note?: string;
  n_tickers?: number;
  n_events?: number;
  model?: { active?: string; coming_soon?: string[] };
  report?: {
    full_sample?: Record<string, number | null | undefined>;
    inverted_only?: boolean;
  };
  ticker_summary: TickerSummary[];
  panel: PanelRow[];
  algorithms?: Record<string, string>;
}

const NAVY = '#000066';
const GOLD = '#EAB308';
const MUTED = '#94a3b8';
const ROSE = '#dc2626';

const GLOSSARY: { group: string; rows: { term: string; formula: string }[] }[] = [
  {
    group: 'Status Filters',
    rows: [
      {
        term: 'OK Inverted Only',
        formula:
          'Default. Keeps successful inverted strips (OK / OK_TWO_POINT, optionally +ALPHA_FLOOR_HIT). Excludes OK_NON_INVERTED and fit failures so zero-IE events do not bias mean ERP / Win Rate.',
      },
      {
        term: 'OK_NON_INVERTED',
        formula:
          'Bounded WLS yields β̂≤0 ⇒ IE=0. Surprise is NaN (never 0 or ∞). Excluded from default aggregates.',
      },
      {
        term: 'ALPHA_FLOOR_HIT',
        formula:
          'Background variance α̂ hit the floor 0.05² (BgVol ≥ 5%). Flags leverage-seesaw protection.',
      },
      {
        term: 'Win Rate (Short Vol)',
        formula: 'P(ERP > 0) = P(IE > RE) among inverted OK events.',
      },
    ],
  },
  {
    group: 'Event Window Alignment',
    rows: [
      { term: 'EAD', formula: 'Earnings announcement date (calendar day).' },
      {
        term: 'Timing',
        formula: 'BMO = before the open (09:30 ET); AMC = after the close (16:00 ET).',
      },
      {
        term: 't0 / t1',
        formula:
          'C2C endpoints. AMC: t0=EAD, t1=next session. BMO: t0=prior session, t1=EAD. Expiration timestamps are anchored at 16:00 ET so BMO on an expiry Friday still gets D=1.',
      },
    ],
  },
  {
    group: 'Implied Earning Move (ex-ante strip)',
    rows: [
      {
        term: 'Bounded WLS',
        formula:
          'σ²_ATM(T) = α + β·(D/T_eff). Weighted least squares with α≥0.05² (annualized) and β≥0 via scipy.optimize.lsq_linear.',
      },
      {
        term: 'IE / implied_earning_move',
        formula: '√max(β̂, 0). Single-event expected jump stdev stripped from the ATM term structure.',
      },
      {
        term: 'Alpha (α) / alpha_bg_var',
        formula:
          'Annualized background (clean diffusive) variance — WLS intercept. Inputs σ²_ATM and T_eff are already annualized; there is no /252 inside the regression.',
      },
      {
        term: 'Beta (β) / beta_jump_var',
        formula: 'Single-event jump variance (WLS slope). Not the equity–SPY beta.',
      },
      {
        term: 'BgVol / background_vol',
        formula: '√max(α̂, 0). Annualized clean volatility stripped of the earnings jump.',
      },
      { term: 'β-t / R² / N_exp', formula: 'Slope t-stat, fit R², and number of expiries in the regression.' },
    ],
  },
  {
    group: 'Realised Move & Risk Premium (ex-post)',
    rows: [
      {
        term: 'RE / realised_earning_move',
        formula: 'r = ln(adj_close_t1 / adj_close_t0); RE = |r| across the aligned C2C window.',
      },
      {
        term: 'RE (Idio) / realised_idio_move',
        formula: '|r − β_SPY·r_SPY|; β_SPY = 60-day OLS vs SPY ending at t0.',
      },
      {
        term: 'ERP / earning_risk_premium',
        formula: 'IE − RE. Positive ⇒ ex-ante overpricing / favorable to short event vol.',
      },
      {
        term: 'Surprise',
        formula: 'RE / IE. NaN if IE ≤ 1e−6. Values > 1 mean realised exceeded implied.',
      },
      {
        term: 'StdMove',
        formula:
          'r / √(IE² + max(α̂,0)·ΔT_eff(t0,t1)), where ΔT_eff is effective variance time from t0 close to t1 close (replaces hardcoded /252). Sample σ(StdMove)<1 validates positive ERP.',
      },
      {
        term: 'IE / Hist RE',
        formula: 'IE / hist_re_mean over up to 8 prior quarters (min 4) for the same ticker.',
      },
    ],
  },
];

const isInvertedOk = (s?: string | null) =>
  !!s && s.startsWith('OK') && !s.includes('NON_INVERTED');

const pct = (x: number | null | undefined, d = 2) =>
  x == null || !Number.isFinite(x) ? '—' : `${(100 * x).toFixed(d)}%`;
const num = (x: number | null | undefined, d = 3) =>
  x == null || !Number.isFinite(x) ? '—' : Number(x).toFixed(d);

const mean = (xs: number[]) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : NaN);
const stdev = (xs: number[]) => {
  if (xs.length < 2) return NaN;
  const m = mean(xs);
  return Math.sqrt(xs.reduce((s, x) => s + (x - m) ** 2, 0) / (xs.length - 1));
};

const Kpi: React.FC<{ label: string; value: string; hint?: string }> = ({ label, value, hint }) => (
  <div className="bg-white border border-slate-200 rounded-lg px-3 py-2.5 min-w-[110px]">
    <div className="text-[10px] uppercase tracking-wide text-slate-500 font-bold">{label}</div>
    <div className="text-xl font-bold tabular-nums text-[#000066]">{value}</div>
    {hint ? <div className="text-[10px] text-slate-400 mt-0.5">{hint}</div> : null}
  </div>
);

const ChartCard: React.FC<{ title: string; children: React.ReactNode; note?: string }> = ({
  title,
  children,
  note,
}) => (
  <div className="bg-white border border-slate-200 rounded-lg p-3 shadow-sm">
    <div className="flex items-center justify-between mb-2 gap-2">
      <div className="text-xs font-bold text-[#000066]">{title}</div>
      {note ? <div className="text-[10px] text-slate-400 font-mono">{note}</div> : null}
    </div>
    <div className="h-[280px]">{children}</div>
  </div>
);

const EventDrivenStudyView: React.FC = () => {
  const [payload, setPayload] = useState<Payload | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [ticker, setTicker] = useState<string>('ALL');
  const [status, setStatus] = useState<StatusFilter>('INVERTED');
  const [showAlgo, setShowAlgo] = useState(true);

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
        if (!ac.signal.aborted) setPayload(d);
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

  const tickers = useMemo(() => {
    if (!payload) return [] as string[];
    return [...new Set(payload.panel.map((r) => r.ticker))].sort();
  }, [payload]);

  const filtered = useMemo(() => {
    if (!payload) return [] as PanelRow[];
    return payload.panel.filter((r) => {
      if (ticker !== 'ALL' && r.ticker !== ticker) return false;
      const inv = isInvertedOk(r.wls_status);
      const nonInv = !!r.wls_status && r.wls_status.includes('NON_INVERTED');
      if (status === 'INVERTED' && !inv) return false;
      if (status === 'NON_INVERTED' && !nonInv) return false;
      return true;
    });
  }, [payload, ticker, status]);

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

  // Scatter convention: X = RE (C2C) %, Y = IE % — points above 45° ⇒ IE > RE (ERP > 0).
  const scatterData = useMemo(
    () =>
      okRows.map((r) => {
        const ie = 100 * (r.implied_earning_move as number);
        const re = 100 * (r.realised_earning_move as number);
        return {
          re,
          ie,
          erpPos: ie >= re,
          ticker: r.ticker,
          ead: r.ead_date,
        };
      }),
    [okRows]
  );

  const tsData = useMemo(() => {
    const rows = [...okRows].sort((a, b) => String(a.ead_date).localeCompare(String(b.ead_date)));
    return rows.map((r) => ({
      d: String(r.ead_date).slice(0, 10),
      erp: 100 * (r.earning_risk_premium as number),
      ticker: r.ticker,
    }));
  }, [okRows]);

  const histData = useMemo(() => {
    const vals = okRows.map((r) => r.surprise_ratio as number).filter((x) => Number.isFinite(x));
    if (!vals.length) return [] as { bin: string; n: number }[];
    const lo = Math.min(...vals);
    const hi = Math.max(...vals);
    const bins = 12;
    const width = (hi - lo) / bins || 1;
    const counts = Array.from({ length: bins }, () => 0);
    vals.forEach((v) => {
      let i = Math.floor((v - lo) / width);
      if (i >= bins) i = bins - 1;
      if (i < 0) i = 0;
      counts[i] += 1;
    });
    return counts.map((n, i) => ({ bin: (lo + (i + 0.5) * width).toFixed(2), n }));
  }, [okRows]);

  const yearlyData = useMemo(() => {
    const by: Record<string, PanelRow[]> = {};
    okRows.forEach((r) => {
      const y = String(r.ead_date).slice(0, 4);
      if (!y) return;
      (by[y] ||= []).push(r);
    });
    return Object.keys(by)
      .sort()
      .map((y) => {
        const rows = by[y];
        const erp = rows.map((r) => r.earning_risk_premium as number);
        const ie = rows.map((r) => r.implied_earning_move as number);
        const re = rows.map((r) => r.realised_earning_move as number);
        return {
          year: y,
          n: rows.length,
          mean_ie: mean(ie),
          mean_re: mean(re),
          mean_erp: mean(erp),
          win_rate: erp.filter((x) => x > 0).length / erp.length,
          mean_erp_pct: 100 * mean(erp),
        };
      });
  }, [okRows]);

  const barData = useMemo(() => {
    if (ticker !== 'ALL') {
      return [...okRows]
        .sort((a, b) => String(a.ead_date).localeCompare(String(b.ead_date)))
        .map((r) => ({
          label: String(r.ead_date).slice(5, 10),
          beta: r.beta_jump_var,
          r2: r.r_squared,
        }));
    }
    const by: Record<string, number[]> = {};
    okRows.forEach((r) => {
      (by[r.ticker] ||= []).push(r.earning_risk_premium as number);
    });
    return Object.keys(by)
      .sort()
      .map((t) => ({ label: t, erp: 100 * mean(by[t]) }));
  }, [okRows, ticker]);

  const summaryRows = useMemo(() => {
    if (!payload) return [] as TickerSummary[];
    if (ticker === 'ALL') return payload.ticker_summary;
    return payload.ticker_summary.filter((r) => r.ticker === ticker);
  }, [payload, ticker]);

  const modelLabel = payload?.model?.active ?? 'ATM Bounded WLS (Active)';

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold text-[#000066] flex items-center gap-2">
            <CalendarClock size={18} className="text-[#EAB308]" />
            Event · Earnings Volatility
          </h2>
          <p className="text-[11px] text-slate-500 max-w-3xl mt-1">
            Implied Earning Move (ATM Bounded WLS) vs Realised Earning Move (C2C) · NDX single-stock options ·
            ERP / Surprise / StdMove · event-level EAD &amp; strip parameters
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="text-[10px] font-bold uppercase tracking-wide text-slate-500">
            Model
            <select
              disabled
              className="mt-1 block px-2 py-1.5 text-xs font-bold border border-slate-200 rounded-md bg-slate-100 text-slate-500 min-w-[220px] cursor-not-allowed"
              value="active"
            >
              <option value="active">{modelLabel}</option>
              <option value="svi" disabled>
                SVI Wing-Adjusted (Coming Soon)
              </option>
              <option value="orats" disabled>
                ORATS Power-Law Curve (Coming Soon)
              </option>
            </select>
          </label>
          <button
            type="button"
            onClick={() => setShowAlgo((v) => !v)}
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 text-[11px] font-bold rounded-md border border-slate-200 ${
              showAlgo ? 'bg-[#000066] text-white' : 'bg-white text-[#000066] hover:bg-slate-50'
            }`}
          >
            <Info size={12} />
            Formula Dictionary
          </button>
          <a
            href={HTML_URL}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 text-[11px] font-bold text-[#000066] border border-slate-200 bg-white px-3 py-1.5 rounded-md hover:bg-slate-50"
          >
            <ExternalLink size={12} />
            Static page
          </a>
        </div>
      </div>

      {showAlgo && (
        <div className="bg-slate-50 border border-slate-200 rounded-lg p-3 space-y-3 max-h-[420px] overflow-auto">
          <div className="text-[10px] font-bold uppercase tracking-wide text-[#000066]">
            Field &amp; Formula Dictionary (engine-aligned)
          </div>
          {GLOSSARY.map((g) => (
            <div key={g.group} className="space-y-1.5">
              <div className="text-[11px] font-bold text-[#000066] border-b border-slate-200 pb-1">{g.group}</div>
              {g.rows.map((row) => (
                <div key={row.term} className="text-[11px] text-slate-600 grid grid-cols-1 md:grid-cols-12 gap-1">
                  <div className="md:col-span-3 font-mono font-bold text-[#000066]">{row.term}</div>
                  <div className="md:col-span-9 leading-relaxed">{row.formula}</div>
                </div>
              ))}
            </div>
          ))}
        </div>
      )}

      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex flex-wrap gap-2 items-center">
          <label className="text-[10px] font-bold uppercase tracking-wide text-slate-500">
            Ticker
            <select
              value={ticker}
              onChange={(e) => setTicker(e.target.value)}
              className="mt-1 block px-2 py-1.5 text-xs font-bold border border-slate-200 rounded-md bg-slate-50 text-[#000066] min-w-[120px]"
            >
              <option value="ALL">All (cross-section)</option>
              {tickers.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
          </label>
          <div className="flex gap-1 bg-slate-100 p-1 rounded-lg">
            {([
              ['INVERTED', 'OK Inverted Only'],
              ['ALL', 'Include Non-Inverted'],
              ['NON_INVERTED', 'Non-Inverted'],
            ] as const).map(([id, label]) => (
              <button
                key={id}
                type="button"
                onClick={() => setStatus(id)}
                className={`px-2.5 py-1 text-[11px] font-bold rounded-md ${
                  status === id ? 'bg-white text-[#000066] shadow' : 'text-slate-500'
                }`}
              >
                {label}
              </button>
            ))}
          </div>
          <button
            type="button"
            onClick={() => {
              setTicker('ALL');
              setStatus('INVERTED');
            }}
            className="px-2.5 py-1.5 text-[11px] font-bold rounded-md border border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
          >
            Reset
          </button>
        </div>
        <div className="text-[10px] text-slate-400 font-mono">
          {payload?.n_tickers ?? '—'} tickers · {payload?.n_events ?? '—'} events · gen{' '}
          {payload?.generated_at?.slice(0, 19) ?? '—'}
        </div>
      </div>

      {loading && (
        <div className="text-xs text-slate-400 py-10 text-center flex items-center justify-center gap-2">
          <span className="inline-block h-2 w-2 rounded-full bg-[#EAB308] animate-pulse" />
          Loading earnings ERP panel…
        </div>
      )}
      {err && (
        <div className="text-xs text-rose-600 bg-rose-50 border border-rose-100 rounded-lg px-3 py-2">{err}</div>
      )}

      {!loading && payload && (
        <>
          <div className="flex flex-wrap gap-2">
            <Kpi label="N (Inverted OK)" value={String(kpis.n)} hint={ticker === 'ALL' ? 'filter' : ticker} />
            <Kpi label="Mean IE" value={pct(kpis.meanIE)} hint="√max(β,0)" />
            <Kpi label="Mean RE (C2C)" value={pct(kpis.meanRE)} hint="|ln S_t1/S_t0|" />
            <Kpi label="Mean ERP" value={pct(kpis.meanERP)} hint="IE − RE" />
            <Kpi label="Win Rate" value={pct(kpis.win, 1)} hint="ERP &gt; 0" />
            <Kpi label="σ(StdMove)" value={num(kpis.sigmaSm, 2)} hint="&lt;1 ⇒ rich" />
          </div>

          <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
            <ChartCard title="IE vs RE (C2C) %" note="X=RE · Y=IE · above 45° = ERP&gt;0">
              <ResponsiveContainer width="100%" height="100%">
                <ScatterChart margin={{ top: 28, right: 12, left: 14, bottom: 28 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis
                    type="number"
                    dataKey="re"
                    name="RE"
                    tick={{ fontSize: 10 }}
                    unit="%"
                    height={42}
                    label={{
                      value: 'RE (C2C) %',
                      position: 'insideBottom',
                      offset: -2,
                      fill: '#475569',
                      fontSize: 11,
                      fontWeight: 600,
                    }}
                  />
                  <YAxis
                    type="number"
                    dataKey="ie"
                    name="IE"
                    tick={{ fontSize: 10 }}
                    unit="%"
                    width={48}
                    label={{
                      value: 'IE %',
                      angle: -90,
                      position: 'insideLeft',
                      offset: 4,
                      fill: '#475569',
                      fontSize: 11,
                      fontWeight: 600,
                    }}
                  />
                  <ZAxis range={[40, 40]} />
                  <Tooltip
                    cursor={{ strokeDasharray: '3 3' }}
                    contentStyle={{ fontSize: 11 }}
                    formatter={(v: number, name: string) => [
                      v == null ? '—' : `${Number(v).toFixed(2)}%`,
                      name === 'ie' || name === 'IE' ? 'IE' : name === 're' || name === 'RE' ? 'RE' : name,
                    ]}
                    labelFormatter={(_, p) => {
                      const row = p?.[0]?.payload;
                      return row ? `${row.ticker} · ${row.ead}` : '';
                    }}
                  />
                  <Legend
                    verticalAlign="top"
                    align="right"
                    height={22}
                    wrapperStyle={{ fontSize: 10, top: 0, right: 0 }}
                  />
                  <Scatter
                    name="45° (IE = RE)"
                    data={[{ re: 0, ie: 0 }, { re: 40, ie: 40 }]}
                    line={{ stroke: MUTED, strokeDasharray: '4 4' }}
                    shape={() => null}
                    legendType="line"
                  />
                  <Scatter name="ERP ≥ 0" data={scatterData.filter((d) => d.erpPos)} fill={NAVY} fillOpacity={0.75} />
                  <Scatter name="ERP &lt; 0" data={scatterData.filter((d) => !d.erpPos)} fill={ROSE} fillOpacity={0.8} />
                </ScatterChart>
              </ResponsiveContainer>
            </ChartCard>

            <ChartCard title="ERP (IE − RE) over time" note="bars · %">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={tsData} margin={{ top: 8, right: 12, left: 0, bottom: 4 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis dataKey="d" tick={{ fontSize: 10 }} minTickGap={28} />
                  <YAxis tick={{ fontSize: 10 }} width={40} unit="%" />
                  <Tooltip
                    contentStyle={{ fontSize: 11 }}
                    formatter={(v: number) => [v == null ? '—' : `${Number(v).toFixed(2)}%`, 'ERP']}
                    labelFormatter={(label, p) => {
                      const row = p?.[0]?.payload;
                      return row?.ticker ? `${row.ticker} · ${label}` : String(label);
                    }}
                  />
                  <ReferenceLine y={0} stroke={MUTED} />
                  <Bar dataKey="erp" name="ERP %" radius={[2, 2, 0, 0]} maxBarSize={14}>
                    {tsData.map((d, i) => (
                      <Cell key={`${d.d}-${i}`} fill={d.erp >= 0 ? NAVY : ROSE} fillOpacity={0.85} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </ChartCard>

            <ChartCard title="Surprise ratio distribution" note="RE / IE">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={histData} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis dataKey="bin" tick={{ fontSize: 9 }} interval={1} />
                  <YAxis allowDecimals={false} tick={{ fontSize: 10 }} width={32} />
                  <Tooltip contentStyle={{ fontSize: 11 }} />
                  <Bar dataKey="n" name="Count" fill={NAVY} radius={[3, 3, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </ChartCard>

            <ChartCard
              title={ticker === 'ALL' ? 'Mean ERP by ticker (%)' : 'Event β / R²'}
              note={ticker === 'ALL' ? 'inverted OK' : ticker}
            >
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={barData} margin={{ top: 8, right: 12, left: 0, bottom: 24 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis dataKey="label" tick={{ fontSize: 9 }} interval={0} angle={-35} textAnchor="end" height={50} />
                  <YAxis tick={{ fontSize: 10 }} width={40} />
                  <Tooltip contentStyle={{ fontSize: 11 }} />
                  <Legend wrapperStyle={{ fontSize: 11 }} />
                  {ticker === 'ALL' ? (
                    <Bar dataKey="erp" name="Mean ERP %" radius={[3, 3, 0, 0]}>
                      {barData.map((row, i) => (
                        <Cell
                          key={i}
                          fill={(row as { erp?: number }).erp != null && (row as { erp?: number }).erp! >= 0 ? NAVY : '#e11d48'}
                        />
                      ))}
                    </Bar>
                  ) : (
                    <>
                      <Bar dataKey="beta" name="β jump var" fill={NAVY} radius={[3, 3, 0, 0]} />
                      <Bar dataKey="r2" name="R²" fill={GOLD} radius={[3, 3, 0, 0]} />
                    </>
                  )}
                </BarChart>
              </ResponsiveContainer>
            </ChartCard>
          </div>

          <div className="bg-white border border-slate-200 rounded-lg p-3 shadow-sm space-y-2">
            <div className="flex items-center justify-between">
              <h3 className="text-xs font-bold text-[#000066]">Annual Panel (available history)</h3>
              <span className="text-[10px] text-slate-400">year · N · mean IE/RE/ERP · win</span>
            </div>
            <div className="h-[220px]">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={yearlyData} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis dataKey="year" tick={{ fontSize: 11 }} />
                  <YAxis tick={{ fontSize: 10 }} width={40} unit="%" />
                  <Tooltip contentStyle={{ fontSize: 11 }} />
                  <Legend wrapperStyle={{ fontSize: 11 }} />
                  <Bar dataKey="mean_erp_pct" name="Mean ERP %" fill={NAVY} radius={[3, 3, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
            <div className="overflow-auto border border-slate-100 rounded-md">
              <table className="w-full text-[11px] whitespace-nowrap">
                <thead className="bg-slate-50 sticky top-0">
                  <tr className="text-left text-slate-500">
                    {['Year', 'N', 'Mean IE', 'Mean RE', 'Mean ERP', 'Win'].map((h) => (
                      <th key={h} className="px-2 py-1.5 font-bold">
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {yearlyData.map((r) => (
                    <tr key={r.year} className="border-t border-slate-100">
                      <td className="px-2 py-1.5 font-bold text-[#000066]">{r.year}</td>
                      <td className="px-2 py-1.5 tabular-nums">{r.n}</td>
                      <td className="px-2 py-1.5 tabular-nums">{pct(r.mean_ie)}</td>
                      <td className="px-2 py-1.5 tabular-nums">{pct(r.mean_re)}</td>
                      <td className="px-2 py-1.5 tabular-nums font-bold text-[#000066]">{pct(r.mean_erp)}</td>
                      <td className="px-2 py-1.5 tabular-nums">{pct(r.win_rate, 1)}</td>
                    </tr>
                  ))}
                  {!yearlyData.length && (
                    <tr>
                      <td colSpan={6} className="px-2 py-4 text-center text-slate-400">
                        No inverted OK events
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>

          <div className="bg-white border border-slate-200 rounded-lg p-3 shadow-sm space-y-2">
            <div className="flex items-center justify-between">
              <h3 className="text-xs font-bold text-[#000066]">Event Panel (EAD · strip parameters)</h3>
              <span className="text-[10px] text-slate-400">{filtered.length} rows</span>
            </div>
            <div className="overflow-auto max-h-[380px] border border-slate-100 rounded-md">
              <table className="w-full min-w-[1180px] text-[11px] whitespace-nowrap">
                <thead className="bg-slate-50 sticky top-0 z-10">
                  <tr className="text-right text-slate-500">
                    {[
                      ['Ticker', 'left'],
                      ['EAD', 'left'],
                      ['Timing', 'left'],
                      ['t0', 'left'],
                      ['t1', 'left'],
                      ['IE', ''],
                      ['RE', ''],
                      ['ERP', ''],
                      ['α', ''],
                      ['β', ''],
                      ['β-t', ''],
                      ['R²', ''],
                      ['N_exp', ''],
                      ['Status', 'left'],
                    ].map(([h, align]) => (
                      <th key={h} className={`px-2 py-1.5 font-bold ${align === 'left' ? 'text-left' : ''}`}>
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {[...filtered]
                    .sort((a, b) => String(b.ead_date).localeCompare(String(a.ead_date)))
                    .map((r, i) => (
                      <tr key={`${r.ticker}-${r.ead_date}-${i}`} className="border-t border-slate-100 hover:bg-slate-50">
                        <td className="px-2 py-1.5 text-left font-bold text-[#000066]">{r.ticker}</td>
                        <td className="px-2 py-1.5 text-left font-mono">{r.ead_date}</td>
                        <td className="px-2 py-1.5 text-left">{r.ead_timing ?? '—'}</td>
                        <td className="px-2 py-1.5 text-left font-mono text-slate-500">{r.t0 ?? '—'}</td>
                        <td className="px-2 py-1.5 text-left font-mono text-slate-500">{r.t1 ?? '—'}</td>
                        <td className="px-2 py-1.5 text-right tabular-nums">{pct(r.implied_earning_move)}</td>
                        <td className="px-2 py-1.5 text-right tabular-nums">{pct(r.realised_earning_move)}</td>
                        <td className="px-2 py-1.5 text-right tabular-nums font-bold">{pct(r.earning_risk_premium)}</td>
                        <td className="px-2 py-1.5 text-right tabular-nums">{num(r.alpha_bg_var, 4)}</td>
                        <td className="px-2 py-1.5 text-right tabular-nums">{num(r.beta_jump_var, 4)}</td>
                        <td className="px-2 py-1.5 text-right tabular-nums">{num(r.beta_tstat, 2)}</td>
                        <td className="px-2 py-1.5 text-right tabular-nums">{num(r.r_squared, 3)}</td>
                        <td className="px-2 py-1.5 text-right tabular-nums">{r.num_expiries ?? '—'}</td>
                        <td className="px-2 py-1.5 text-left">
                          <span
                            className={`px-1.5 py-0.5 rounded text-[10px] font-bold ${
                              isInvertedOk(r.wls_status)
                                ? 'bg-emerald-50 text-emerald-700'
                                : r.wls_status?.includes('NON_INVERTED')
                                  ? 'bg-amber-50 text-amber-700'
                                  : 'bg-rose-50 text-rose-700'
                            }`}
                          >
                            {r.wls_status ?? '—'}
                          </span>
                        </td>
                      </tr>
                    ))}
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
                    {['Ticker', 'N', 'OK', 'Mean IE', 'Mean RE', 'Mean ERP', 'Win', 'Mean R²', 'σ(Std)'].map(
                      (h, i) => (
                        <th key={h} className={`px-2 py-1.5 font-bold ${i === 0 ? 'text-left' : ''}`}>
                          {h}
                        </th>
                      )
                    )}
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
                          (r.mean_earning_risk_premium ?? 0) < 0 ? 'text-rose-600' : 'text-[#000066]'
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

          <p className="text-[10px] text-slate-400 leading-relaxed">
            {payload.universe_note} · inverted sample mean IE{' '}
            {pct(payload.report?.full_sample?.mean_implied_earning_move as number)} · RE{' '}
            {pct(payload.report?.full_sample?.mean_realised_earning_move as number)} · ERP{' '}
            {pct(payload.report?.full_sample?.mean_earning_risk_premium as number)} · win{' '}
            {pct(payload.report?.full_sample?.win_rate as number, 1)}
          </p>
        </>
      )}
    </div>
  );
};

export default EventDrivenStudyView;
