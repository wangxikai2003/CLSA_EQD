import React, { createContext, useContext, useMemo, useState } from 'react';
import { CartesianGrid, ReferenceLine, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis, ZAxis } from 'recharts';
import type { HomMetricPack, HomResearch, HomSummary, Row } from '../../../services/api_v1/homResearch';
import { BRAND, CHART_GRID, CHART_TOOLTIP, UI } from '../../../utils/brand';
import { BUCKET_LABEL, lab } from './labels';
import { Bars, Card, cny, fmt, Lines, Notice, pct, seriesRows, Table, Toggles, type Col, type Series } from './ui';

export type ResearchState = { data: HomResearch | null; err: string | null; loading: boolean };
export const ResearchContext = createContext<ResearchState>({ data: null, err: null, loading: false });
export const useResearch = () => useContext(ResearchContext);

/** Renders once derived research data is available. */
export const Derived: React.FC<{ children: (r: HomResearch) => React.ReactNode; title?: string }> = ({ children, title }) => {
  const r = useResearch();
  if (r.data) return <>{children(r.data)}</>;
  if (r.loading) return <Notice>{title ? `${title}：` : ''}正在从已保存的实验生成研究数据…</Notice>;
  if (r.err) return <Notice>{title || '研究数据'}暂不可用：{r.err}。已保存的基础回测结果仍可查看。</Notice>;
  return null;
};

const WINDOWS: ['1y' | '3y' | '5y' | 'max', string][] = [['1y', '1 Year'], ['3y', '3 Year'], ['5y', '5 Year'], ['max', 'Since inception']];

export const metricCols: Col[] = [
  { key: 'total_return', label: '区间收益', f: (v) => pct(v), sign: true },
  { key: 'ann_return', label: 'Ann. Return', f: (v) => pct(v), sign: true },
  { key: 'ann_vol', label: 'Ann. Vol', f: (v) => pct(v) },
  { key: 'sharpe', label: 'Sharpe', f: (v) => fmt(v), sign: true },
  { key: 'sortino', label: 'Sortino', f: (v) => fmt(v) },
  { key: 'mdd', label: 'MDD', f: (v) => pct(v) },
  { key: 'mdd_vol', label: 'MDD / Vol', f: (v) => fmt(v) },
  { key: 'calmar', label: 'Calmar', f: (v) => fmt(v) },
  { key: 'win_rate', label: '日胜率', f: (v) => pct(v, 1) },
  { key: 'pct_positive_months', label: '% +Months', f: (v) => (v == null ? '—' : `${fmt(v, 1)}%`) },
  { key: 'worst_month', label: '最差月', f: (v) => pct(v, 1), sign: true },
  { key: 'pnl', label: 'P&L', f: cny, sign: true },
  { key: 'n_days', label: 'Days' },
];

export const MetricsPanel: React.FC = () => {
  const [src, setSrc] = useState('primary');
  return (
    <Derived title="绩效指标">
      {(r) => {
        const pack: HomMetricPack = src === 'theo' && r.theoretical_metrics ? r.theoretical_metrics : r;
        const win = WINDOWS.map(([k, l]) => ({ ...pack.metrics[k], label: l }));
        const yr = pack.yearly_metrics.map((m) => ({ ...m, label: String(m.year) }));
        const first: Col = {
          key: 'label', label: 'Window', left: true, f: (v, m) => (m.header ? <span className="text-[10px] font-bold uppercase tracking-wide text-slate-500">Calendar year</span> :
            <div>
              <b className="text-[#000066]">{v}</b>{m.full_window === false && <span className="ml-1 text-[9px] text-slate-400">（样本不足）</span>}
              <div className="text-[9px] text-slate-400 font-mono">{m.start} → {m.end}</div>
            </div>
          ),
        };
        return (
          <Card title="绩效指标" hint="1/3/5 年窗口从回测结束日向前截取；Calendar year 按自然年切分，不完整年份同样按实际交易日年化。Sharpe 以 rf=0、252 交易日年化，与上方收益指标同一口径。"
            right={r.theoretical_metrics ? <Toggles items={[{ key: 'primary', label: '实际组合' }, { key: 'theo', label: '理论组合' }]} value={src} onChange={setSrc} /> : undefined}>
            <div data-testid="hom-metrics">
              <Table maxH={1400} data={yr.length ? [...win, { header: true }, ...yr] : win}
                cols={[first, ...metricCols.map((c) => ({ ...c, f: (v: any, m: Row) => (m.header ? '' : c.f ? c.f(v, m) : v) }))]} />
            </div>
          </Card>
        );
      }}
    </Derived>
  );
};

const GREEK_OPTS = [
  { key: 'eod_delta', label: 'Dollar Δ' }, { key: 'eod_gamma', label: 'Γ_c' }, { key: 'eod_vega', label: 'ν' }, { key: 'eod_theta', label: 'Θ' },
];
const GREEK_GROUPS = [
  { key: 'call', label: 'Call', color: BRAND.blue }, { key: 'put', label: 'Put', color: BRAND.citicRed },
  { key: 'future', label: 'Future', color: BRAND.muted }, { key: 'total', label: '合计', color: BRAND.ink },
];

export const GreeksSeries: React.FC = () => {
  const [g, setG] = useState('eod_vega');
  const [on, setOn] = useState(['call', 'put', 'future', 'total']);
  const r = useResearch().data;
  const gs = r?.greeks_series;
  const data = useMemo(() => seriesRows(gs), [gs]);
  return (
    <Derived title="Greeks 时间序列">
      {() => (
        <Card title="Greeks 时间序列" hint="日终按 Call / Put / Future 加总。Dollar Δ = n·δ·m·F；Γ_c = n·γ·m·F²·0.01；ν 为 +1 vol pt；Θ 为 1 日。点击日期打开当日台账。"
          right={<div className="flex flex-wrap gap-2">
            <Toggles label="指标" items={GREEK_OPTS} value={g} onChange={setG} />
            <Toggles label="显示" items={GREEK_GROUPS} value={on} onChange={(k) => setOn((p) => (p.includes(k) ? p.filter((x) => x !== k) : [...p, k]))} />
          </div>}>
          {gs ? (
            <Lines data={data} height={260} testId="hom-greeks" series={GREEK_GROUPS.filter((x) => on.includes(x.key)).map((x) => ({
              key: `${x.key}_${g}`, label: x.label, color: x.color, dash: x.key === 'total',
            }))} />
          ) : <Notice>该实验没有逐日持仓记录，无法按 Call / Put 拆分 Greeks。</Notice>}
        </Card>
      )}
    </Derived>
  );
};

export const GreeksCross: React.FC<{ rows: Row[] }> = ({ rows }) => {
  const [g, setG] = useState('eod_vega');
  const [tenor, setTenor] = useState('all');
  const [cp, setCp] = useState('all');
  const opts = rows.filter((r) => r.asset_type === 'OPTION' && Math.abs(r.curr_pos || 0) > 1e-9);
  const exps = [...new Set(opts.map((r) => r.expiry as string))].sort();
  const near = exps[0];
  const f = opts.filter((r) => (tenor === 'all' || (tenor === 'near') === (r.expiry === near)) && (cp === 'all' || r.cp === cp));
  const agg = (key: string) => {
    const m = new Map<any, Row>();
    f.forEach((r) => {
      const o = m.get(r[key]) || { [key]: r[key], C: 0, P: 0 };
      o[r.cp] += r[g] || 0;
      m.set(r[key], o);
    });
    return [...m.values()].sort((a, b) => (a[key] > b[key] ? 1 : -1));
  };
  const series: Series[] = [{ key: 'C', label: 'Call', color: BRAND.blue }, { key: 'P', label: 'Put', color: BRAND.citicRed }];
  if (!opts.length) return <p className={UI.subtitle}>当日无期权持仓，无法显示横截面 Greeks。</p>;
  return (
    <div className="space-y-2" data-testid="hom-greeks-cross">
      <div className="flex flex-wrap gap-2">
        <span className={`${UI.title} text-[11px]`}>当日横截面 Greeks</span>
        <Toggles label="指标" items={GREEK_OPTS} value={g} onChange={setG} />
        <Toggles label="到期" items={[{ key: 'all', label: '全部' }, { key: 'near', label: `近月 ${near?.slice(5)}` }, { key: 'far', label: '远月', disabled: exps.length < 2 }]} value={tenor} onChange={setTenor} />
        <Toggles label="Call/Put" items={[{ key: 'all', label: '全部' }, { key: 'C', label: 'Call' }, { key: 'P', label: 'Put' }]} value={cp} onChange={setCp} />
      </div>
      <div className="grid lg:grid-cols-2 gap-3">
        <Bars data={agg('strike')} x="strike" xLabel="行权价" series={series} stacked height={200} />
        <Bars data={agg('expiry')} x="expiry" xLabel="到期日" series={series} stacked height={200} />
      </div>
    </div>
  );
};

const pct1 = (v: any) => pct(v, 1);
const two = (v: any) => fmt(v, 2);

export const VolSeries: React.FC = () => (
  <Derived title="IV / Skew 序列">{(r) => <VolInner r={r} />}</Derived>
);

const VolInner: React.FC<{ r: HomResearch }> = ({ r }) => {
  const meta = r.iv_meta;
  const data = useMemo(() => seriesRows(r.iv_history), [r]);
  const curve: Series[] = [
    { key: 'atm_iv', label: 'ATM IV', color: BRAND.blue },
    { key: 'put25_iv', label: '25Δ Put', color: BRAND.citicRed },
    { key: 'call25_iv', label: '25Δ Call', color: BRAND.navy40 },
    ...meta.bucket_series.map((b, i) => ({
      key: b.key, label: `${lab(BUCKET_LABEL, b.bucket)} ${Math.round(b.delta * 100)}Δ`,
      color: [BRAND.ink, BRAND.navy60, BRAND.navy80, BRAND.citicRed][i % 4], dash: true,
    })),
    { key: 'ivar_vol', label: '条带模型无关 IV', color: BRAND.navy20 },
  ];
  const [on, setOn] = useState(['atm_iv', 'put25_iv', 'call25_iv', 'rv']);
  const [sp, setSp] = useState('risk_reversal');
  const spreads = [
    { key: 'risk_reversal', label: '25Δ RR (C−P)' }, { key: 'put25_minus_atm', label: 'Put25−ATM' },
    { key: 'call25_minus_atm', label: 'Call25−ATM' }, { key: 'implied_moment', label: meta.moment === 'implied_skew' ? '隐含 Skew' : '隐含 Kurt' },
    { key: 'atm_iv', label: 'ATM IV' },
  ];
  const sf = sp === 'implied_moment' ? two : (v: any) => pct(v, 1);
  const last = data[data.length - 1] || {};
  const rvKey = meta.prior_history ? 'rv30' : 'rv20';
  const prem = useMemo(() => seriesRows(r.premium_history), [r]);
  const unitKeys = Object.keys(r.premium_history || {}).filter((k) => k.startsWith('unit_'));
  const [pm, setPm] = useState('cash');
  return (
    <div className="space-y-4">
      <Card title="反解 IV 与已实现波动率" hint={`参考到期取满足最小 DTE 的最近期权链，在 OTM 翼上按 Delta 插值。期末参考 DTE ${fmt(last.ref_dte, 0)}。IV 按 T=日历日/252 报价，RV 按交易日 ×√252 年化，两者量级接近但日计数口径不同。`}
        right={<div className="max-w-xl flex justify-end"><Toggles label="显示" items={[...curve.map((c) => ({ key: c.key, label: c.label, color: c.color })), { key: 'rv', label: `RV ${rvKey.slice(2)}D`, color: BRAND.muted }]}
          value={on} onChange={(k) => setOn((p) => (p.includes(k) ? p.filter((x) => x !== k) : [...p, k]))} /></div>}>
        <Lines data={data} zoom height={300} yFmt={pct1} zero={false} testId="hom-iv" series={[
          ...curve.filter((c) => on.includes(c.key)),
          ...(on.includes('rv') ? [{ key: rvKey, label: `RV ${rvKey.slice(2)}D`, color: BRAND.muted }] : []),
        ]} />
      </Card>

      <Card title="Skew / 矩参考与滚动中位数" right={<Toggles label="序列" items={spreads} value={sp} onChange={setSp} />}
        hint={`中位数与分位只用此前最多 ${meta.median_window} 个有效观测（至少 ${meta.median_min_obs} 个，不含当日）。${meta.prior_history ? '回测开始前的行情也参与计算。' : '仅使用实验内数据。'} 期末值 ${sf(last[sp])}，历史分位 ${pct(last[`${sp}_pctile`], 0)}。`}>
        <Lines data={data} zoom height={280} yFmt={sf} rFmt={(v) => pct(v, 0)} testId="hom-skew" series={[
          { key: sp, label: spreads.find((x) => x.key === sp)!.label, color: BRAND.blue },
          { key: `${sp}_median`, label: `${meta.median_window}日滚动中位数`, color: BRAND.citicRed, dash: true },
          { key: `${sp}_pctile`, label: '历史分位（右轴）', color: BRAND.navy20, right: true },
        ]} />
      </Card>

      <Card title="隐含矩 vs 已实现矩" hint={`${r.hom.implied_vs_realized.implied_key} 对比 ${r.hom.implied_vs_realized.realized_key}（M${meta.moment === 'implied_skew' ? 3 : 4} 的 20 日均值）。右轴为按策略方向累计的理论矩互换单位收益（已实现 − 前一日隐含），仅作研究参考。`}>
        <MomentInner r={r} />
      </Card>

      {r.premium_history && (
        <Card title="开仓权利金 Premium" hint="每个开仓日的新 Vintage。现金流按成交前收盘价计；单位权利金为 收盘价 / F，按手数加权。"
          right={<Toggles items={[{ key: 'cash', label: '权利金现金流' }, { key: 'ratio', label: '收/付比' }, { key: 'unit', label: '单位权利金 / F' }, { key: 'iv', label: '入场 IV' }]} value={pm} onChange={setPm} />}>
          {pm === 'cash' && <Lines data={prem} zoom series={[{ key: 'premium_received', label: '收取权利金', color: BRAND.citicRed }, { key: 'premium_paid', label: '支付权利金', color: BRAND.blue }]} />}
          {pm === 'ratio' && <Lines data={prem} zoom yFmt={two} zero={false} series={[{ key: 'cashflow_ratio', label: '收取 / 支付' }]} />}
          {pm === 'unit' && <Lines data={prem} zoom yFmt={(v) => pct(v, 2)} zero={false} series={unitKeys.map((k) => ({ key: k, label: lab(BUCKET_LABEL, k.slice(5)) }))} />}
          {pm === 'iv' && <Lines data={prem} zoom yFmt={pct1} zero={false} series={unitKeys.map((k) => ({ key: `iv_${k.slice(5)}`, label: lab(BUCKET_LABEL, k.slice(5)) }))} />}
        </Card>
      )}
    </div>
  );
};

const MomentInner: React.FC<{ r: HomResearch }> = ({ r }) => {
  const d = useMemo(() => seriesRows(r.hom.implied_vs_realized), [r]);
  return (
    <Lines data={d} zoom height={260} yFmt={two} rFmt={(v) => fmt(v, 0)} series={[
      { key: 'implied', label: 'Implied' }, { key: 'realized', label: 'Realized 20D', color: BRAND.navy40 },
      { key: 'spread_cum', label: '理论矩互换累计（右轴）', color: BRAND.citicRed, dash: true, right: true },
    ]} />
  );
};

export const Replication: React.FC<{ s: HomSummary }> = ({ s }) => (
  <Derived title="复制精度">{(r) => (r.hom.replication_scatter ? <RepInner s={s} r={r} /> : null)}</Derived>
);

const RepInner: React.FC<{ s: HomSummary; r: HomResearch }> = ({ s, r }) => {
  const rep = r.hom.replication_scatter!;
  const [f, setF] = useState('daily');
  const daily = useMemo(() => s.daily.date.map((d: string, i: number) => ({ d, theo: s.theoretical!.daily.net_pnl[i], actual: s.daily.net_pnl[i] })), [s]);
  const pts = f === 'daily' ? daily : rep.monthly_points;
  const fit = f === 'daily' ? rep.daily : rep.monthly;
  return (
    <Card title="复制精度（理论组合 vs 实际组合）" hint={`OLS：实际 P&L = α + β·理论 P&L。R²=${fmt(fit.r2, 3)}，β=${fmt(fit.beta, 3)}，样本 ${fit.n}。实际日 P&L 对理论矩互换单位收益的 R²=${fmt(r.hom.swap_fit?.r2, 3)}。`}
      right={<Toggles items={[{ key: 'daily', label: '日度' }, { key: 'monthly', label: '月度' }]} value={f} onChange={setF} />}>
      <div style={{ height: 280 }} data-testid="hom-replication">
        <ResponsiveContainer>
          <ScatterChart margin={{ top: 5, right: 16, left: 4, bottom: 16 }}>
            <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID} />
            <XAxis type="number" dataKey="theo" name="理论" tick={{ fontSize: 10 }} tickFormatter={cny} label={{ value: '理论组合 P&L（元）', position: 'insideBottom', offset: -10, fontSize: 10, fill: BRAND.muted }} />
            <YAxis type="number" dataKey="actual" name="实际" tick={{ fontSize: 10 }} tickFormatter={cny} width={58} />
            <ZAxis range={f === 'daily' ? [8, 8] : [30, 30]} />
            <ReferenceLine x={0} stroke={BRAND.muted} /><ReferenceLine y={0} stroke={BRAND.muted} />
            <Tooltip contentStyle={CHART_TOOLTIP} formatter={(v: any) => cny(v)} labelFormatter={() => ''}
              content={({ payload }) => (payload?.[0] ? <div style={CHART_TOOLTIP} className="border">{payload[0].payload.d}<br />理论 {cny(payload[0].payload.theo)}<br />实际 {cny(payload[0].payload.actual)}</div> : null)} />
            <Scatter data={pts} fill={BRAND.blue} fillOpacity={0.55} isAnimationActive={false} />
          </ScatterChart>
        </ResponsiveContainer>
      </div>
    </Card>
  );
};
