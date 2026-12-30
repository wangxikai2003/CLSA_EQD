import React, { useEffect, useMemo, useState } from 'react';
import { ChevronDown, ChevronUp, Plus, Trash2 } from 'lucide-react';
import {
  QisBasketMethod,
  QisBasketSignal,
  QisSideMode,
  QisSpreadMode,
  QisTenorPair,
  QisVolRvBookMode,
  QisVolRvShortStructure,
  QisVolRvTilt,
  QisVolRvUniverse,
  VOL_RV_OTM4_BALANCED_LEVERAGE,
  VOL_RV_STYLE_PRESETS,
} from '../../services/api_v1';

export type BasketMemberKind = 'vrv' | 'vrv4' | 'cal' | 'carry';

export type BasketMemberParams = {
  tilt?: QisVolRvTilt;
  universe?: string;
  signal?: QisBasketSignal;
  lambda_tilt?: number;
  l_min?: number;
  l_max?: number;
  book_mode?: QisVolRvBookMode;
  short_structure?: QisVolRvShortStructure;
  target_otm_delta?: number;
  long_delta_threshold?: number;
  option_fee_pct?: number;
  option_slippage_pct?: number;
  futures_fee_pct?: number;
  futures_slippage_pct?: number;
  tenor_pair?: QisTenorPair;
  side_mode?: QisSideMode;
  spread_mode?: QisSpreadMode;
  z_window?: number;
  open_every_n?: number;
  n_roll?: number;
  daily_budget_frac?: number;
  short_min_dte?: number;
};

export type BasketMemberCard = {
  uid: string;
  kind: BasketMemberKind | '';
  confirmed: boolean;
  expanded: boolean;
  params: BasketMemberParams;
};

export type BasketBuildState = {
  ready: boolean;
  methodConfirmed: boolean;
  method: QisBasketMethod;
  targetVol: number;
  cvarAlpha: number;
  lookback: number;
  rebalance: number;
  specsJson: string;
  confirmedCount: number;
};

const METHODS: { key: QisBasketMethod; label: string }[] = [
  { key: 'vol_rp', label: 'Risk Parity' },
  { key: 'cvar_rp', label: 'CVaR Risk Parity' },
];
const TARGET_VOLS = [0.05, 0.08, 0.1, 0.12, 0.15];
const VRV_ASSETS: { key: QisVolRvUniverse; label: string }[] = [
  { key: '300', label: 'CSI 300' },
  { key: '50', label: 'SSE 50' },
  { key: '1000', label: 'CSI 1000' },
  { key: 'AU', label: 'Gold' },
  { key: 'SC', label: 'Crude' },
  { key: 'GC', label: 'COMEX Gold' },
  { key: 'CL', label: 'NYMEX WTI' },
  { key: 'ES', label: 'E-mini S&P' },
  { key: 'NQ', label: 'E-mini Nasdaq' },
  { key: 'CU', label: 'Copper' },
  { key: 'M', label: 'Soybean Meal' },
  { key: 'I', label: 'Iron Ore' },
  { key: 'RB', label: 'Rebar' },
  { key: 'HC', label: 'Hot Coil' },
  { key: 'J', label: 'Coke' },
  { key: 'JM', label: 'Coking Coal' },
  { key: 'LCO', label: 'ICE Brent' },
  { key: 'TU', label: 'US 2y' },
  { key: 'FV', label: 'US 5y' },
  { key: 'TY', label: 'US 10y' },
];
const CAL_UNIS = [
  { key: '50', label: '50' },
  { key: '300', label: '300' },
  { key: '1000', label: '1000' },
] as const;
const CAL_SIGNALS: { key: QisBasketSignal; label: string }[] = [
  { key: 'quantile', label: 'Quantile' },
  { key: 'garch_z', label: 'GARCH-z' },
  { key: 'regime2', label: 'Regime' },
];
const TILTS: { key: QisVolRvTilt; label: string }[] = [
  { key: 'balanced', label: 'Balanced' },
  { key: 'carry', label: 'Carry' },
  { key: 'defensive', label: 'Defensive' },
];
const KINDS: { key: BasketMemberKind; label: string }[] = [
  { key: 'vrv4', label: 'Vol RV OTM4' },
  { key: 'vrv', label: 'Vol RV ATM' },
  { key: 'cal', label: 'Calendar Vol' },
  { key: 'carry', label: 'Cross Carry' },
];

function uid() {
  return `m${Math.random().toString(36).slice(2, 9)}`;
}

function vrvDefaults(kind: 'vrv' | 'vrv4', tilt: QisVolRvTilt = 'balanced'): BasketMemberParams {
  const otm4 = kind === 'vrv4' && tilt === 'balanced';
  const lev = otm4 ? VOL_RV_OTM4_BALANCED_LEVERAGE : VOL_RV_STYLE_PRESETS[tilt];
  return {
    universe: '300',
    tilt,
    lambda_tilt: lev.lambda_tilt,
    l_min: lev.l_min,
    l_max: lev.l_max,
    book_mode: VOL_RV_STYLE_PRESETS[tilt].book_mode,
    short_structure: 'strangle',
    target_otm_delta: 0.15,
    long_delta_threshold: 0,
    option_fee_pct: 0,
    option_slippage_pct: 0,
    futures_fee_pct: 0,
    futures_slippage_pct: 0,
  };
}

function defaultParams(kind: BasketMemberKind): BasketMemberParams {
  if (kind === 'vrv' || kind === 'vrv4') return vrvDefaults(kind);
  if (kind === 'cal') {
    return {
      universe: '300',
      signal: 'quantile',
      tenor_pair: '3M-6M',
      side_mode: 'both',
      spread_mode: 'iv',
      z_window: 252,
    };
  }
  return { open_every_n: 1, n_roll: 2, daily_budget_frac: 1 / 21, short_min_dte: 5 };
}

function memberId(card: BasketMemberCard): string | null {
  if (card.kind === 'carry') return 'carry:cross:na';
  if (card.kind === 'cal') {
    if (!card.params.universe || !card.params.signal) return null;
    return `cal:${card.params.universe}:${card.params.signal}`;
  }
  if (card.kind === 'vrv' || card.kind === 'vrv4') {
    if (!card.params.universe || !card.params.tilt) return null;
    return `${card.kind}:${card.params.universe}:${card.params.tilt}`;
  }
  return null;
}

function memberOverrides(card: BasketMemberCard): Record<string, string | number | boolean> {
  const p = card.params;
  if (card.kind === 'vrv' || card.kind === 'vrv4') {
    const tilt = p.tilt || 'balanced';
    const d = vrvDefaults(card.kind, tilt);
    const out: Record<string, string | number | boolean> = {};
    (['lambda_tilt', 'l_min', 'l_max', 'book_mode', 'short_structure', 'target_otm_delta', 'long_delta_threshold', 'option_fee_pct', 'option_slippage_pct', 'futures_fee_pct', 'futures_slippage_pct'] as const).forEach((k) => {
      if (p[k] != null && p[k] !== d[k]) out[k] = p[k] as string | number;
    });
    return out;
  }
  if (card.kind === 'cal') {
    const d = defaultParams('cal');
    const out: Record<string, string | number | boolean> = {};
    (['tenor_pair', 'side_mode', 'spread_mode', 'z_window'] as const).forEach((k) => {
      if (p[k] != null && p[k] !== d[k]) out[k] = p[k] as string | number;
    });
    return out;
  }
  if (card.kind === 'carry') {
    const d = defaultParams('carry');
    const out: Record<string, string | number | boolean> = {};
    (['open_every_n', 'n_roll', 'daily_budget_frac', 'short_min_dte'] as const).forEach((k) => {
      if (p[k] != null && Number(p[k]) !== Number(d[k])) out[k] = p[k] as number;
    });
    return out;
  }
  return {};
}

export function basketSpecsJson(cards: BasketMemberCard[]): string {
  const specs = cards
    .filter((c) => c.confirmed)
    .map((c) => {
      const id = memberId(c);
      if (!id) return null;
      return { id, params: memberOverrides(c) };
    })
    .filter((x): x is { id: string; params: Record<string, string | number | boolean> } => !!x);
  return JSON.stringify(specs);
}

function summaryOf(card: BasketMemberCard): string {
  if (!card.kind) return '未选择子策略';
  if (card.kind === 'carry') {
    const p = card.params;
    return `Cross Carry · 开仓 ${p.open_every_n ?? 1}d · n_roll ${p.n_roll ?? 2} · min DTE ${p.short_min_dte ?? 5}`;
  }
  if (card.kind === 'cal') {
    const p = card.params;
    return `Cal Vol ${p.universe} · ${p.signal} · ${p.tenor_pair} · ${p.side_mode} · z ${p.z_window}`;
  }
  const p = card.params;
  const name = card.kind === 'vrv4' ? 'Vol RV OTM4' : 'Vol RV ATM';
  return `${name} ${p.universe} · ${p.tilt} · λ ${p.lambda_tilt} · L ${p.l_min}–${p.l_max}`;
}

function defaultCards(): BasketMemberCard[] {
  const mk = (kind: BasketMemberKind, params: BasketMemberParams): BasketMemberCard => ({
    uid: uid(),
    kind,
    confirmed: true,
    expanded: false,
    params: { ...defaultParams(kind), ...params },
  });
  return [
    mk('vrv4', { universe: '300', tilt: 'balanced' }),
    mk('vrv4', { universe: '1000', tilt: 'balanced' }),
    mk('vrv', { universe: 'AU', tilt: 'balanced' }),
    mk('vrv', { universe: 'SC', tilt: 'balanced' }),
  ];
}

const btn = (on: boolean, disabled?: boolean) =>
  `px-2 py-1 text-[10px] font-bold ${on ? 'bg-[#000066] text-white' : 'bg-white text-slate-600'} ${disabled ? 'opacity-50' : ''}`;

const QisBasketBuilder: React.FC<{
  disabled?: boolean;
  onChange: (state: BasketBuildState) => void;
}> = ({ disabled, onChange }) => {
  const [method, setMethod] = useState<QisBasketMethod>('vol_rp');
  const [targetVol, setTargetVol] = useState(0.1);
  const [cvarAlpha, setCvarAlpha] = useState(0.05);
  const [lookback, setLookback] = useState(63);
  const [rebalance, setRebalance] = useState(21);
  const [methodConfirmed, setMethodConfirmed] = useState(true);
  const [methodExpanded, setMethodExpanded] = useState(false);
  const [cards, setCards] = useState<BasketMemberCard[]>(defaultCards);

  const specsJson = useMemo(() => basketSpecsJson(cards), [cards]);
  const confirmedCount = cards.filter((c) => c.confirmed).length;
  const draftOpen = cards.some((c) => !c.confirmed);
  const ready = methodConfirmed && !draftOpen && confirmedCount >= 2;

  useEffect(() => {
    onChange({
      ready,
      methodConfirmed,
      method,
      targetVol,
      cvarAlpha,
      lookback,
      rebalance,
      specsJson,
      confirmedCount,
    });
  }, [ready, methodConfirmed, method, targetVol, cvarAlpha, lookback, rebalance, specsJson, confirmedCount, onChange]);

  const touchMethod = () => {
    setMethodConfirmed(false);
    setMethodExpanded(true);
  };

  const updateCard = (id: string, patch: Partial<BasketMemberCard>) => {
    setCards((prev) => prev.map((c) => (c.uid === id ? { ...c, ...patch, confirmed: patch.confirmed ?? false, expanded: true } : c)));
  };

  const setKind = (id: string, kind: BasketMemberKind) => {
    setCards((prev) =>
      prev.map((c) =>
        c.uid === id ? { ...c, kind, params: defaultParams(kind), confirmed: false, expanded: true } : c,
      ),
    );
  };

  const methodSummary =
    `${method === 'vol_rp' ? 'Risk Parity' : 'CVaR Risk Parity'} · 目标波动 ${(targetVol * 100).toFixed(0)}%` +
    (method === 'cvar_rp' ? ` · CVaR α ${(cvarAlpha * 100).toFixed(0)}%` : '') +
    ` · lookback ${lookback} · rebalance ${rebalance}d`;

  return (
    <div className="flex flex-col gap-2 w-full max-w-4xl text-left">
      <div className="rounded-md border border-slate-200 bg-slate-50 px-2.5 py-2">
        <div className="flex items-center gap-2">
          <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">组合方法</span>
          {methodConfirmed ? (
            <span className="text-[11px] font-bold text-[#000066]">{methodSummary}</span>
          ) : (
            <span className="text-[11px] text-slate-500">修改后需重新确认组合方法</span>
          )}
          <button
            type="button"
            className="ml-auto inline-flex items-center gap-1 text-[10px] font-bold text-[#000066]"
            onClick={() => setMethodExpanded((v) => !v)}
          >
            {methodExpanded ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
            {methodExpanded ? '收起' : '查看详细设定'}
          </button>
        </div>
        {(!methodConfirmed || methodExpanded) && (
          <div className="mt-2 flex flex-col gap-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <div className="flex rounded-md border border-slate-200 overflow-hidden">
                {METHODS.map((m) => (
                  <button
                    key={m.key}
                    type="button"
                    disabled={disabled}
                    className={btn(method === m.key, disabled)}
                    onClick={() => {
                      setMethod(m.key);
                      touchMethod();
                    }}
                  >
                    {m.label}
                  </button>
                ))}
              </div>
              <div className="flex rounded-md border border-slate-200 overflow-hidden">
                {TARGET_VOLS.map((v) => (
                  <button
                    key={v}
                    type="button"
                    disabled={disabled}
                    className={btn(Math.abs(targetVol - v) < 1e-9, disabled)}
                    onClick={() => {
                      setTargetVol(v);
                      touchMethod();
                    }}
                  >
                    {(v * 100).toFixed(0)}%
                  </button>
                ))}
              </div>
              {method === 'cvar_rp' && (
                <div className="flex rounded-md border border-slate-200 overflow-hidden">
                  {[0.05, 0.1].map((a) => (
                    <button
                      key={a}
                      type="button"
                      disabled={disabled}
                      className={btn(Math.abs(cvarAlpha - a) < 1e-9, disabled)}
                      onClick={() => {
                        setCvarAlpha(a);
                        touchMethod();
                      }}
                    >
                      α {(a * 100).toFixed(0)}%
                    </button>
                  ))}
                </div>
              )}
              <label className="flex items-center gap-1 text-[10px] text-slate-500">
                Lookback
                <input
                  type="number"
                  min={20}
                  max={504}
                  disabled={disabled}
                  value={lookback}
                  onChange={(e) => {
                    const v = Number(e.target.value);
                    if (Number.isFinite(v) && v >= 20 && v <= 504) {
                      setLookback(Math.round(v));
                      touchMethod();
                    }
                  }}
                  className="w-14 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066]"
                />
              </label>
              <label className="flex items-center gap-1 text-[10px] text-slate-500">
                Rebal
                <input
                  type="number"
                  min={1}
                  max={126}
                  disabled={disabled}
                  value={rebalance}
                  onChange={(e) => {
                    const v = Number(e.target.value);
                    if (Number.isFinite(v) && v >= 1 && v <= 126) {
                      setRebalance(Math.round(v));
                      touchMethod();
                    }
                  }}
                  className="w-12 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066]"
                />
                d
              </label>
              <button
                type="button"
                disabled={disabled}
                className="px-2 py-1 text-[10px] font-bold rounded bg-[#000066] text-white disabled:opacity-50"
                onClick={() => {
                  setMethodConfirmed(true);
                  setMethodExpanded(false);
                }}
              >
                确认组合方法
              </button>
            </div>
          </div>
        )}
      </div>

      {cards.map((card, idx) => (
        <div key={card.uid} className="rounded-md border border-slate-200 bg-white px-2.5 py-2">
          <div className="flex items-center gap-2">
            <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">子策略 {idx + 1}</span>
            {card.confirmed && !card.expanded ? (
              <span className="text-[11px] font-bold text-[#000066]">{summaryOf(card)}</span>
            ) : (
              <span className="text-[11px] text-slate-500">{card.kind ? summaryOf(card) : '选择子策略并确认'}</span>
            )}
            <button
              type="button"
              className="ml-auto inline-flex items-center gap-1 text-[10px] font-bold text-[#000066]"
              onClick={() => setCards((prev) => prev.map((c) => (c.uid === card.uid ? { ...c, expanded: !c.expanded } : c)))}
            >
              {card.expanded ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
              {card.expanded ? '收起' : '查看详细设定'}
            </button>
            <button
              type="button"
              disabled={disabled}
              className="text-slate-400 hover:text-[#D20A10]"
              title="移除该子策略"
              onClick={() => setCards((prev) => prev.filter((c) => c.uid !== card.uid))}
            >
              <Trash2 size={13} />
            </button>
          </div>
          {(!card.confirmed || card.expanded) && (
            <div className="mt-2 flex flex-col gap-1.5">
              <div className="flex rounded-md border border-slate-200 overflow-hidden w-fit">
                {KINDS.map((k) => (
                  <button
                    key={k.key}
                    type="button"
                    disabled={disabled}
                    className={btn(card.kind === k.key, disabled)}
                    onClick={() => setKind(card.uid, k.key)}
                  >
                    {k.label}
                  </button>
                ))}
              </div>
              {(card.kind === 'vrv' || card.kind === 'vrv4') && (
                <div className="flex flex-wrap items-center gap-2">
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    {VRV_ASSETS.map((u) => (
                      <button
                        key={u.key}
                        type="button"
                        disabled={disabled}
                        className={btn(card.params.universe === u.key, disabled)}
                        onClick={() => updateCard(card.uid, { params: { ...card.params, universe: u.key } })}
                      >
                        {u.label}
                      </button>
                    ))}
                  </div>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    {TILTS.map((t) => (
                      <button
                        key={t.key}
                        type="button"
                        disabled={disabled}
                        className={btn(card.params.tilt === t.key, disabled)}
                        onClick={() =>
                          updateCard(card.uid, {
                            params: { ...vrvDefaults(card.kind as 'vrv' | 'vrv4', t.key), universe: card.params.universe },
                          })
                        }
                      >
                        {t.label}
                      </button>
                    ))}
                  </div>
                  {(
                    [
                      ['lambda_tilt', 'λ', 0.05, 5, 0.05],
                      ['l_min', 'Lmin', 0, 5, 0.05],
                      ['l_max', 'Lmax', 0.05, 8, 0.05],
                      ['target_otm_delta', 'OTM δ', 0.05, 0.45, 0.01],
                      ['long_delta_threshold', 'Long thr', 0, 1, 0.01],
                      ['option_fee_pct', 'Opt fee', 0, 0.05, 0.0001],
                      ['futures_fee_pct', 'Fut fee', 0, 0.05, 0.0001],
                    ] as const
                  ).map(([key, label, min, max, step]) => (
                    <label key={key} className="flex items-center gap-1 text-[10px] text-slate-500">
                      {label}
                      <input
                        type="number"
                        min={min}
                        max={max}
                        step={step}
                        disabled={disabled}
                        value={card.params[key] ?? 0}
                        onChange={(e) => {
                          const v = Number(e.target.value);
                          if (Number.isFinite(v)) updateCard(card.uid, { params: { ...card.params, [key]: v } });
                        }}
                        className="w-14 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066]"
                      />
                    </label>
                  ))}
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    {(['both', 'short_only', 'long_only'] as QisVolRvBookMode[]).map((bm) => (
                      <button
                        key={bm}
                        type="button"
                        disabled={disabled}
                        className={btn(card.params.book_mode === bm, disabled)}
                        onClick={() => updateCard(card.uid, { params: { ...card.params, book_mode: bm } })}
                      >
                        {bm}
                      </button>
                    ))}
                  </div>
                </div>
              )}
              {card.kind === 'cal' && (
                <div className="flex flex-wrap items-center gap-2">
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    {CAL_UNIS.map((u) => (
                      <button
                        key={u.key}
                        type="button"
                        disabled={disabled}
                        className={btn(card.params.universe === u.key, disabled)}
                        onClick={() => updateCard(card.uid, { params: { ...card.params, universe: u.key } })}
                      >
                        {u.label}
                      </button>
                    ))}
                  </div>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    {CAL_SIGNALS.map((s) => (
                      <button
                        key={s.key}
                        type="button"
                        disabled={disabled}
                        className={btn(card.params.signal === s.key, disabled)}
                        onClick={() => updateCard(card.uid, { params: { ...card.params, signal: s.key } })}
                      >
                        {s.label}
                      </button>
                    ))}
                  </div>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    {(['3M-6M', '1M-3M'] as QisTenorPair[]).map((t) => (
                      <button
                        key={t}
                        type="button"
                        disabled={disabled}
                        className={btn(card.params.tenor_pair === t, disabled)}
                        onClick={() => updateCard(card.uid, { params: { ...card.params, tenor_pair: t } })}
                      >
                        {t}
                      </button>
                    ))}
                  </div>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    {(['both', 'long_only', 'short_only'] as QisSideMode[]).map((s) => (
                      <button
                        key={s}
                        type="button"
                        disabled={disabled}
                        className={btn(card.params.side_mode === s, disabled)}
                        onClick={() => updateCard(card.uid, { params: { ...card.params, side_mode: s } })}
                      >
                        {s}
                      </button>
                    ))}
                  </div>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    {(['iv', 'iv2'] as QisSpreadMode[]).map((s) => (
                      <button
                        key={s}
                        type="button"
                        disabled={disabled}
                        className={btn(card.params.spread_mode === s, disabled)}
                        onClick={() => updateCard(card.uid, { params: { ...card.params, spread_mode: s } })}
                      >
                        {s}
                      </button>
                    ))}
                  </div>
                  <label className="flex items-center gap-1 text-[10px] text-slate-500">
                    z
                    <input
                      type="number"
                      min={20}
                      max={756}
                      disabled={disabled}
                      value={card.params.z_window ?? 252}
                      onChange={(e) => {
                        const v = Number(e.target.value);
                        if (Number.isFinite(v) && v >= 20 && v <= 756) {
                          updateCard(card.uid, { params: { ...card.params, z_window: Math.round(v) } });
                        }
                      }}
                      className="w-14 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066]"
                    />
                  </label>
                </div>
              )}
              {card.kind === 'carry' && (
                <div className="flex flex-wrap items-center gap-2">
                  {(
                    [
                      ['open_every_n', '开仓间隔', 1, 63, 1],
                      ['n_roll', 'n_roll', 0, 20, 1],
                      ['daily_budget_frac', 'budget', 0.01, 1, 0.01],
                      ['short_min_dte', 'min DTE', 1, 60, 1],
                    ] as const
                  ).map(([key, label, min, max, step]) => (
                    <label key={key} className="flex items-center gap-1 text-[10px] text-slate-500">
                      {label}
                      <input
                        type="number"
                        min={min}
                        max={max}
                        step={step}
                        disabled={disabled}
                        value={card.params[key] ?? 0}
                        onChange={(e) => {
                          const v = Number(e.target.value);
                          if (Number.isFinite(v)) updateCard(card.uid, { params: { ...card.params, [key]: v } });
                        }}
                        className="w-16 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066]"
                      />
                    </label>
                  ))}
                </div>
              )}
              <button
                type="button"
                disabled={disabled || !memberId(card)}
                className="w-fit px-2 py-1 text-[10px] font-bold rounded bg-[#000066] text-white disabled:opacity-40"
                onClick={() =>
                  setCards((prev) =>
                    prev.map((c) => (c.uid === card.uid ? { ...c, confirmed: true, expanded: false } : c)),
                  )
                }
              >
                确认子策略
              </button>
            </div>
          )}
        </div>
      ))}

      <div className="flex items-center gap-2">
        <button
          type="button"
          disabled={disabled || !methodConfirmed || draftOpen}
          title={!methodConfirmed ? '请先确认组合方法' : draftOpen ? '请先确认当前子策略' : '加入子策略'}
          className="inline-flex items-center gap-1 px-2 py-1 text-[10px] font-bold rounded border border-[#000066] text-[#000066] disabled:opacity-40"
          onClick={() =>
            setCards((prev) => [
              ...prev,
              { uid: uid(), kind: '', confirmed: false, expanded: true, params: {} },
            ])
          }
        >
          <Plus size={12} /> 子策略
        </button>
        <span className="text-[10px] text-slate-400">
          {ready
            ? `${confirmedCount} 个子策略已确认，将进行 Basket 组合`
            : '确认组合方法与全部子策略后才会组合；至少保留 2 个已确认子策略'}
        </span>
      </div>
    </div>
  );
};

export default QisBasketBuilder;
