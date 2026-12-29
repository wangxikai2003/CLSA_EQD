import React, { useEffect, useMemo, useState } from 'react';
import { fetchHomWeights, type HomOptions, type HomSummary, type Row, type WeightComparison, type WeightLeg } from '../../../services/api_v1/homResearch';
import { BRAND, UI } from '../../../utils/brand';
import { BUCKET_LABEL, BUCKET_ORDER, lab, STATUS_LABEL, WEIGHT_LABEL } from './labels';
import { Replication } from './Research';
import { Bars, Card, cny, fmt, Kpis, Lines, pct, Segments, Table } from './ui';

const FIELDS = [
  { key: 'lots', label: '手数' }, { key: 'vega', label: 'Vega' }, { key: 'notional', label: '名义本金' },
];

export const WeightsView: React.FC<{ s: HomSummary; options: HomOptions }> = ({ s, options }) => {
  const snaps = s.weights.snapshots || [];
  const [date, setDate] = useState(snaps.length ? snaps[snaps.length - 1].date : '');
  const [w, setW] = useState<WeightComparison | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [field, setField] = useState('vega');

  useEffect(() => {
    let live = true;
    fetchHomWeights(s.id, date || undefined).then((r) => live && (setW(r), setErr(null))).catch((e) => live && setErr(String(e.message || e)));
    return () => { live = false; };
  }, [s.id, date]);

  const snap = w?.snapshot || snaps.find((x) => x.date === date) || null;
  const chart = useMemo(() => {
    const m = new Map<string, Row>();
    const add = (legs: WeightLeg[], k: 'actual' | 'theo') => legs.forEach((l) => {
      const key = `${l.strike}${l.cp}`;
      const o = m.get(key) || { key, strike: l.strike, cp: l.cp, label: `${l.strike}${l.cp}`, actual: 0, theo: 0 };
      o[k] += (l as any)[field] || 0;
      m.set(key, o);
    });
    if (snap) { add(snap.theoretical || [], 'theo'); add(snap.actual || [], 'actual'); }
    return [...m.values()].sort((a, b) => a.strike - b.strike);
  }, [snap, field]);
  const bucketAgg = useMemo(() => BUCKET_ORDER.map((b) => {
    const f = (legs: WeightLeg[] = []) => legs.filter((l) => l.bucket === b).reduce((x, l) => x + ((l as any)[field] || 0), 0);
    return { b, name: BUCKET_LABEL[b], actual: f(snap?.actual), theo: f(snap?.theoretical) };
  }), [snap, field]);

  const sel = s.weights.selection || {};
  const th = s.theoretical;
  const cmp: [string, (b: any) => any, (v: any) => string][] = [
    ['总收益', (b) => b.performance.total_return, (v) => pct(v)],
    ['年化收益', (b) => b.performance.annualized_return, (v) => pct(v)],
    ['年化波动', (b) => b.performance.annualized_vol, (v) => pct(v)],
    ['Sharpe', (b) => b.performance.sharpe, (v) => fmt(v)],
    ['最大回撤', (b) => b.performance.max_drawdown, (v) => pct(v)],
    ['成本前 P&L', (b) => b.attribution.accounting.option_mtm + b.attribution.accounting.futures_mtm, cny],
    ['交易成本', (b) => b.attribution.accounting.fees + b.attribution.accounting.spread_slippage, cny],
    ['总 P&L', (b) => b.attribution.accounting.total_pnl, cny],
    ['平均净 Vega', (b) => b.exposure.average.vega, cny],
    ['平均 Gross Vega', (b) => b.exposure.average.gross_vega, cny],
    ['平均 Put 翼 Vega', (b) => b.exposure.average.put_wing_vega, cny],
    ['平均 Call 翼 Vega', (b) => b.exposure.average.call_wing_vega, cny],
    ['平均 Gross 名义', (b) => b.exposure.average.gross_notional, cny],
    ['平均 Short Put 名义', (b) => b.exposure.average.short_put_notional, cny],
    ['平均入场矩暴露', (b) => b.trading.avg_entry_moment_exposure, cny],
    ['平均期权合约数', (b) => b.trading.avg_option_contracts, (v) => fmt(v, 1)],
    ['CVaR 95%', (b) => b.risk.cvar_95, cny],
    ['最大压力损失', (b) => b.risk.max_stress_loss, cny],
  ];
  const expSeries = useMemo(() => (th ? s.daily.date.map((date, i) => ({
    date, a: s.daily.gross_notional[i], t: th.daily.gross_notional[i], av: s.daily.vega[i], tv: th.daily.vega[i],
  })) : []), [s, th]);
  const methods = options.strategies.find((x) => x.id === s.strategy_id)?.weights || [];
  const yF = field === 'lots' ? (v: any) => fmt(v, 1) : cny;

  return (
    <div className="space-y-4">
      <Card title={`权重方法：${lab(WEIGHT_LABEL, s.weights.method)}`} hint={`理论核 ${s.weights.kernel}，x = ln(K/F)，Long 方向为正。`}>
        <p className="text-xs text-slate-700">{s.weights.definition}</p>
        <p className={`${UI.subtitle} mt-1`}>{s.replication_note}</p>
        <details className="mt-2 text-[11px]">
          <summary className={`cursor-pointer ${UI.title}`}>本策略全部权重定义</summary>
          <ul className="mt-1 space-y-1">
            {methods.map((m) => <li key={m}><b>{lab(WEIGHT_LABEL, m)}</b>（{m}）：{options.weight_definitions[m]}</li>)}
          </ul>
        </details>
      </Card>

      <div className="grid xl:grid-cols-5 gap-4">
        <Card className="xl:col-span-2" title="实际组合 vs 理论权重组合"
          hint={th ? `日收益相关系数 ${fmt(th.corr_with_actual)}；理论组合${th.risk_applied ? '已' : '未'}施加风险限额` : '本次回测未运行理论组合'}>
          <Table maxH={520} data={cmp.map(([label, g, f]) => ({ label, a: f(g(s)), t: th ? f(g(th)) : '—' }))} cols={[
            { key: 'label', label: '指标', left: true }, { key: 'a', label: '实际' }, { key: 't', label: '理论' },
          ]} />
        </Card>
        <div className="xl:col-span-3 space-y-4">
          {th && <>
            <Card title="Gross 名义对照"><Lines data={expSeries} height={220} series={[{ key: 'a', label: '实际' }, { key: 't', label: '理论', color: BRAND.navy40, dash: true }]} /></Card>
            <Card title="净 Vega 对照"><Lines data={expSeries} height={220} series={[{ key: 'av', label: '实际' }, { key: 'tv', label: '理论', color: BRAND.navy40, dash: true }]} /></Card>
          </>}
        </div>
      </div>

      <Replication s={s} />

      <Card title="单个 Vintage 权重分布" hint={snap ? `${snap.date} 开仓 · 到期 ${snap.expiry} · 远期 ${fmt(snap.forward, 1)}` : '无权重快照'} right={
        <div className="flex gap-2 items-center">
          <select aria-label="权重日期" className={`${UI.input} text-xs px-2 py-1`} value={date} onChange={(e) => setDate(e.target.value)}>
            {snaps.map((x) => x.date).reverse().map((d) => <option key={d}>{d}</option>)}
          </select>
          <Segments name="权重口径" items={FIELDS} value={field} onChange={setField} />
        </div>
      }>
        {err && <p className={`${UI.neg} text-xs`}>{err}</p>}
        {snap?.strip && (
          <div className="mb-3"><Kpis items={[
            { label: '理论档位数', value: fmt(snap.strip.n_strikes, 0), note: `剔除异常档 ${snap.strip.dropped_strikes ?? 0}` },
            { label: '实际腿数', value: snap.actual.length },
            { label: '下沿覆盖（σ）', value: fmt(snap.strip.coverage_lo_sd) },
            { label: '上沿覆盖（σ）', value: fmt(snap.strip.coverage_hi_sd) },
            { label: '隐含 Skew', value: fmt(snap.strip.implied_skew) },
            { label: '隐含 Kurt', value: fmt(snap.strip.implied_kurt) },
          ]} /></div>
        )}
        <div className="grid xl:grid-cols-3 gap-3">
          <div className="xl:col-span-2">
            <Bars data={chart} x="label" xLabel="行权价" yFmt={yF} height={260} series={[
              { key: 'actual', label: '实际交易组合' }, { key: 'theo', label: '理论权重组合', color: BRAND.navy20 },
            ]} />
          </div>
          <Bars data={bucketAgg} x="name" xLabel="档位" yFmt={yF} height={260} series={[
            { key: 'actual', label: '实际' }, { key: 'theo', label: '理论', color: BRAND.navy20 },
          ]} />
        </div>
        <Table maxH={260} data={snap?.actual || []} cols={[
          { key: 'contract', label: '实际合约', left: true }, { key: 'bucket', label: '档位', left: true, f: (v) => lab(BUCKET_LABEL, v) },
          { key: 'moneyness', label: 'K/F', f: (v) => fmt(v, 3) }, { key: 'delta', label: 'Δ', f: (v) => fmt(v, 3) },
          { key: 'iv', label: 'IV', f: (v) => pct(v, 1) }, { key: 'lots', label: '手数', f: (v) => fmt(v, 0), sign: true },
          { key: 'vega', label: 'Vega', f: cny, sign: true }, { key: 'notional', label: '名义', f: cny, sign: true },
        ]} />
      </Card>

      <Card title="选券与缺档记录" hint={`缺档处理：${s.config.construction.missing_strike_mode === 'skip' ? '跳过' : '容差内最近可交易合约'}；合并档位 ${sel.merged ?? 0} 次。只使用实际挂牌合约。`}>
        <div className="grid xl:grid-cols-3 gap-4">
          <div className="space-y-3">
            <Table maxH={220} data={Object.entries(sel.reasons || {}).map(([k, v]) => ({ k, v }))} cols={[{ key: 'k', label: '原因', left: true }, { key: 'v', label: '次数' }]} />
            <Table maxH={220} data={(sel.by_bucket || []).map((b: Row) => ({ ...b, err: sel.avg_error?.[b.bucket] }))} cols={[
              { key: 'bucket', label: '档位', left: true, f: (v) => lab(BUCKET_LABEL, v) },
              { key: 'status', label: '状态', left: true, f: (v) => lab(STATUS_LABEL, v) },
              { key: 'count', label: '次数' }, { key: 'err', label: '平均偏差', f: (v) => fmt(v, 3) },
            ]} />
          </div>
          <div className="xl:col-span-2">
            <Table data={(sel.issues || []).slice().reverse()} empty="无替代或跳过记录" cols={[
              { key: 'date', label: '日期', left: true }, { key: 'bucket', label: '档位', left: true, f: (v) => lab(BUCKET_LABEL, v) },
              { key: 'status', label: '状态', left: true, f: (v) => lab(STATUS_LABEL, v) }, { key: 'reason', label: '原因', left: true },
              { key: 'target', label: '目标', f: (v) => fmt(v, 3) }, { key: 'target_strike', label: '目标 K', f: (v) => fmt(v, 0) },
              { key: 'actual_strike', label: '实际 / 最近 K', f: (v, r) => v ?? r.nearest_strike ?? '—' },
              { key: 'actual_delta', label: 'Δ', f: (v, r) => fmt(v ?? r.nearest_delta, 3) },
            ]} />
          </div>
        </div>
      </Card>
    </div>
  );
};
