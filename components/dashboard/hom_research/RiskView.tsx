import React, { useMemo, useState } from 'react';
import type { HomResearch, HomSummary, Row } from '../../../services/api_v1/homResearch';
import { BRAND, UI } from '../../../utils/brand';
import { lab, LIMIT_LABEL, STRESS_LABEL } from './labels';
import { ExposureTable } from './Overview';
import { Derived, GreeksSeries } from './Research';
import { Bars, Card, cny, fmt, Kpis, Lines, pct, rows, seriesRows, Table, Toggles } from './ui';

const Utilization: React.FC<{ r: HomResearch; n: number }> = ({ r, n }) => {
  const ru = r.hom.risk_utilization;
  const lu = r.hom.limit_utilization;
  const keys = Object.keys(lu).filter((k) => k !== 'dates');
  const [on, setOn] = useState(() => ['max_vega', 'max_gross_notional', 'max_short_put_leverage', 'max_stress_loss'].filter((k) => keys.includes(k)));
  const [which, setWhich] = useState(ru.put_cap && (ru.put_leverage as number[]).some((v) => v > 0) ? 'put' : 'stress');
  const put = which === 'put';
  const cap = put ? ru.put_cap : ru.stress_cap;
  const a = useMemo(() => seriesRows(ru).map((x) => ({ ...x, cap })), [ru, cap]);
  const b = useMemo(() => seriesRows(lu).map((x) => ({ ...x, cap: 1 })), [lu]);
  return (
    <div className="grid xl:grid-cols-2 gap-4">
      <Card title="Risk Control Utilization" hint={`Short Put 杠杆或压力损失（占初始 NAV）对比上限；右轴为新开 Vintage 的风控缩放。${n ? `共 ${n} 次风控事件。` : ''}`}
        right={<Toggles items={[{ key: 'put', label: 'Put Lev' }, { key: 'stress', label: 'Stress Loss' }]} value={which} onChange={setWhich} />}>
        <Lines data={a} height={280} yFmt={(v) => (put ? `${fmt(v, 2)}×` : pct(v, 1))} rFmt={(v) => fmt(v, 2)} testId="hom-utilization" rDomain={[0, 1.1]}
          series={[
            put ? { key: 'put_leverage', label: 'Put Lev', color: BRAND.citicRed } : { key: 'stress_loss', label: 'Stress Loss', color: BRAND.navy60 },
            ...(cap ? [{ key: 'cap', label: put ? 'Put Cap' : 'Stress Cap', color: BRAND.ink, dash: true }] : []),
            { key: 'scale', label: 'Scale（右轴）', color: BRAND.navy40, right: true, dash: true },
          ]} />
      </Card>
      <Card title="各限额使用率时间序列" hint="100% 为限额上限。">
        <div className="mb-2"><Toggles items={keys.map((k) => ({ key: k, label: lab(LIMIT_LABEL, k) }))} value={on}
          onChange={(k) => setOn((p) => (p.includes(k) ? p.filter((x) => x !== k) : [...p, k]))} /></div>
        <Lines data={b} height={250} yFmt={(v) => pct(v, 0)} series={[...on.map((k) => ({ key: k, label: lab(LIMIT_LABEL, k) })), { key: 'cap', label: '限额 100%', color: BRAND.muted, dash: true }]} />
      </Card>
    </div>
  );
};

function describe(sc: Row | undefined) {
  if (!sc) return '—';
  const parts: string[] = [];
  if (sc.spot) parts.push(`标的 ${(sc.spot * 100).toFixed(0)}%`);
  if (sc.iv) parts.push(`IV ${sc.iv > 0 ? '+' : ''}${(sc.iv * 100).toFixed(1)}pt`);
  if (sc.put_skew) parts.push(`Put Skew ${(sc.put_skew * 100).toFixed(1)}pt`);
  if (sc.call_wing) parts.push(`Call 翼 ${(sc.call_wing * 100).toFixed(1)}pt`);
  if (sc.twist) parts.push(`扭转 ${(sc.twist * 100).toFixed(1)}pt`);
  return parts.join('，');
}

export const RiskView: React.FC<{ s: HomSummary }> = ({ s }) => {
  const r = s.risk;
  const nav0 = s.config.initial_nav;
  const [scen, setScen] = useState<string>(() => (r.stress || []).slice().sort((a, b) => a.worst - b.worst)[0]?.scenario || 'spot_-10%');
  const scenBy = Object.fromEntries((s.stress_scenarios || []).map((x) => [x.name, x]));
  const d = useMemo(() => rows(s.daily, ['put_wing_vega', 'call_wing_vega', 'atm_vega', 'vega', 'gamma', 'theta', 'option_dollar_delta', 'net_dollar_delta', 'gross_exposure', 'net_exposure', 'max_utilisation', 'stress_loss', 'short_put_notional', 'futures_dollar_delta']), [s]);
  const st = useMemo(() => rows(s.stress_series, [scen]), [s, scen]);
  const lim = s.risk_limits_cny || {};
  const rc = s.config.risk;

  return (
    <div className="space-y-4">
      <Card title="风险指标" hint={rc.enabled ? `风险限额已启用 · 日亏损限额 ${pct(rc.daily_loss_limit, 1)} · 回撤限额 ${pct(rc.drawdown_limit, 1)} · 紧急清仓${rc.emergency_liquidation ? '开启' : '关闭'}` : '风险限额已关闭'}>
        <Kpis items={[
          { label: '最大 Gross 暴露', value: cny(r.max_gross_exposure) },
          { label: '最大 Net 暴露', value: cny(r.max_net_exposure) },
          { label: '最大净 Dollar-Δ', value: cny(r.max_dollar_delta) },
          { label: '最大期权 Dollar-Δ', value: cny(r.max_option_dollar_delta) },
          { label: '最大 Gamma', value: cny(r.max_gamma) },
          { label: '最大 Vega', value: cny(r.max_vega) },
          { label: '最大 Theta', value: cny(r.max_theta) },
          { label: '最大 Short Put 杠杆', value: `${fmt(r.max_short_put_leverage)}×` },
          { label: '最差日 P&L', value: cny(r.worst_day_pnl), raw: r.worst_day_pnl, note: r.worst_day },
          { label: '最差月 P&L', value: cny(r.worst_month_pnl), raw: r.worst_month_pnl, note: r.worst_month },
          { label: 'CVaR 95%（日）', value: cny(r.cvar_95), raw: r.cvar_95, note: `VaR ${cny(r.var_95)}` },
          { label: 'CVaR 99%（日）', value: cny(r.cvar_99), raw: r.cvar_99, note: `VaR ${cny(r.var_99)}` },
          { label: '尾部压力损失', value: cny(r.tail_loss), raw: r.tail_loss, note: `${pct(-r.tail_loss / nav0, 1)} NAV` },
        ]} />
      </Card>

      <div className="grid xl:grid-cols-2 gap-4">
        <Card title="全部组合暴露"><ExposureTable s={s} /></Card>
        <Card title="风险限额使用率" hint="限额按初始 NAV 的比例折算为元。使用率超过 100% 时只暂停扩大敞口，旧 Vintage 继续持有。">
          <Table maxH={560} data={(r.utilisation || []).map((u) => ({ ...u, cap: lim[u.limit], bar: u.max }))} cols={[
            { key: 'limit', label: '限额', left: true, f: (v) => lab(LIMIT_LABEL, v) },
            { key: 'cap', label: '限额（元）', f: cny },
            { key: 'latest', label: '期末', f: (v) => pct(v, 1) },
            { key: 'max', label: '最高', f: (v) => pct(v, 1) },
            { key: 'avg', label: '平均', f: (v) => pct(v, 1) },
            { key: 'bar', label: '', left: true, f: (v) => (
              <div className="w-28 h-2 bg-slate-100 rounded"><div className="h-2 rounded" style={{ width: `${Math.min(100, (v || 0) * 100)}%`, background: v >= 1 ? BRAND.citicRed : BRAND.blue }} /></div>
            ) },
          ]} />
          <div className="mt-3"><Lines data={d} height={170} zoom={false} yFmt={(v) => pct(v, 0)} series={[{ key: 'max_utilisation', label: '最高限额使用率' }]} /></div>
        </Card>
      </div>

      <Derived title="风控使用率">{(x) => <Utilization r={x} n={Object.values(s.risk_events?.counts || {}).reduce((a, b) => a + b, 0)} />}</Derived>
      <GreeksSeries />

      <div className="grid xl:grid-cols-2 gap-4">
        <Card title="压力测试（实际持仓全量重估，含期货对冲）" hint={`每 ${s.config.output.stress_every_n_days} 个交易日计算一次。点击情景查看时间序列。`}>
          <Table maxH={480} data={(r.stress || []).map((x) => ({ ...x, shock: describe(scenBy[x.scenario]) }))} onRow={(x) => setScen(x.scenario)} active={(x) => x.scenario === scen} cols={[
            { key: 'scenario', label: '情景', left: true, f: (v) => lab(STRESS_LABEL, v) },
            { key: 'shock', label: '冲击', left: true },
            { key: 'latest', label: '期末', f: cny, sign: true },
            { key: 'average', label: '平均', f: cny, sign: true },
            { key: 'worst', label: '最差', f: cny, sign: true },
            { key: 'worst_date', label: '最差日期', left: true },
          ]} />
        </Card>
        <div className="space-y-4">
          <Card title="期末压力 P&L（元）">
            <Bars data={(r.stress || []).map((x) => ({ ...x, n: lab(STRESS_LABEL, x.scenario) }))} x="n" xLabel="情景" signed height={230} series={[{ key: 'latest', label: '压力 P&L' }]} />
          </Card>
          <Card title={`${lab(STRESS_LABEL, scen)}：历史压力 P&L`}>
            <Lines data={st} height={190} series={[{ key: scen, label: lab(STRESS_LABEL, scen), color: BRAND.citicRed }]} />
          </Card>
        </div>
      </div>

      <div className="grid xl:grid-cols-2 gap-4">
        <Card title="分翼 Vega（元 / vol pt）">
          <Lines data={d} series={[
            { key: 'call_wing_vega', label: 'Call 翼', color: BRAND.blue },
            { key: 'put_wing_vega', label: 'Put 翼', color: BRAND.citicRed },
            { key: 'atm_vega', label: 'ATM', color: BRAND.navy40 },
            { key: 'vega', label: '净 Vega', color: BRAND.ink, dash: true },
          ]} />
        </Card>
        <Card title="Dollar-Delta（元）">
          <Lines data={d} series={[
            { key: 'option_dollar_delta', label: '期权' },
            { key: 'futures_dollar_delta', label: '期货', color: BRAND.navy40 },
            { key: 'net_dollar_delta', label: '净额', color: BRAND.citicRed },
          ]} />
        </Card>
        <Card title="Gamma 与 Theta（元）">
          <Lines data={d} series={[{ key: 'gamma', label: 'Gamma' }, { key: 'theta', label: 'Theta', color: BRAND.navy40 }]} />
        </Card>
        <Card title="Gross 暴露与 Short Put 名义（元）">
          <Lines data={d} series={[
            { key: 'gross_exposure', label: 'Gross 暴露' }, { key: 'short_put_notional', label: 'Short Put 名义', color: BRAND.citicRed },
            { key: 'net_exposure', label: 'Net 暴露' },
          ]} />
        </Card>
      </div>

      <div className="grid xl:grid-cols-2 gap-4">
        <Card title="风控事件">
          <Table maxH={200} empty="本次回测未触发风控事件" data={Object.entries(s.risk_events?.counts || {}).map(([k, v]) => {
            const [e, l] = k.split(':');
            return { e, l: l ? lab(LIMIT_LABEL, l) : '—', v };
          })} cols={[{ key: 'e', label: '事件', left: true }, { key: 'l', label: '约束', left: true }, { key: 'v', label: '次数' }]} />
          {(s.risk_events?.events || []).length > 0 && (
            <div className="mt-3"><Table maxH={240} data={s.risk_events.events.slice().reverse()} cols={[
              { key: 'date', label: '日期', left: true }, { key: 'event', label: '事件', left: true },
              { key: 'limit', label: '约束', left: true, f: (v) => lab(LIMIT_LABEL, v) },
              { key: 'scale', label: '缩放', f: (v) => fmt(v) }, { key: 'value', label: '触发值', f: (v) => pct(v) },
            ]} /></div>
          )}
        </Card>
        <Card title="数据质量" hint="数据标记与过滤前的记录数。">
          <Table maxH={440} data={Object.entries(s.data_quality || {}).filter(([k, v]) => typeof v === 'number').map(([k, v]) => ({ k, v }))}
            cols={[{ key: 'k', label: '项目', left: true }, { key: 'v', label: '数量', f: (v) => fmt(v, 0) }]} />
          <p className={`${UI.subtitle} mt-2`}>流动性数据{s.data_quality?.liquidity_available ? '可用' : '不可用'}；bid/ask {s.data_quality?.bid_ask_available ? '可用' : '不可用，成交价为估算'}。</p>
        </Card>
      </div>
    </div>
  );
};
