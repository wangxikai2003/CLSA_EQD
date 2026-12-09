/**
 * Autocallable Snowball deep-dive (CITIC presets / MerQube 3-layer).
 * Shared NAV stays in QisView; this panel renders strategy-specific analytics.
 */
import React, { useMemo, useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  QisAutocallStrategyType,
  QisBacktestResponse,
  QisCiticDiagnostics,
  QisMerqubeDiagnostics,
} from '../../services/api_v1';
import ChartZoomFrame from './ChartZoomFrame';

const NAVY = '#000066';
const GOLD = '#EAB308';
const TEAL = '#0F766E';
const ORANGE = '#C2410C';
const VIOLET = '#7C3AED';
const ROSE = '#BE123C';

const STATUS_COLOR: Record<string, string> = {
  lock: '#2563EB',
  safe: '#16A34A',
  pause: '#CA8A04',
  called: '#DC2626',
  matured: '#64748B',
  knockout: '#DC2626',
  expired: '#64748B',
  active: '#16A34A',
  cooling: '#CA8A04',
  pending: '#94A3B8',
};

function pct(v: number | null | undefined, digits = 2) {
  if (v == null || !Number.isFinite(v)) return '—';
  return `${(v * 100).toFixed(digits)}%`;
}

function num(v: number | null | undefined, digits = 2) {
  if (v == null || !Number.isFinite(v)) return '—';
  return v.toFixed(digits);
}

const AutocallableSnowballPanel: React.FC<{
  data: QisBacktestResponse;
  strategyType: QisAutocallStrategyType;
}> = ({ data, strategyType }) => {
  const [mqTab, setMqTab] = useState<'l1' | 'l2' | 'l3' | 'lineage'>('l1');
  const citic = (data.citic || {}) as QisCiticDiagnostics;
  const mq = (data.merqube || {}) as QisMerqubeDiagnostics;

  const presetChart = useMemo(() => {
    const keys = Object.keys(citic.preset_navs || {}).filter((k) => k !== 'benchmark');
    const byDate: Record<string, Record<string, number | string>> = {};
    for (const k of keys) {
      for (const pt of citic.preset_navs?.[k] || []) {
        if (!byDate[pt.d]) byDate[pt.d] = { d: pt.d };
        byDate[pt.d][k] = pt.nav;
      }
    }
    for (const pt of citic.preset_navs?.benchmark || []) {
      if (!byDate[pt.d]) byDate[pt.d] = { d: pt.d };
      byDate[pt.d].benchmark = pt.nav;
    }
    return Object.values(byDate).sort((a, b) => String(a.d).localeCompare(String(b.d)));
  }, [citic.preset_navs]);

  const weightChart = citic.weight_series || [];
  const factorChart = citic.factor_attribution?.curves || [];
  const quantiles = citic.rebalance_quantiles || {};
  const yearlyAttr = citic.factor_attribution?.yearly || [];

  const l1Nav = mq.layer1?.nav || [];
  const couponPath = mq.layer2?.coupon_path || [];
  const scatter = mq.layer3?.scatter || [];
  const compareNav = mq.compare_nav || [];
  const hist = mq.roll_12m_hist || [];
  const kpis = mq.lineage_kpis || {};

  if (strategyType === 'citic') {
    const presetKeys = ['preset_1', 'preset_2', 'preset_3', 'preset_4', 'preset_5'];
    const colors = [NAVY, TEAL, GOLD, ORANGE, VIOLET];
    return (
      <div className="space-y-4">
        <div className="bg-white rounded-lg border border-slate-200 p-4">
          <div className="text-sm font-bold text-[#000066] mb-2">优选 1~5 号多曲线对比</div>
          <ChartZoomFrame
            data={presetChart}
            dateKey="d"
            yKeys={[...presetKeys, 'benchmark']}
            height={280}
            recalcMode="rebase"
          >
            {(win) => (
              <ResponsiveContainer width="100%" height={280}>
                <LineChart data={win.data}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis dataKey="d" tick={{ fontSize: 10 }} minTickGap={40} />
                  <YAxis tick={{ fontSize: 10 }} domain={win.yDomain ?? ['auto', 'auto']} />
                  <Tooltip />
                  <Legend />
                  {presetKeys.map((k, i) => (
                    <Line key={k} type="monotone" dataKey={k} name={`优选${i + 1}号`} stroke={colors[i]} dot={false} strokeWidth={1.5} />
                  ))}
                  <Line type="monotone" dataKey="benchmark" name="基准" stroke="#94A3B8" dot={false} strokeDasharray="4 4" />
                </LineChart>
              </ResponsiveContainer>
            )}
          </ChartZoomFrame>
          <div className="overflow-x-auto mt-3">
            <table className="w-full text-[11px]">
              <thead>
                <tr className="text-left text-slate-500 border-b">
                  <th className="py-1 pr-2">Preset</th>
                  <th className="py-1 pr-2">Ann.Ret</th>
                  <th className="py-1 pr-2">Ann.Vol</th>
                  <th className="py-1 pr-2">Sharpe</th>
                  <th className="py-1">MaxDD</th>
                </tr>
              </thead>
              <tbody>
                {presetKeys.map((k, i) => {
                  const m = citic.preset_metrics?.[k]?.max || {};
                  return (
                    <tr key={k} className="border-b border-slate-50 text-[#000066]">
                      <td className="py-1 pr-2 font-bold">优选{i + 1}号</td>
                      <td className="py-1 pr-2">{pct(m.ann_return as number)}</td>
                      <td className="py-1 pr-2">{pct(m.ann_vol as number)}</td>
                      <td className="py-1 pr-2">{num(m.sharpe as number)}</td>
                      <td className="py-1">{pct(m.mdd as number)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div className="bg-white rounded-lg border border-slate-200 p-4">
            <div className="text-sm font-bold text-[#000066] mb-2">权益持仓权重 vs 净值</div>
            <ResponsiveContainer width="100%" height={240}>
              <LineChart data={weightChart}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="d" tick={{ fontSize: 10 }} minTickGap={40} />
                <YAxis yAxisId="w" tick={{ fontSize: 10 }} />
                <YAxis yAxisId="n" orientation="right" tick={{ fontSize: 10 }} />
                <Tooltip />
                <Legend />
                <Line yAxisId="w" type="monotone" dataKey="w" name="权重" stroke={NAVY} dot={false} />
                <Line yAxisId="n" type="monotone" dataKey="nav" name="净值" stroke={GOLD} dot={false} />
              </LineChart>
            </ResponsiveContainer>
          </div>
          <div className="bg-white rounded-lg border border-slate-200 p-4">
            <div className="text-sm font-bold text-[#000066] mb-2">单日调仓比例分位数</div>
            <table className="w-full text-[11px]">
              <tbody>
                {Object.entries(quantiles).map(([k, v]) => (
                  <tr key={k} className="border-b border-slate-50">
                    <td className="py-1 text-slate-500">{k}</td>
                    <td className="py-1 text-right font-mono text-[#000066]">{pct(v as number)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="bg-white rounded-lg border border-slate-200 p-4">
          <div className="text-sm font-bold text-[#000066] mb-2">三因子损益归因</div>
          <ResponsiveContainer width="100%" height={260}>
            <LineChart data={factorChart}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis dataKey="d" tick={{ fontSize: 10 }} minTickGap={40} />
              <YAxis tick={{ fontSize: 10 }} />
              <Tooltip />
              <Legend />
              <Line type="monotone" dataKey="vol" name="波动损益%" stroke={NAVY} dot={false} />
              <Line type="monotone" dataKey="basis" name="基差损益%" stroke={TEAL} dot={false} />
              <Line type="monotone" dataKey="rate" name="利率损益%" stroke={GOLD} dot={false} />
            </LineChart>
          </ResponsiveContainer>
          <div className="overflow-x-auto mt-3">
            <table className="w-full text-[11px]">
              <thead>
                <tr className="text-left text-slate-500 border-b">
                  <th className="py-1 pr-2">年份</th>
                  <th className="py-1 pr-2">波动%</th>
                  <th className="py-1 pr-2">基差%</th>
                  <th className="py-1">利率%</th>
                </tr>
              </thead>
              <tbody>
                {yearlyAttr.map((r) => (
                  <tr key={String(r.year)} className="border-b border-slate-50 text-[#000066]">
                    <td className="py-1 pr-2 font-bold">{r.year}</td>
                    <td className="py-1 pr-2">{num(r.vol_pnl)}</td>
                    <td className="py-1 pr-2">{num(r.basis_pnl)}</td>
                    <td className="py-1">{num(r.rate_pnl)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    );
  }

  // MerQube / CAIE
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-2">
        {(
          [
            ['l1', 'Layer 1 Vol Advantage'],
            ['l2', 'Layer 2 票息反解'],
            ['l3', 'Layer 3 梯队 / TRS'],
            ['lineage', '历史溯源'],
          ] as const
        ).map(([k, label]) => (
          <button
            key={k}
            type="button"
            onClick={() => setMqTab(k)}
            className={`px-3 py-1.5 text-xs rounded border ${
              mqTab === k ? 'bg-[#000066] text-white border-[#000066]' : 'bg-white text-[#000066] border-slate-200'
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {mqTab === 'l1' && (
        <div className="bg-white rounded-lg border border-slate-200 p-4">
          <div className="text-sm font-bold text-[#000066] mb-2">Layer 1 · 净值 / 杠杆 / 固定扣除拖累</div>
          <ResponsiveContainer width="100%" height={280}>
            <LineChart data={l1Nav}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis dataKey="d" tick={{ fontSize: 10 }} minTickGap={40} />
              <YAxis yAxisId="n" tick={{ fontSize: 10 }} />
              <YAxis yAxisId="l" orientation="right" tick={{ fontSize: 10 }} domain={[0, 'auto']} />
              <Tooltip />
              <Legend />
              <Line yAxisId="n" type="monotone" dataKey="mquslva" name="VolAdv" stroke={NAVY} dot={false} />
              <Line yAxisId="n" type="monotone" dataKey="spot" name="原生指数" stroke="#94A3B8" dot={false} strokeDasharray="4 4" />
              <Line yAxisId="l" type="monotone" dataKey="leverage" name="杠杆" stroke={GOLD} dot={false} />
            </LineChart>
          </ResponsiveContainer>
        </div>
      )}

      {mqTab === 'l2' && (
        <div className="bg-white rounded-lg border border-slate-200 p-4">
          <div className="text-sm font-bold text-[#000066] mb-2">Layer 2 · 内生反解票息 C(t₀)</div>
          <ResponsiveContainer width="100%" height={260}>
            <LineChart data={couponPath}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis dataKey="d" tick={{ fontSize: 10 }} minTickGap={40} />
              <YAxis tick={{ fontSize: 10 }} tickFormatter={(v) => `${(Number(v) * 100).toFixed(0)}%`} />
              <Tooltip formatter={(v: number) => pct(v)} />
              <Line type="monotone" dataKey="coupon_pa" name="年化票息" stroke={TEAL} dot={false} />
            </LineChart>
          </ResponsiveContainer>
        </div>
      )}

      {mqTab === 'l3' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div className="bg-white rounded-lg border border-slate-200 p-4">
            <div className="text-sm font-bold text-[#000066] mb-2">52+ 批次散点（剩余期限 vs MTM%）</div>
            <ResponsiveContainer width="100%" height={280}>
              <ScatterChart>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis type="number" dataKey="remaining_years" name="剩余年" tick={{ fontSize: 10 }} domain={[0, 5]} />
                <YAxis type="number" dataKey="mtm_pct" name="MTM%" tick={{ fontSize: 10 }} />
                <Tooltip cursor={{ strokeDasharray: '3 3' }} />
                <Scatter data={scatter} name="batches">
                  {scatter.map((row, i) => (
                    <Cell key={i} fill={STATUS_COLOR[row.status] || '#64748B'} />
                  ))}
                </Scatter>
              </ScatterChart>
            </ResponsiveContainer>
            <div className="flex flex-wrap gap-3 mt-2 text-[10px] text-slate-600">
              {Object.entries(STATUS_COLOR).slice(0, 5).map(([k, c]) => (
                <span key={k} className="inline-flex items-center gap-1">
                  <span className="w-2 h-2 rounded-full" style={{ background: c }} />
                  {k}
                </span>
              ))}
            </div>
          </div>
          <div className="bg-white rounded-lg border border-slate-200 p-4">
            <div className="text-sm font-bold text-[#000066] mb-2">TRS 账本</div>
            <div className="grid grid-cols-3 gap-2 text-center mb-3">
              <div className="p-2 bg-slate-50 rounded">
                <div className="text-[10px] text-slate-500">Receive</div>
                <div className="text-sm font-bold text-[#000066]">{num(mq.layer3?.trs?.receive_leg)}</div>
              </div>
              <div className="p-2 bg-slate-50 rounded">
                <div className="text-[10px] text-slate-500">Pay</div>
                <div className="text-sm font-bold text-[#000066]">{num(mq.layer3?.trs?.pay_leg)}</div>
              </div>
              <div className="p-2 bg-slate-50 rounded">
                <div className="text-[10px] text-slate-500">Net MTM%</div>
                <div className="text-sm font-bold text-[#000066]">{num(mq.layer3?.trs?.net_mtm_pct)}</div>
              </div>
            </div>
            <ResponsiveContainer width="100%" height={180}>
              <LineChart data={mq.layer3?.trs?.series || []}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="d" tick={{ fontSize: 10 }} minTickGap={40} />
                <YAxis tick={{ fontSize: 10 }} />
                <Tooltip />
                <Line type="monotone" dataKey="receive" name="Receive" stroke={NAVY} dot={false} />
                <Line type="monotone" dataKey="net_mtm_pct" name="Net MTM%" stroke={GOLD} dot={false} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </div>
      )}

      {mqTab === 'lineage' && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            {[
              ['平均年化票息', pct(kpis.avg_coupon_pa)],
              ['平均存续期', `${num(kpis.avg_tenure_years)}Y`],
              ['票息兑付率', pct(kpis.coupon_success_rate)],
              ['到期保本率', pct(kpis.principal_preserve_rate)],
            ].map(([label, val]) => (
              <div key={label} className="bg-white rounded-lg border border-slate-200 p-3">
                <div className="text-[10px] text-slate-500">{label}</div>
                <div className="text-lg font-bold text-[#000066]">{val}</div>
              </div>
            ))}
          </div>
          <div className="bg-white rounded-lg border border-slate-200 p-4">
            <div className="text-sm font-bold text-[#000066] mb-2">滚动 12M 收益率分布（红=尾部 &lt;-40%）</div>
            <ResponsiveContainer width="100%" height={220}>
              <BarChart data={hist.map((h) => ({ ...h, label: `${(h.x0 * 100).toFixed(0)}%` }))}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="label" tick={{ fontSize: 9 }} interval={2} />
                <YAxis tick={{ fontSize: 10 }} />
                <Tooltip />
                <Bar dataKey="n" name="count">
                  {hist.map((h, i) => (
                    <Cell key={i} fill={h.tail ? ROSE : NAVY} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
          <div className="bg-white rounded-lg border border-slate-200 p-4">
            <div className="text-sm font-bold text-[#000066] mb-2">CAIE vs MQAUTOCL vs Spot vs L1</div>
            <ResponsiveContainer width="100%" height={260}>
              <LineChart data={compareNav}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="d" tick={{ fontSize: 10 }} minTickGap={40} />
                <YAxis tick={{ fontSize: 10 }} />
                <Tooltip />
                <Legend />
                <Line type="monotone" dataKey="caie" name="CAIE" stroke={NAVY} dot={false} />
                <Line type="monotone" dataKey="mqautocl" name="MQAUTOCL" stroke={TEAL} dot={false} />
                <Line type="monotone" dataKey="l1" name="L1" stroke={GOLD} dot={false} />
                <Line type="monotone" dataKey="spot" name="Spot" stroke="#94A3B8" dot={false} strokeDasharray="4 4" />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </div>
      )}
    </div>
  );
};

export default AutocallableSnowballPanel;
