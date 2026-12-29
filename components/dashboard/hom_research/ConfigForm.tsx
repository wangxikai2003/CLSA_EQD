import React, { useState } from 'react';
import type { HomConfig, HomOptions } from '../../../services/api_v1/homResearch';
import { UI } from '../../../utils/brand';
import { BUCKET_LABEL, BUCKET_ORDER, COST_MODE_HINT, costModeOf, LIMIT_LABEL, SIZING_LABEL, WEIGHT_LABEL } from './labels';
import { Card } from './ui';

type Opt = { v: string; l: string };
type Field = { k: string; l: string; opts?: Opt[]; hint?: string; nullable?: boolean };

const o = (vals: string[], m: Record<string, string> = {}): Opt[] => vals.map((v) => ({ v, l: m[v] || v }));
const EXEC = { mid: 'Mid（仅手续费）', bid_ask: 'Bid/Ask', conservative: 'Conservative（价差 + 滑点）' };
const MISS = { nearest: '容差内最近可交易合约', skip: '跳过该档' };

const FIELD_LABEL: Record<string, string> = {
  ...LIMIT_LABEL,
  enabled: '启用', min_dte: '最小 DTE', n_roll: '到期前 N 日退出（n_roll）', open_every_n_days: '每隔 N 日开仓',
  delta_tolerance: 'Delta 容差', moneyness_tolerance: 'Moneyness 容差', max_legs: '最大腿数', require_both_sides: '要求两侧都有',
  round_lots: '整手取整', min_lots: '最小手数', put_weight: 'Put 侧相对权重', call_weight: 'Call 侧相对权重', atm_weight: 'ATM 相对权重',
  liquidity_power: '流动性调整 λ', tail_power: '尾部幂次 γ', no_missing_reallocation: '缺档预算不再分配',
  vega_budget_frac: 'Gross Vega 预算（NAV 比例）', notional_budget_frac: '名义预算（NAV 比例）', moment_budget_frac: '矩暴露预算（NAV 比例）',
  bucket_risk_budget_frac: '分档风险预算（NAV 比例）', expected_vintages: '预期存续 Vintage 数', compound_with_nav: '按当前 NAV 复利',
  strip_min_delta: '理论条带最小 Delta', strip_min_price_ticks: '理论条带最小价格（tick）',
  liquidity_window: '流动性窗口（日）', min_volume: '当日最小成交量', min_avg_volume: '最小平均成交量', min_oi: '最小 OI',
  min_price_ticks: '最小价格（tick）', iv_min: 'IV 下限', iv_max: 'IV 上限', exclude_stale_iv: '剔除陈旧 IV',
  max_oi_participation: '最大 OI 参与率', max_volume_participation: '最大成交量参与率', lag_days: '执行滞后（交易日）',
  tick: '期权 tick', option_fee_per_lot: '期权手续费（元/手）', vol_bump_min: '最小 vol bump', vol_bump_frac: 'vol bump 占 IV 比例',
  tail_spread_mult: '尾部价差倍数', tail_delta_threshold: '尾部 Delta 阈值', min_half_spread_ticks: '最小半价差（tick）',
  spread_cap_frac: '价差上限（占价格）', option_slippage_ticks: '期权滑点（tick）', option_slippage_spread_frac: '滑点占价差比例',
  close_cost_per_lot: '平仓附加成本（元/手）', futures_fee_rate: '期货手续费率', futures_tick: '期货 tick',
  futures_slippage_ticks: '期货滑点（tick）', roll_cost_per_lot: '换月附加成本（元/手）', cost_multiplier: '成本总倍数',
  lot_unit: '期货手数单位', min_trade_unit: '期货最小交易单位', hedge_ratio: '对冲比例',
  daily_loss_limit: '日亏损限额', drawdown_limit: '回撤限额', pause_days: '暂停开仓天数', emergency_liquidation: '紧急清仓',
  emergency_daily_loss: '紧急清仓：日亏损', emergency_drawdown: '紧急清仓：回撤',
  iv_shift: 'IV 平移', skew_shift: 'Put Skew 冲击', call_wing_shift: 'Call 翼冲击', twist: '期限扭转', gap_spot: '跳空标的幅度', gap_iv: '跳空 IV 幅度',
  run_theoretical: '同时回测理论组合', theoretical_apply_risk: '理论组合施加限额', record_positions: '记录逐日持仓',
  stress_every_n_days: '每隔 N 日压力测试',
};

const FEE_FIELDS = ['option_fee_per_lot', 'close_cost_per_lot', 'futures_fee_rate', 'roll_cost_per_lot'];

export const CostModeSwitch: React.FC<{ options: HomOptions; value: HomConfig; onChange: (c: HomConfig) => void }> = ({ options, value, onChange }) => {
  const modes = options.cost_modes || [];
  if (!modes.length) {
    return <p className={`${UI.subtitle}`}>重启后端后可切换成本模式。</p>;
  }
  const cur = costModeOf(value);
  return (
    <div className="flex flex-wrap items-center gap-3" data-testid="hom-cost-mode">
      <span className={`${UI.title} text-sm`}>成本模式</span>
      <div className={UI.segmentWrap} role="radiogroup" aria-label="成本模式">
        {modes.map((m) => (
          <button key={m.key} type="button" role="radio" aria-checked={cur === m.key}
            onClick={() => onChange({ ...clone(value), costs: { ...value.costs, mode: m.key } })}
            className={`px-4 py-1.5 text-xs rounded ${cur === m.key ? 'bg-[#FFF100] text-[#000066] font-bold' : UI.segmentOff}`}>
            {m.label}
          </button>
        ))}
      </div>
      <span className={UI.subtitle}>{COST_MODE_HINT[cur]}</span>
    </div>
  );
};

const SECTIONS: [string, string, string][] = [
  ['lifecycle', '生命周期', '日历、退出日规则与 Call Skew 一致。'],
  ['budget', '预算', '按初始 NAV 的比例，平均分摊到预期存续的 Vintage。'],
  ['hedge', 'Delta 对冲', '每日收盘汇总组合 Dollar-Delta，使用 Call Skew 相同的期货选择。关闭整手取整并把最小交易单位设为 0，可按小数手完全对冲。'],
  ['filters', '筛选与流动性', '只使用当日及以前的数据。'],
  ['costs', '成交成本', '无 bid/ask 时价差由 vol bump 估算。'],
  ['risk', '风险限额', '各项为初始 NAV 的比例；空值表示不限制。'],
  ['stress', '压力情景参数', '小数表示，0.1 = 10 个 vol 点。'],
  ['moments', '理论条带', ''],
  ['output', '输出', ''],
];

const clone = (c: HomConfig) => JSON.parse(JSON.stringify(c));

export function flattenConfig(c: HomConfig): HomConfig {
  const out = clone(c);
  delete out.compat;
  out.start_date = out.start_date || null;
  out.end_date = out.end_date || null;
  return out;
}

const Num: React.FC<{ id: string; value: number | null; onChange: (v: number | null) => void; nullable?: boolean }> = ({ id, value, onChange, nullable }) => {
  const [text, setText] = useState<string | null>(null);
  return (
    <input id={id} type="number" step="any" className={`${UI.input} w-full px-2 py-1 text-xs`}
      value={text ?? (value ?? '')} placeholder={nullable ? '空' : undefined}
      onChange={(e) => {
        const t = e.target.value;
        setText(t);
        if (t === '') { if (nullable) onChange(null); return; }
        const n = Number(t);
        if (Number.isFinite(n)) onChange(n);
      }}
      onBlur={() => setText(null)} />
  );
};

export const Control: React.FC<{ f: Field; path: string; value: any; fallback: any; muted?: boolean; onChange: (v: any) => void }> = ({ f, path, value, fallback, muted, onChange }) => {
  const id = `hom-${path}`;
  const isBool = typeof fallback === 'boolean';
  return (
    <div className={`min-w-0 ${muted ? 'opacity-40 pointer-events-none' : ''}`} aria-disabled={muted || undefined}>
      <label htmlFor={id} className="block text-[10px] text-slate-500 mb-0.5 truncate" title={f.hint || path}>{f.l}</label>
      {f.opts ? (
        <select id={id} className={`${UI.input} w-full px-2 py-1 text-xs`} value={value} onChange={(e) => onChange(e.target.value)}>
          {f.opts.map((x) => <option key={x.v} value={x.v}>{x.l}</option>)}
        </select>
      ) : isBool ? (
        <input id={id} type="checkbox" className="accent-[#000066] w-4 h-4" checked={!!value} onChange={(e) => onChange(e.target.checked)} />
      ) : (
        <Num id={id} value={value} onChange={onChange} nullable={f.nullable} />
      )}
    </div>
  );
};

export const ConfigForm: React.FC<{
  options: HomOptions; strategy: string; value: HomConfig; onChange: (c: HomConfig) => void;
}> = ({ options, strategy, value, onChange }) => {
  const def = options.defaults[strategy];
  const weights = options.strategies.find((s) => s.id === strategy)?.weights || [];
  const set = (path: string, v: any) => {
    const c = clone(value);
    const ks = path.split('.');
    let cur: any = c;
    ks.slice(0, -1).forEach((k) => { cur = cur[k]; });
    cur[ks[ks.length - 1]] = v;
    onChange(c);
  };
  const get = (c: HomConfig, path: string) => path.split('.').reduce((a: any, k) => a?.[k], c);
  const ctl = (path: string, f?: Partial<Field>) => {
    const k = path.split('.').pop()!;
    const nullable = path.startsWith('risk.max_') || path === 'budget.expected_vintages';
    const cm = costModeOf(value);
    const muted = path.startsWith('costs.') && k !== 'tick' && (cm === 'zero' || (cm === 'no_fees' && FEE_FIELDS.includes(k)));
    return <Control key={path} path={path} f={{ k, l: FIELD_LABEL[k] || k, nullable, ...f }} value={get(value, path)} fallback={get(def, path)} muted={muted} onChange={(v) => set(path, v)} />;
  };
  const bands: any[] = value.lifecycle.dte_bands || [];
  const grid = 'grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-3';
  const c = value.construction;

  return (
    <div className="space-y-4">
      <Card title="基本设置">
        <div className="mb-4 rounded-lg border border-[#000066] px-3 py-2">
          <CostModeSwitch options={options} value={value} onChange={onChange} />
        </div>
        <div className={grid}>
          {ctl('universe', { l: '标的', opts: options.universes.map((u) => ({ v: u.key, l: `${u.label}` })) })}
          {ctl('direction', { l: '方向', opts: o(options.directions, { long: 'Long', short: 'Short' }) })}
          {(['start_date', 'end_date'] as const).map((k) => (
            <div key={k}>
              <label htmlFor={`hom-${k}`} className="block text-[10px] text-slate-500 mb-0.5">{k === 'start_date' ? '开始日期（空=最早）' : '结束日期（空=最新）'}</label>
              <input id={`hom-${k}`} type="date" className={`${UI.input} w-full px-2 py-1 text-xs`} value={value[k] || ''} onChange={(e) => set(k, e.target.value || null)} />
            </div>
          ))}
          {ctl('initial_nav', { l: '初始 NAV（元）' })}
          {ctl('execution.mode', { l: '执行模式', opts: o(options.execution_modes, EXEC) })}
          {ctl('execution.lag_days')}
          {ctl('hedge.enabled', { l: 'Delta 对冲' })}
        </div>
      </Card>

      <Card title="组合构建">
        <div className={grid}>
          {ctl('construction.weight_method', { l: '权重方法', opts: o(weights, WEIGHT_LABEL) })}
          {ctl('construction.sizing_mode', { l: '定仓方式', opts: o(options.sizing_modes, SIZING_LABEL) })}
          {ctl('construction.selection_mode', { l: '选券方式', opts: o(options.selection_modes, { delta: '目标 Delta', moneyness: 'Moneyness（K/F）' }) })}
          {ctl('construction.missing_strike_mode', { l: '缺档处理', opts: o(options.missing_strike_modes, MISS) })}
          {ctl('construction.atm_direction', { l: 'ATM 方向', opts: o(['strategy', 'long', 'short'], { strategy: '随策略', long: 'Long', short: 'Short' }) })}
          {ctl('construction.atm_cp', { l: 'ATM 合约类型', opts: o(['both', 'otm', 'C', 'P'], { both: 'Call + Put', otm: 'OTM 一侧', C: 'Call', P: 'Put' }) })}
          {['put_weight', 'call_weight', 'atm_weight', 'delta_tolerance', 'moneyness_tolerance', 'max_legs', 'min_lots', 'liquidity_power',
            ...(weights.includes('tail_delta') ? ['tail_power'] : []), 'require_both_sides', 'round_lots', 'no_missing_reallocation'].map((k) => ctl(`construction.${k}`))}
        </div>
        <p className={`${UI.subtitle} mt-2`}>{options.weight_definitions[c.weight_method]}</p>
        <div className="overflow-auto mt-3">
          <table className="w-full text-xs">
            <thead className="text-[10px] text-slate-500">
              <tr>{['档位', '启用', '目标 |Delta|', 'K/F', '合约数', '份额'].map((h) => <th key={h} className="text-left px-1 py-1">{h}</th>)}</tr>
            </thead>
            <tbody>
              {BUCKET_ORDER.map((b) => {
                const bk = c.buckets[b];
                return (
                  <tr key={b} className="border-t border-slate-100">
                    <td className="px-1 py-1 font-bold text-[#000066]">{BUCKET_LABEL[b]}</td>
                    <td className="px-1"><input aria-label={`${BUCKET_LABEL[b]} 启用`} type="checkbox" className="accent-[#000066]" checked={bk.enabled} onChange={(e) => set(`construction.buckets.${b}.enabled`, e.target.checked)} /></td>
                    {['delta', 'moneyness', 'n_contracts', 'share'].map((k) => (
                      <td key={k} className="px-1 py-1 w-32">
                        <label className="sr-only" htmlFor={`hom-b-${b}-${k}`}>{`${BUCKET_LABEL[b]} ${k}`}</label>
                        <Num id={`hom-b-${b}-${k}`} value={bk[k]} onChange={(v) => set(`construction.buckets.${b}.${k}`, v)} />
                      </td>
                    ))}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Card>

      {SECTIONS.map(([sec, title, hint], i) => {
        const keys = Object.keys(def[sec]).filter((k) => k !== 'dte_bands' && !(sec === 'costs' && k === 'mode') && !(sec === 'hedge' && k === 'enabled') && typeof def[sec][k] !== 'object' || (sec === 'budget' && k === 'expected_vintages'));
        return (
          <details key={sec} open={i < 3} className={`${UI.card} p-4`}>
            <summary className={`${UI.title} text-sm cursor-pointer`}>{title} <span className={`${UI.subtitle} font-normal ml-2`}>{hint}</span></summary>
            <div className={`${grid} mt-3`}>
              {sec === 'hedge' && <Control path="hedge.toggle" f={{ k: 'enabled', l: '启用 Delta 对冲' }} value={value.hedge.enabled} fallback={def.hedge.enabled} onChange={(v) => set('hedge.enabled', v)} />}
              {keys.map((k) => ctl(`${sec}.${k}`))}
            </div>
            {sec === 'lifecycle' && (
              <div className="mt-3 text-xs">
                <div className="flex items-center gap-2 mb-1">
                  <span className="text-[11px] text-slate-500">DTE 区间（留空则按 select_short_expiry(min_dte) 选择最近月份）</span>
                  <button type="button" className="text-[#000066] underline text-[11px]" onClick={() => set('lifecycle.dte_bands', [...bands, { min_dte: 20, max_dte: 45, share: 1 }])}>添加区间</button>
                </div>
                {bands.map((b, j) => (
                  <div key={j} className="flex items-center gap-2 mb-1">
                    {(['min_dte', 'max_dte', 'share'] as const).map((k) => (
                      <div key={k} className="w-28">
                        <label htmlFor={`hom-band-${j}-${k}`} className="text-[10px] text-slate-500">{{ min_dte: '下限', max_dte: '上限', share: '份额' }[k]}</label>
                        <Num id={`hom-band-${j}-${k}`} value={b[k]} onChange={(v) => set('lifecycle.dte_bands', bands.map((x, n) => (n === j ? { ...x, [k]: v } : x)))} />
                      </div>
                    ))}
                    <button type="button" className="text-[#D20A10] text-[11px] mt-3" onClick={() => set('lifecycle.dte_bands', bands.filter((_, n) => n !== j))}>删除</button>
                  </div>
                ))}
              </div>
            )}
          </details>
        );
      })}
    </div>
  );
};
