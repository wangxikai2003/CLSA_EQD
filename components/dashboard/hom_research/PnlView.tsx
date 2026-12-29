import React, { useMemo, useState } from 'react';
import type { HomResearch, HomSummary, Row } from '../../../services/api_v1/homResearch';
import { BRAND, CHART_SERIES, UI } from '../../../utils/brand';
import { ATTR_LABEL, BUCKET_LABEL, BUCKET_ORDER, COST_LABEL, costModeOf, costModeText, DECOMP_LABEL, lab, STATUS_LABEL } from './labels';
import { Derived } from './Research';
import { Bars, Card, cny, CsvButton, cumulate, fmt, Kpis, Lines, pct, rows, seriesRows, signClass, Table, Tag, Toggles } from './ui';

const DECOMP_COLOR: Record<string, string> = {
  vega: BRAND.blue, skew: BRAND.citicRed, surface: BRAND.navy20, theta: BRAND.navy60, gamma: BRAND.ink,
  net_delta: BRAND.navy40, expiry: BRAND.navy80, residual: BRAND.muted, cost: BRAND.citicRed,
};

const Decomposition: React.FC<{ s: HomSummary; r: HomResearch }> = ({ s, r }) => {
  const [split, setSplit] = useState('side');
  const items = r.pnl_contribution.items.filter((x) => x.pnl !== 0 || x.name === 'cost');
  const decomp = useMemo(() => seriesRows(r.pnl_decomposition), [r]);
  const daily = useMemo(() => seriesRows(r.daily_greeks), [r]);
  const parts = !r.pnl_split ? [] : split === 'side' ? ['long', 'short'] : split === 'cp' ? ['call', 'put']
    : BUCKET_ORDER.map((b) => `bucket_${b}`).filter((k) => r.pnl_split![k]);
  const splitRows = useMemo(() => {
    if (!r.pnl_split) return [];
    const keys = Object.keys(r.pnl_split).filter((k) => k !== 'dates');
    const base = seriesRows(r.pnl_split, keys).map((x, i) => ({ ...x, fut: s.daily.futures_mtm[i], cost: -s.daily.total_cost[i], net: s.daily.net_pnl[i] }));
    return cumulate(base, [...keys, 'fut', 'cost', 'net']);
  }, [s, r]);
  const dayAttr = useMemo(() => {
    if (!r.pnl_split) return [];
    return seriesRows(r.pnl_split, ['long', 'short']).map((x, i) => ({ ...x, fut: s.daily.futures_mtm[i], cost: -s.daily.total_cost[i] }));
  }, [s, r]);
  const name = (k: string) => ({ long: 'Long opt', short: 'Short opt', call: 'Call', put: 'Put' } as Record<string, string>)[k] || lab(BUCKET_LABEL, k.replace('bucket_', ''));
  const color = (k: string, i: number) => ({ long: BRAND.blue, short: BRAND.citicRed, call: BRAND.blue, put: BRAND.citicRed,
    bucket_deep_otm_put: BRAND.citicRed, bucket_otm_put: BRAND.citicRed, bucket_atm: BRAND.navy80,
    bucket_otm_call: BRAND.blue, bucket_deep_otm_call: BRAND.blue,
  } as Record<string, string>)[k] || CHART_SERIES[i % CHART_SERIES.length];
  return (
    <>
      {r.pnl_split && (
        <div className="grid xl:grid-cols-2 gap-4">
          <Card title="Cumulative PnL Attribution" hint="期权分组 MTM + 期货对冲 − 交易成本 = 净 P&L。"
            right={<Toggles items={[{ key: 'side', label: '多/空' }, { key: 'cp', label: 'Call/Put' }, { key: 'bucket', label: '档位' }]} value={split} onChange={setSplit} />}>
            <Lines data={splitRows} recalc="zero" height={280} testId="hom-split" series={[
              { key: 'net', label: 'Net', color: BRAND.ink, width: 2.2 },
              ...parts.map((k, i) => ({ key: k, label: name(k), color: color(k, i), dash: k.includes('deep') })),
              { key: 'fut', label: 'Futures hedge', color: BRAND.navy40 },
              { key: 'cost', label: '−Cost', color: BRAND.muted, dash: true },
            ]} />
          </Card>
          <Card title="Daily PnL Attribution" hint="日度分项堆叠。贴边滑条可缩放，点击日期打开台账。">
            <Bars data={dayAttr} x="date" xLabel="日期" stacked height={280} series={[
              { key: 'long', label: 'Long opt', color: BRAND.blue }, { key: 'short', label: 'Short opt', color: BRAND.citicRed },
              { key: 'fut', label: 'Futures hedge', color: BRAND.navy40 }, { key: 'cost', label: '−Cost', color: BRAND.muted },
            ]} />
          </Card>
        </div>
      )}
      <div className="grid xl:grid-cols-2 gap-4">
        <Card title="Cumulative Greeks PnL" hint="Net Delta = 期权 Delta 归因 + 期货 MTM；基差未单独拆分。">
          <Lines data={decomp} recalc="zero" height={300} series={items.filter((x) => x.name !== 'cost').map((x) => ({
            key: `${x.name}_pnl`, label: lab(DECOMP_LABEL, x.name), color: DECOMP_COLOR[x.name], dash: x.name === 'residual',
          }))} />
        </Card>
        <Card title="Daily Greeks PnL" hint="Vega 与 Skew 用左轴，Gamma 与 Theta 用右轴。">
          <Bars data={daily} x="date" xLabel="日期" height={300} stacked series={[
            { key: 'vega_pnl', label: 'Vega（左轴）', color: DECOMP_COLOR.vega }, { key: 'skew_pnl', label: 'Skew（左轴）', color: DECOMP_COLOR.skew },
            { key: 'gamma_pnl', label: 'Gamma（右轴）', color: DECOMP_COLOR.gamma, right: true }, { key: 'theta_pnl', label: 'Theta（右轴）', color: DECOMP_COLOR.theta, right: true },
          ]} />
        </Card>
      </div>
      <Card title="PnL Risk Contribution" right={<CsvButton name={`hom_contribution_${s.id}.csv`} cols={['name', 'pnl', 'pct_of_total', 'variance_share', 'ann_vol']} data={items} />}
        hint="占比 = 分项 / 总 P&L（总 P&L 接近 0 或为负时请结合金额看）。风险贡献 = cov(分项, 总 P&L) / var(总 P&L)，各项之和为 100%。">
        <div data-testid="hom-contribution"><Table data={[...items, { name: 'total', pnl: r.pnl_contribution.total_pnl, pct_of_total: 100, variance_share: 1 }]} cols={[
          { key: 'name', label: '分项', left: true, f: (v) => (v === 'total' ? <b>Total PnL</b> : <span style={{ color: DECOMP_COLOR[v] }} className="font-bold">{lab(DECOMP_LABEL, v)}</span>) },
          { key: 'pnl', label: 'P&L（元）', f: cny, sign: true },
          { key: 'pct_of_total', label: '占总 P&L', f: (v) => (v == null ? '—' : `${fmt(v, 1)}%`) },
          { key: 'variance_share', label: '日波动风险贡献', f: (v) => pct(v, 1) },
          { key: 'ann_vol', label: '年化波动（元）', f: cny },
        ]} /></div>
      </Card>
    </>
  );
};

export type Drill = { date?: string; contract?: string; vintage_id?: string };

const ATTRS = Object.keys(ATTR_LABEL);

export const PnlView: React.FC<{ s: HomSummary; onDrill: (d: Drill) => void }> = ({ s, onDrill }) => {
  const a = s.attribution;
  const acc = a.accounting;
  const bucketKey = s.weights.order === 3 ? 'skew' : 'surface';
  const [attr, setAttr] = useState(bucketKey);
  const comps: Row[] = a.option_components || [];
  const comp = (n: string) => comps.find((c) => c.name === n)?.pnl || 0;

  const allDaily = useMemo(() => rows(s.daily), [s]);
  const cum = useMemo(() => rows(s.daily, ['cum_pnl', 'cum_option_mtm', 'cum_futures_mtm', 'cum_cost']).map((r) => ({
    ...r, cost: -(r.cum_cost || 0),
  })), [s]);
  const daily = useMemo(() => rows(s.daily, ['net_pnl', 'option_mtm', 'futures_mtm', 'fees', 'spread_slippage', 'total_cost']), [s]);
  const attrCum = useMemo(() => {
    const keys = ATTRS.map((k) => `attr_${k}`);
    return cumulate(rows(s.daily, [...keys, 'futures_mtm']), [...keys, 'futures_mtm']).map((r) => ({
      ...r, hedged_delta: r.attr_delta + r.futures_mtm,
    }));
  }, [s]);
  const costCum = useMemo(() => {
    const keys = Object.keys(COST_LABEL).map((k) => `cost_${k}`);
    return cumulate(rows(s.daily, keys), keys);
  }, [s]);
  const buckets = (a.by_bucket || []).slice().sort((x: Row, y: Row) => BUCKET_ORDER.indexOf(x.bucket) - BUCKET_ORDER.indexOf(y.bucket));
  const hedgeAdj = comp('delta') + acc.futures_mtm;

  const focus = s.weights.order === 3 ? [
    { label: 'Skew 归因', value: cny(comp('skew')), raw: comp('skew'), note: '隐含 smile 斜率变化' },
    { label: 'Put 翼期权 MTM', value: cny(sum(buckets, 'put')), raw: sum(buckets, 'put') },
    { label: 'Call 翼期权 MTM', value: cny(sum(buckets, 'call')), raw: sum(buckets, 'call') },
    { label: '对冲后 Delta', value: cny(hedgeAdj), raw: hedgeAdj, note: 'Delta 归因 + 期货 MTM' },
  ] : [
    { label: 'Theta + Gamma', value: cny(comp('theta') + comp('gamma')), raw: comp('theta') + comp('gamma') },
    { label: '其余曲面归因', value: cny(comp('surface')), raw: comp('surface') },
    { label: '深尾翼 MTM', value: cny(sum(buckets, 'deep')), raw: sum(buckets, 'deep') },
    { label: 'Vega（ATM 水平）', value: cny(comp('vega')), raw: comp('vega') },
    { label: '对冲后 Delta', value: cny(hedgeAdj), raw: hedgeAdj, note: 'Delta 归因 + 期货 MTM' },
  ];

  return (
    <div className="space-y-4">
      <Card title="会计口径" hint={`总 P&L = 期权 MTM + 期货 MTM − 手续费 − 价差和滑点。对账误差：会计 ${acc.check_error?.toFixed?.(6) ?? 0}，逐腿 MTM ${acc.leg_mtm_error?.toFixed?.(6) ?? 0}，逐腿成本 ${acc.leg_cost_error?.toFixed?.(6) ?? 0}`}>
        <Kpis items={[
          { label: '期权 MTM', value: cny(acc.option_mtm), raw: acc.option_mtm },
          { label: '期货 MTM', value: cny(acc.futures_mtm), raw: acc.futures_mtm },
          { label: '手续费', value: cny(-acc.fees), raw: -acc.fees },
          { label: '价差和滑点（估算）', value: cny(-acc.spread_slippage), raw: -acc.spread_slippage },
          { label: '成本前 P&L', value: cny(acc.option_mtm + acc.futures_mtm), raw: acc.option_mtm + acc.futures_mtm },
          { label: '总 P&L', value: cny(acc.total_pnl), raw: acc.total_pnl },
          ...focus,
        ]} />
      </Card>

      <div className="grid xl:grid-cols-2 gap-4">
        <Card title="累计 P&L（元）">
          <Lines data={cum} recalc="zero" series={[
            { key: 'cum_pnl', label: '总 P&L' },
            { key: 'cum_option_mtm', label: '期权 MTM', color: CHART_SERIES[2] },
            { key: 'cum_futures_mtm', label: '期货 MTM', color: CHART_SERIES[4] },
            { key: 'cost', label: '成本', color: BRAND.citicRed, dash: true },
          ]} />
        </Card>
        <Card title="每日净 P&L（元）">
          <Bars data={daily} x="date" xLabel="日期" signed series={[{ key: 'net_pnl', label: '日 P&L' }]} />
        </Card>
      </div>

      <Derived title="P&L 分解">
        {(r) => <Decomposition s={s} r={r} />}
      </Derived>

      <div className="grid xl:grid-cols-5 gap-4">
        <Card className="xl:col-span-2" title="期权 MTM 顺序重估归因" hint={`残差占比 ${pct(a.residual_share)}；估算归因 ${a.estimated_leg_days ?? 0} 腿日`}>
          <Table data={comps} onRow={(r) => setAttr(r.name)} active={(r) => r.name === attr} cols={[
            { key: 'name', label: '分项', left: true, f: (v) => lab(ATTR_LABEL, v) },
            { key: 'pnl', label: '元', f: cny, sign: true },
            { key: 'share', label: '占期权 MTM', f: (_v, r) => (acc.option_mtm ? pct(r.pnl / acc.option_mtm, 1) : '—') },
            { key: 'status', label: '状态', f: (v) => <Tag strong={v !== 'ok'}>{lab(STATUS_LABEL, v)}</Tag> },
          ]} />
          {a.basis && <p className={`${UI.subtitle} mt-2`}>基差 <Tag>{lab(STATUS_LABEL, a.basis.status)}</Tag> {a.basis.note}</p>}
        </Card>
        <Card className="xl:col-span-3" title={`累计归因：${ATTR_LABEL[attr]}`}>
          <div className="flex gap-1 flex-wrap mb-2">
            {[...new Set([bucketKey, 'theta', 'gamma', 'vega', 'residual'])].map((k) => (
              <button key={k} onClick={() => setAttr(k)} className={`text-[11px] px-2 py-0.5 rounded ${k === attr ? UI.segmentOn : UI.segmentOff}`}>{ATTR_LABEL[k]}</button>
            ))}
          </div>
          <Lines data={attrCum} recalc="zero" series={[
            { key: `attr_${attr}`, label: ATTR_LABEL[attr] },
            { key: 'hedged_delta', label: '对冲后 Delta', color: BRAND.navy40, dash: true },
          ]} />
        </Card>
      </div>

      <div className="grid xl:grid-cols-5 gap-4">
        <Card className="xl:col-span-2" title="交易成本分项" right={<Tag strong={costModeOf(s.config) !== 'default'}>{costModeText(costModeOf(s.config))}</Tag>}>
          <Table data={Object.entries(a.costs || {}).map(([k, v]) => ({ k, v }))} cols={[
            { key: 'k', label: '项目', left: true, f: (v) => lab(COST_LABEL, v) },
            { key: 'v', label: '元', f: cny },
          ]} />
          <p className={`${UI.subtitle} mt-2`}>
            备忘：平仓交易合计 {cny(a.memo_costs?.exit_trades_total)} 元，换月交易合计 {cny(a.memo_costs?.roll_trades_total)} 元，已包含在上表分项中，不重复计入。
          </p>
        </Card>
        <Card className="xl:col-span-3" title="累计成本（元）">
          <Lines data={costCum} recalc="zero" series={Object.keys(COST_LABEL).filter((k) => (a.costs?.[k] || 0) !== 0).map((k) => ({ key: `cost_${k}`, label: COST_LABEL[k] }))} />
        </Card>
      </div>

      <div className="grid xl:grid-cols-2 gap-4">
        <Card title="按档位拆分">
          <Bars data={buckets.map((b: Row) => ({ ...b, name: lab(BUCKET_LABEL, b.bucket) }))} x="name" xLabel="档位" height={200} series={[
            { key: 'option_mtm', label: '期权 MTM' }, { key: 'total_cost', label: '成本', color: BRAND.citicRed }, { key: 'net_pnl', label: '净额' },
          ]} />
        </Card>
        <Card title="合约贡献（点击下钻）">
          <Table maxH={210} data={a.top_contracts || []} onRow={(r) => onDrill({ contract: r.contract })} cols={[
            { key: 'contract', label: '合约', left: true },
            { key: 'vintages', label: 'Vintage' },
            { key: 'option_mtm', label: 'MTM', f: cny, sign: true },
            { key: 'total_cost', label: '成本', f: cny },
            { key: 'net_pnl', label: '净额', f: cny, sign: true },
          ]} />
        </Card>
      </div>

      <Card title="逐日 P&L 明细" hint="点击某日查看当日存续 Vintage 与合约。期货 MTM 属于组合层。" right={<CsvButton name={`hom_daily_${s.id}.csv`} cols={Object.keys(s.daily)} data={allDaily} />}>
        <Table data={daily.slice().reverse()} onRow={(r) => onDrill({ date: r.date })} cols={[
          { key: 'date', label: '日期', left: true },
          { key: 'option_mtm', label: '期权 MTM', f: cny, sign: true },
          { key: 'futures_mtm', label: '期货 MTM', f: cny, sign: true },
          { key: 'fees', label: '手续费', f: cny },
          { key: 'spread_slippage', label: '价差和滑点', f: cny },
          { key: 'net_pnl', label: '净 P&L', f: (v) => <span className={signClass(v)}>{cny(v)}</span> },
        ]} />
      </Card>
    </div>
  );
};

function sum(b: Row[], tag: string) {
  return b.filter((r) => String(r.bucket).includes(tag)).reduce((acc, r) => acc + (r.option_mtm || 0), 0);
}
