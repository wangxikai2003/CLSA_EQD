/**
 * 腾波慧盈 deep-dive: attribution + cohort take-profit table.
 */
import React, { useMemo } from 'react';
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { QisBacktestResponse, QisTengboDiagnostics } from '../../services/api_v1';
import ChartZoomFrame from './ChartZoomFrame';
import { BRAND } from '../../utils/brand';

const NAVY = BRAND.blue;
const TEAL = BRAND.yellowStroke;
const GOLD = BRAND.navy40;
const ROSE = BRAND.citicRed;
const SLATE = BRAND.muted;

const ATTR_KEYS = ['fut', 'opt', 'mmf', 'fee', 'index'] as const;

function pct(v: number | null | undefined, digits = 2) {
  if (v == null || !Number.isFinite(v)) return '—';
  return `${(v * 100).toFixed(digits)}%`;
}

const TengboHuiyingPanel: React.FC<{ data: QisBacktestResponse }> = ({ data }) => {
  const tb = (data.tengbo || {}) as QisTengboDiagnostics;
  const attr = tb.attribution || {};
  const chart = useMemo(() => {
    const byDate: Record<string, Record<string, number | string>> = {};
    for (const [key, series] of Object.entries(attr)) {
      for (const pt of series || []) {
        if (!pt?.d) continue;
        if (!byDate[pt.d]) byDate[pt.d] = { d: pt.d };
        const nav = Number(pt.nav);
        if (Number.isFinite(nav)) byDate[pt.d][key] = nav;
      }
    }
    return Object.values(byDate).sort((a, b) => String(a.d).localeCompare(String(b.d)));
  }, [attr]);

  const cohorts = (tb.cohort_summaries || []).slice(0, 40);

  return (
    <div className="space-y-4">
      <div className="bg-white rounded-lg border border-slate-200 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
          <h3 className="text-sm font-semibold text-slate-800">收益分解（代表批次）</h3>
          <div className="text-[11px] text-slate-500">
            模式 {tb.mode || '—'} · 止盈占比 {pct(tb.take_profit_rate)} · 批次 {cohorts.length}
          </div>
        </div>
        {chart.length > 0 ? (
          <ChartZoomFrame data={chart} yKeys={[...ATTR_KEYS]} height={260} recalcMode="none">
            {(win) => (
              <ResponsiveContainer width="100%" height={260}>
                <LineChart data={win.data}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" />
                  <XAxis dataKey="d" tick={{ fontSize: 10 }} minTickGap={40} />
                  <YAxis tick={{ fontSize: 10 }} domain={win.yDomain ?? ['auto', 'auto']} />
                  <Tooltip />
                  <Legend />
                  <Line type="monotone" dataKey="fut" name="期货" stroke={NAVY} dot={false} strokeWidth={1.5} />
                  <Line type="monotone" dataKey="opt" name="期权" stroke={TEAL} dot={false} strokeWidth={1.5} />
                  <Line type="monotone" dataKey="mmf" name="货基" stroke={GOLD} dot={false} strokeWidth={1.2} />
                  <Line type="monotone" dataKey="fee" name="费用" stroke={ROSE} dot={false} strokeWidth={1.2} />
                  <Line type="monotone" dataKey="index" name="指数腿" stroke={SLATE} dot={false} strokeWidth={1.2} />
                </LineChart>
              </ResponsiveContainer>
            )}
          </ChartZoomFrame>
        ) : (
          <div className="text-[11px] text-slate-400 py-6 text-center">暂无归因曲线</div>
        )}
        {(tb.data_notes || []).length > 0 && (
          <ul className="mt-2 text-[11px] text-slate-500 list-disc pl-4 space-y-0.5">
            {(tb.data_notes || []).map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        )}
      </div>

      <div className="bg-white rounded-lg border border-slate-200 p-4 overflow-x-auto">
        <h3 className="text-sm font-semibold text-slate-800 mb-2">批次摘要</h3>
        <table className="min-w-full text-[11px]">
          <thead>
            <tr className="text-left text-slate-500 border-b border-slate-100">
              <th className="py-1 pr-3">成立日</th>
              <th className="py-1 pr-3">终止日</th>
              <th className="py-1 pr-3">止盈</th>
              <th className="py-1 pr-3">总收益</th>
              <th className="py-1 pr-3">年化</th>
              <th className="py-1 pr-3">最大回撤</th>
              <th className="py-1 pr-3">期货</th>
              <th className="py-1 pr-3">期权</th>
            </tr>
          </thead>
          <tbody>
            {cohorts.map((c) => (
              <tr key={`${c.inception}-${c.end}`} className="border-b border-slate-50">
                <td className="py-1 pr-3 font-mono">{c.inception}</td>
                <td className="py-1 pr-3 font-mono">{c.end}</td>
                <td className="py-1 pr-3">{c.take_profit ? 'Y' : 'N'}</td>
                <td className="py-1 pr-3">{pct(c.total_return)}</td>
                <td className="py-1 pr-3">{pct(c.ann_return)}</td>
                <td className="py-1 pr-3">{pct(c.mdd)}</td>
                <td className="py-1 pr-3">{pct(c.fut_return)}</td>
                <td className="py-1 pr-3">{pct(c.opt_return)}</td>
              </tr>
            ))}
            {cohorts.length === 0 && (
              <tr>
                <td colSpan={8} className="py-3 text-slate-400">
                  暂无批次摘要
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};

export default TengboHuiyingPanel;
