export const BUCKET_LABEL: Record<string, string> = {
  deep_otm_put: '深 OTM Put',
  otm_put: 'OTM Put',
  atm: 'ATM',
  otm_call: 'OTM Call',
  deep_otm_call: '深 OTM Call',
};
export const BUCKET_ORDER = Object.keys(BUCKET_LABEL);

export const WEIGHT_LABEL: Record<string, string> = {
  theoretical_moment: '理论矩权重',
  delta_moneyness: 'Delta/Moneyness',
  vega_normalized: 'Vega 归一化',
  dollar_notional: '名义本金',
  liquidity_adjusted: '流动性调整',
  tail_delta: '尾部 Delta',
  tail_risk_budget: '尾部风险预算',
};

export const SIZING_LABEL: Record<string, string> = {
  gross_vega: 'Gross Vega 预算',
  bucket_risk: '分档风险预算',
  dollar_notional: '名义本金预算',
  moment: '矩暴露预算',
};

export const EXPOSURE_LABELS: [string, string, string][] = [
  ['delta', '期权 Delta', '元，n·δ·m·F'],
  ['futures_dollar_delta', '期货 Dollar-Delta', '元'],
  ['net_dollar_delta', '净 Dollar-Delta', '元，对冲后'],
  ['gamma', 'Gamma', '元，标的每变动 1% 的 Delta 变化'],
  ['vega', '净 Vega', '元 / vol pt'],
  ['gross_vega', 'Gross Vega', '元 / vol pt'],
  ['theta', 'Theta', '元 / 日'],
  ['put_wing_vega', 'Put 翼 Vega', '元 / vol pt'],
  ['call_wing_vega', 'Call 翼 Vega', '元 / vol pt'],
  ['atm_vega', 'ATM Vega', '元 / vol pt'],
  ['put_tail_notional', 'Put 尾部名义', '元，n·m·F'],
  ['call_tail_notional', 'Call 尾部名义', '元，n·m·F'],
  ['gross_notional', 'Gross 名义', '元'],
  ['net_notional', 'Net 名义', '元'],
  ['short_put_notional', 'Short Put 名义', '元'],
  ['premium_value', '权利金市值', '元'],
];

export const ATTR_LABEL: Record<string, string> = {
  theta: 'Theta', delta: 'Delta（期权，对冲前）', gamma: 'Gamma', vega: 'Vega（ATM 水平）', skew: 'Skew', surface: '其余曲面',
  expiry: '到期结算', residual: '残差',
};

export const COST_LABEL: Record<string, string> = {
  option_fee: '期权手续费', option_spread: '期权价差（估算）', option_slippage: '期权滑点', close: '平仓附加成本',
  futures_fee: '期货手续费', futures_slippage: '期货滑点', roll: '换月成本',
};

export const REGIME_LABEL: Record<string, string> = {
  bull: '牛市', bear: '熊市', high_vol: '高波动', low_vol: '低波动', high_skew: '高 Skew', low_skew: '低 Skew',
  large_down_move: '大幅下跌', large_up_move: '大幅上涨', vol_expansion: '波动扩张', vol_contraction: '波动收缩',
};

export const LIMIT_LABEL: Record<string, string> = {
  max_single_position: '单合约名义', max_gross_notional: 'Gross 名义', max_net_notional: 'Net 名义',
  max_put_wing: 'Put 翼 Vega', max_call_wing: 'Call 翼 Vega', max_vega: '净 Vega', max_gamma: 'Gamma',
  max_dollar_delta: '期权 Dollar-Delta', max_short_put_leverage: 'Short Put 杠杆', max_stress_loss: '压力损失',
  liquidity_participation: '流动性参与率', loss_guard: '亏损暂停',
};

export const STRESS_LABEL: Record<string, string> = {
  'spot_-20%': '标的 -20%', 'spot_-10%': '标的 -10%', 'spot_-5%': '标的 -5%', 'spot_+5%': '标的 +5%',
  'spot_+10%': '标的 +10%', 'spot_+20%': '标的 +20%', iv_up: 'IV 上移', iv_down: 'IV 下移',
  put_skew_steepener: 'Put Skew 变陡', put_skew_flattener: 'Put Skew 变平', call_wing_up: 'Call 翼上移',
  call_wing_down: 'Call 翼下移', term_twist_up_front: '期限扭转（近端上）', term_twist_down_front: '期限扭转（近端下）',
  gap_down: '向下跳空', gap_up: '向上跳空', crash_with_iv: '暴跌 + IV 跳升',
};

export const STATUS_LABEL: Record<string, string> = {
  matched: '命中', substituted: '容差内替代', skipped: '跳过', vintage_skipped: '整笔未开',
  ok: '正常', estimated: '估算', unavailable: '不可用',
  scheduled_exit: '到期前退出', expiry_settlement: '到期结算', emergency_liquidation: '紧急清仓',
};

export const lab = (m: Record<string, string>, k: any) => m[k] ?? (k ?? '—');

export const COST_MODE_LABEL: Record<string, string> = { default: '默认成本', no_fees: '无手续费', zero: '零交易成本' };

export const COST_MODE_HINT: Record<string, string> = {
  default: '按成本参数计收手续费、价差和滑点。',
  no_fees: '期权手续费、期货手续费、换月附加费和平仓附加费为 0；价差和滑点照常。',
  zero: '手续费、价差和滑点全部为 0，按收盘价成交。',
};

export const costModeOf = (cfg?: Record<string, any> | null): string => cfg?.costs?.mode || 'default';
export const costModeText = (mode?: string | null) => COST_MODE_LABEL[mode || 'default'] || mode || '默认成本';

export const ROLE_LABEL: Record<string, string> = { SHORT_LEG: 'Short Leg', LONG_LEG: 'Long Leg', HEDGE_FUT: 'Hedge Fut' };

export const ACTION_LABEL: Record<string, string> = {
  OPEN_NEW_VINTAGE: '开仓', CLOSE_ROLL: '到期前退出', EXPIRY_SETTLE: '到期结算', LIQUIDATION: '紧急清仓',
  EOD_DELTA_HEDGE: '期货对冲', FUTURES_ROLL: '期货换月',
};

export const DECOMP_LABEL: Record<string, string> = {
  vega: 'Vega', skew: 'Skew', surface: '其余曲面', theta: 'Theta', gamma: 'Gamma', net_delta: 'Net Delta（对冲后）',
  expiry: '到期结算', residual: '残差', cost: '交易成本',
};

export function hedgeText(c: Record<string, any>): string {
  const h = c?.hedge || {};
  if (h.enabled === false) return 'Delta 对冲关闭';
  const unit = h.round_lots === false ? '期货按小数手数' : `期货按 ${h.lot_unit ?? 1} 手取整`;
  const min = h.min_trade_unit ? `，最小调仓 ${h.min_trade_unit} 手` : '';
  return `日终期货 Delta 对冲开启（比例 ${h.hedge_ratio ?? 1}，${unit}${min}）`;
}
