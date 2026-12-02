/**
 * Higher-order moment QIS diagnostics (Charts 2–5) + metrics helpers.
 * Chart 1 (NAV) stays in QisView shared frame; this panel renders HOM-specific analytics.
 */
import React, { useMemo } from 'react';
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
  Bar,
  BarChart,
  ReferenceLine,
} from 'recharts';
import { QisBacktestResponse, QisHomDiagnostics, QisMetrics } from '../../services/api_v1';
import ChartZoomFrame from './ChartZoomFrame';

function pct(v: number | null | undefined, digits = 2) {
  if (v == null || !Number.isFinite(v)) return '—';
  return `${(v * 100).toFixed(digits)}%`;
}

function num(v: number | null | undefined, digits = 2) {
  if (v == null || !Number.isFinite(v)) return '—';
  return v.toFixed(digits);
}

const WINDOWS: { key: '1y' | '3y' | '5y' | 'max'; label: string }[] = [
  { key: '1y', label: '1Y' },
  { key: '3y', label: '3Y' },
  { key: '5y', label: '5Y' },
  { key: 'max', label: 'Max' },
];

export function HomMetricsTable({ metrics }: { metrics: QisBacktestResponse['metrics'] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-[11px]">
        <thead>
          <tr className="text-left text-slate-500 border-b border-slate-100">
            <th className="py-1 pr-3 font-bold">Window</th>
            <th className="py-1 pr-3 font-bold">Ann. Ret</th>
            <th className="py-1 pr-3 font-bold">Ann. Vol</th>
            <th className="py-1 pr-3 font-bold">Sharpe</th>
            <th className="py-1 pr-3 font-bold">Max DD</th>
            <th className="py-1 pr-3 font-bold">Calmar</th>
            <th className="py-1 pr-3 font-bold">Win Rate</th>
            <th className="py-1 font-bold">+Months%</th>
          </tr>
        </thead>
        <tbody>
          {WINDOWS.map((w) => {
            const m = (metrics?.[w.key] || {}) as QisMetrics & { calmar?: number | null; win_rate?: number | null };
            return (
              <tr key={w.key} className="border-b border-slate-50 text-[#000066]">
                <td className="py-1.5 pr-3 font-bold">{w.label}</td>
                <td className="py-1.5 pr-3">{pct(m.ann_return)}</td>
                <td className="py-1.5 pr-3">{pct(m.ann_vol)}</td>
                <td className="py-1.5 pr-3">{num(m.sharpe)}</td>
                <td className="py-1.5 pr-3">{pct(m.mdd)}</td>
                <td className="py-1.5 pr-3">{num(m.calmar)}</td>
                <td className="py-1.5 pr-3">{pct(m.win_rate)}</td>
                <td className="py-1.5">{num(m.pct_positive_months, 1)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

const HomQisPanel: React.FC<{ data: QisBacktestResponse }> = ({ data }) => {
  const hom = (data.hom || {}) as QisHomDiagnostics;
  const ivSeries = useMemo(
    () =>
      (hom.implied_vs_realized || []).map((p) => ({
        d: p.d,
        implied: p.implied,
        realized: p.realized,
        spread_cum: p.spread_cum,
      })),
    [hom.implied_vs_realized],
  );
  const scatter = hom.replication_scatter?.points || [];
  const weights = useMemo(
    () =>
      (hom.strip_weights || [])
        .slice()
        .sort((a, b) => a.strike - b.strike)
        .map((w) => ({
          k: w.strike,
          n: w.n,
          mny: w.moneyness,
          label: `${w.cp}${w.strike}`,
        })),
    [hom.strip_weights],
  );
  const risk = useMemo(
    () =>
      (hom.risk_utilization || []).map((r) => ({
        d: r.d,
        put_leverage: r.put_leverage,
        stress_loss: r.stress_loss,
        put_cap: r.put_cap,
        stress_cap: r.stress_cap,
        scale: r.scale,
      })),
    [hom.risk_utilization],
  );
  const fit = hom.replication_scatter;
  const navDd = useMemo(
    () =>
      (data.nav || []).map((p) => ({
        d: p.d,
        nav: p.nav,
        dd: (p as { dd?: number | null }).dd ?? null,
      })),
    [data.nav],
  );

  return (
    <div className="space-y-4">
      <div className="bg-white rounded-lg border border-slate-200 p-4">
        <h3 className="font-bold text-[#000066] text-sm mb-2">Performance Summary</h3>
        <HomMetricsTable metrics={data.metrics} />
        {navDd.some((p) => p.dd != null) && (
          <div className="mt-3 h-40">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={navDd}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="d" tick={{ fontSize: 9 }} minTickGap={40} />
                <YAxis tick={{ fontSize: 10 }} tickFormatter={(v) => `${(Number(v) * 100).toFixed(0)}%`} />
                <Tooltip contentStyle={{ fontSize: 11 }} formatter={(v: number) => pct(v)} />
                <Line type="monotone" dataKey="dd" name="Drawdown" stroke="#DC2626" dot={false} strokeWidth={1.25} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        )}
      </div>

      <div className="bg-white rounded-lg border border-slate-200 p-4">
        <h3 className="font-bold text-[#000066] text-sm mb-1">Implied vs Realized Moments</h3>
        <p className="text-[10px] text-slate-400 mb-2">Implied moment level and cumulative risk-premia spread.</p>
        <ChartZoomFrame data={ivSeries} yKeys={['implied', 'realized', 'spread_cum']} recalcMode="none" height={260}>
          {(win) => (
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={win.data}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="d" tick={{ fontSize: 9 }} minTickGap={40} />
                <YAxis yAxisId="lvl" tick={{ fontSize: 10 }} />
                <YAxis yAxisId="cum" orientation="right" tick={{ fontSize: 10 }} />
                <Tooltip contentStyle={{ fontSize: 11 }} />
                <Legend wrapperStyle={{ fontSize: 10 }} />
                <Line yAxisId="lvl" type="monotone" dataKey="implied" name="Implied" stroke="#000066" dot={false} strokeWidth={1.5} />
                <Line yAxisId="lvl" type="monotone" dataKey="realized" name="Realized" stroke="#EAB308" dot={false} strokeWidth={1.25} />
                <Line yAxisId="cum" type="monotone" dataKey="spread_cum" name="Cum Spread" stroke="#0F766E" dot={false} strokeWidth={1} strokeDasharray="4 3" />
              </LineChart>
            </ResponsiveContainer>
          )}
        </ChartZoomFrame>
      </div>

      <div className="bg-white rounded-lg border border-slate-200 p-4">
        <h3 className="font-bold text-[#000066] text-sm mb-1">Replication Accuracy</h3>
        <p className="text-[10px] text-slate-400 mb-2">
          Theoretical swap payoff vs discrete strip net P&amp;L
          {fit?.r2 != null ? ` · OLS R²=${num(fit.r2, 3)} β=${num(fit.beta, 3)}` : ''}
        </p>
        <div className="h-64">
          <ResponsiveContainer width="100%" height="100%">
            <ScatterChart>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis type="number" dataKey="theo" name="Theo" tick={{ fontSize: 10 }} />
              <YAxis type="number" dataKey="actual" name="Actual" tick={{ fontSize: 10 }} />
              <Tooltip cursor={{ strokeDasharray: '3 3' }} contentStyle={{ fontSize: 11 }} />
              <Scatter data={scatter} fill="#000066" name="Hold periods" />
            </ScatterChart>
          </ResponsiveContainer>
        </div>
      </div>

      <div className="bg-white rounded-lg border border-slate-200 p-4">
        <h3 className="font-bold text-[#000066] text-sm mb-1">Latest Strip Weights</h3>
        <p className="text-[10px] text-slate-400 mb-2">Contract notionals nᵢ across strikes (latest rebalance).</p>
        <div className="h-56">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={weights}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis dataKey="k" tick={{ fontSize: 9 }} />
              <YAxis tick={{ fontSize: 10 }} />
              <Tooltip contentStyle={{ fontSize: 11 }} />
              <ReferenceLine y={0} stroke="#94a3b8" />
              <Bar dataKey="n" name="nᵢ" fill="#EAB308" />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>

      <div className="bg-white rounded-lg border border-slate-200 p-4">
        <h3 className="font-bold text-[#000066] text-sm mb-1">Risk Control Utilization</h3>
        <p className="text-[10px] text-slate-400 mb-2">
          Downside put leverage &amp; stress loss vs caps
          {(hom.scaling_events || []).length ? ` · ${hom.scaling_events!.length} scale event(s)` : ''}
        </p>
        <ChartZoomFrame data={risk} yKeys={['put_leverage', 'stress_loss', 'scale']} recalcMode="none" height={260}>
          {(win) => (
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={win.data}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="d" tick={{ fontSize: 9 }} minTickGap={40} />
                <YAxis yAxisId="lev" tick={{ fontSize: 10 }} />
                <YAxis yAxisId="sc" orientation="right" tick={{ fontSize: 10 }} domain={[0, 1.05]} />
                <Tooltip contentStyle={{ fontSize: 11 }} />
                <Legend wrapperStyle={{ fontSize: 10 }} />
                <Line yAxisId="lev" type="monotone" dataKey="put_leverage" name="Put Lev" stroke="#DC2626" dot={false} strokeWidth={1.25} />
                <Line yAxisId="lev" type="monotone" dataKey="stress_loss" name="Stress Loss" stroke="#C2410C" dot={false} strokeWidth={1.25} />
                <Line yAxisId="lev" type="monotone" dataKey="put_cap" name="Put Cap" stroke="#DC2626" dot={false} strokeDasharray="4 3" strokeWidth={1} />
                <Line yAxisId="lev" type="monotone" dataKey="stress_cap" name="Stress Cap" stroke="#C2410C" dot={false} strokeDasharray="4 3" strokeWidth={1} />
                <Line yAxisId="sc" type="monotone" dataKey="scale" name="Scale" stroke="#000066" dot={false} strokeWidth={1.5} />
              </LineChart>
            </ResponsiveContainer>
          )}
        </ChartZoomFrame>
      </div>
    </div>
  );
};

export default HomQisPanel;
