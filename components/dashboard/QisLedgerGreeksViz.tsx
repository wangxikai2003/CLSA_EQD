import React, { useMemo, useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  QisLedgerGreeksSeriesPoint,
  QisLedgerRow,
  QisLedgerSummary,
  QisVolRvParams,
  QisHomParams,
} from '../../services/api_v1';

type TenorFilter = 'all' | 'near' | 'far';
type CpFilter = 'all' | 'C' | 'P';
type GreekKey = 'eod_gamma' | 'eod_delta' | 'eod_vega' | 'eod_theta';
type BucketKey = 'call' | 'put' | 'future' | 'total';

const GREEK_OPTS: { id: GreekKey; label: string }[] = [
  { id: 'eod_gamma', label: 'Γ_c' },
  { id: 'eod_delta', label: 'Dollar Δ' },
  { id: 'eod_vega', label: 'ν' },
  { id: 'eod_theta', label: 'Θ' },
];

const BUCKET_OPTS: { id: BucketKey; label: string; color: string }[] = [
  { id: 'call', label: 'Call', color: '#0369a1' },
  { id: 'put', label: 'Put', color: '#9f1239' },
  { id: 'future', label: 'Future', color: '#0f766e' },
  { id: 'total', label: '合计', color: '#000066' },
];

/** Display key for dollar delta on F (API field eod_delta = δ·m·F, no ÷100). */
const DOLLAR_DELTA_KEY = 'Dollar Δ';

function segBtn(active: boolean) {
  return `px-2 py-1 text-[10px] font-bold ${
    active ? 'bg-[#000066] text-white' : 'bg-white text-slate-600'
  }`;
}

function optionRows(rows: QisLedgerRow[]) {
  return rows.filter(
    (r) =>
      String(r.asset_type || '').toUpperCase() === 'OPTION' &&
      Math.abs(Number(r.curr_pos) || 0) > 1e-12 &&
      r.expiry &&
      r.strike != null &&
      Number.isFinite(Number(r.strike)),
  );
}

function classifyTenor(rows: QisLedgerRow[]): { near: string | null; far: Set<string> } {
  const exps = Array.from(
    new Set(optionRows(rows).map((r) => String(r.expiry).slice(0, 10))),
  ).sort();
  if (!exps.length) return { near: null, far: new Set() };
  const near = exps[0];
  return { near, far: new Set(exps.slice(1)) };
}

function passFilters(
  r: QisLedgerRow,
  tenor: TenorFilter,
  cp: CpFilter,
  near: string | null,
  far: Set<string>,
) {
  const exp = String(r.expiry || '').slice(0, 10);
  if (tenor === 'near' && exp !== near) return false;
  if (tenor === 'far' && !far.has(exp)) return false;
  if (cp !== 'all') {
    const side = String(r.cp || '').toUpperCase().slice(0, 1);
    if (side !== cp) return false;
  }
  return true;
}

function greekVal(r: QisLedgerRow, key: GreekKey) {
  const v = Number(r[key]);
  return Number.isFinite(v) ? v : 0;
}

function fmtTick(v: number) {
  const a = Math.abs(v);
  if (a >= 1e6) return `${(v / 1e6).toFixed(1)}m`;
  if (a >= 1e4) return `${(v / 1e4).toFixed(1)}万`;
  if (a >= 100) return v.toFixed(0);
  return v.toFixed(1);
}

export function LedgerGreeksTimeSeries({
  series,
}: {
  series: QisLedgerGreeksSeriesPoint[] | null | undefined;
}) {
  const [metric, setMetric] = useState<GreekKey>('eod_delta');
  const [buckets, setBuckets] = useState<Record<BucketKey, boolean>>({
    call: true,
    put: true,
    future: true,
    total: true,
  });

  const chartData = useMemo(() => {
    if (!series?.length) return [];
    return series.map((pt) => {
      const row: Record<string, string | number> = { d: pt.d };
      for (const b of BUCKET_OPTS) {
        const key = `${b.id}_${metric}` as keyof QisLedgerGreeksSeriesPoint;
        const v = Number(pt[key]);
        row[b.label] = Number.isFinite(v) ? v : 0;
      }
      return row;
    });
  }, [series, metric]);

  const toggleBucket = (id: BucketKey) => {
    setBuckets((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  if (!series?.length) {
    return (
      <p className="text-[11px] text-slate-400 py-2">暂无全周期 Greeks 时间序列（需已写入台账）。</p>
    );
  }

  const metricLabel = GREEK_OPTS.find((g) => g.id === metric)?.label || metric;

  return (
    <div className="mb-4 border border-slate-200 rounded-md p-2 space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[10px] font-bold text-[#000066]">Greeks 时间序列</span>
        <span className="text-[10px] font-bold text-slate-500 ml-1">指标</span>
        <div className="flex rounded-md border border-slate-200 overflow-hidden">
          {GREEK_OPTS.map((g) => (
            <button
              key={g.id}
              type="button"
              className={segBtn(metric === g.id)}
              onClick={() => setMetric(g.id)}
            >
              {g.label}
            </button>
          ))}
        </div>
        <span className="text-[10px] font-bold text-slate-500 ml-1">显示</span>
        <div className="flex rounded-md border border-slate-200 overflow-hidden">
          {BUCKET_OPTS.map((b) => (
            <button
              key={b.id}
              type="button"
              className={segBtn(buckets[b.id])}
              onClick={() => toggleBucket(b.id)}
            >
              {b.label}
            </button>
          ))}
        </div>
      </div>
      <div className="text-[10px] text-slate-500">
        {metricLabel} 按日加总 · Call / Put / Future 可开关（合计 = 三者之和；日终按 Dollar Δ 对齐期货后合计 ≈ 0）
      </div>
      <div className="h-64">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={chartData} margin={{ top: 8, right: 8, left: 0, bottom: 4 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
            <XAxis dataKey="d" tick={{ fontSize: 9 }} minTickGap={40} />
            <YAxis tick={{ fontSize: 10 }} tickFormatter={fmtTick} width={52} />
            <Tooltip formatter={(v: number) => fmtTick(v)} contentStyle={{ fontSize: 11 }} />
            <Legend wrapperStyle={{ fontSize: 10 }} />
            {BUCKET_OPTS.filter((b) => buckets[b.id]).map((b) => (
              <Line
                key={b.id}
                type="monotone"
                dataKey={b.label}
                stroke={b.color}
                dot={false}
                strokeWidth={b.id === 'total' ? 2 : 1.5}
                strokeDasharray={b.id === 'total' ? '4 3' : undefined}
              />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

export function LedgerGreeksCharts({
  rows,
  series,
}: {
  rows: QisLedgerRow[];
  series?: QisLedgerGreeksSeriesPoint[] | null;
}) {
  const [tenor, setTenor] = useState<TenorFilter>('all');
  const [cp, setCp] = useState<CpFilter>('all');
  const [metric, setMetric] = useState<GreekKey>('eod_gamma');
  const { near, far } = useMemo(() => classifyTenor(rows), [rows]);

  const filtered = useMemo(() => {
    return optionRows(rows).filter((r) => passFilters(r, tenor, cp, near, far));
  }, [rows, tenor, cp, near, far]);

  const byStrike = useMemo(() => {
    const map = new Map<number, { strike: number; call: number; put: number; total: number }>();
    for (const r of filtered) {
      const k = Number(r.strike);
      const side = String(r.cp || '').toUpperCase().slice(0, 1);
      const slot = map.get(k) || { strike: k, call: 0, put: 0, total: 0 };
      const v = greekVal(r, metric);
      if (side === 'C') slot.call += v;
      else if (side === 'P') slot.put += v;
      slot.total += v;
      map.set(k, slot);
    }
    return Array.from(map.values()).sort((a, b) => a.strike - b.strike);
  }, [filtered, metric]);

  const byTenor = useMemo(() => {
    const map = new Map<string, { expiry: string; value: number; label: string }>();
    for (const r of filtered) {
      const exp = String(r.expiry).slice(0, 10);
      const slot = map.get(exp) || {
        expiry: exp,
        value: 0,
        label: near && exp === near ? `${exp} 近` : `${exp}`,
      };
      slot.value += greekVal(r, metric);
      map.set(exp, slot);
    }
    return Array.from(map.values()).sort((a, b) => a.expiry.localeCompare(b.expiry));
  }, [filtered, metric, near]);

  const byGreek = useMemo(() => {
    const map = new Map<string, Record<string, number | string>>();
    for (const r of filtered) {
      const exp = String(r.expiry).slice(0, 10);
      const slot = (map.get(exp) || {
        expiry: exp,
        Γ_c: 0,
        [DOLLAR_DELTA_KEY]: 0,
        ν: 0,
        Θ: 0,
      }) as Record<string, number | string>;
      slot['Γ_c'] = Number(slot['Γ_c']) + greekVal(r, 'eod_gamma');
      slot[DOLLAR_DELTA_KEY] = Number(slot[DOLLAR_DELTA_KEY]) + greekVal(r, 'eod_delta');
      slot['ν'] = Number(slot['ν']) + greekVal(r, 'eod_vega');
      slot['Θ'] = Number(slot['Θ']) + greekVal(r, 'eod_theta');
      map.set(exp, slot);
    }
    return Array.from(map.values()).sort((a, b) =>
      String(a.expiry).localeCompare(String(b.expiry)),
    );
  }, [filtered]);

  const metricLabel = GREEK_OPTS.find((g) => g.id === metric)?.label || metric;
  const hasOpts = optionRows(rows).length > 0;

  return (
    <div className="mb-4 space-y-3">
      <LedgerGreeksTimeSeries series={series} />
      {!hasOpts ? (
        <p className="text-[11px] text-slate-400 py-2">当日无期权持仓，无法画横截面 Greeks 分布。</p>
      ) : null}
      {hasOpts ? (
      <>
      <div className="text-[10px] font-bold text-[#000066]">当日横截面分布</div>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[10px] font-bold text-slate-500">Tenor</span>
        <div className="flex rounded-md border border-slate-200 overflow-hidden">
          {(
            [
              ['all', '全部'],
              ['near', near ? `近月 ${near.slice(5)}` : '近月'],
              ['far', '远月'],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              disabled={id === 'far' && far.size === 0}
              className={`${segBtn(tenor === id)} disabled:opacity-40`}
              onClick={() => setTenor(id)}
            >
              {label}
            </button>
          ))}
        </div>
        <span className="text-[10px] font-bold text-slate-500 ml-1">Call/Put</span>
        <div className="flex rounded-md border border-slate-200 overflow-hidden">
          {(
            [
              ['all', '全部'],
              ['C', 'Call'],
              ['P', 'Put'],
            ] as const
          ).map(([id, label]) => (
            <button key={id} type="button" className={segBtn(cp === id)} onClick={() => setCp(id)}>
              {label}
            </button>
          ))}
        </div>
        <span className="text-[10px] font-bold text-slate-500 ml-1">指标</span>
        <div className="flex rounded-md border border-slate-200 overflow-hidden">
          {GREEK_OPTS.map((g) => (
            <button
              key={g.id}
              type="button"
              className={segBtn(metric === g.id)}
              onClick={() => setMetric(g.id)}
            >
              {g.label}
            </button>
          ))}
        </div>
        <span className="text-[10px] text-slate-400 ml-auto">{filtered.length} 条期权腿</span>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
        <div className="border border-slate-200 rounded-md p-2">
          <div className="text-[10px] font-bold text-[#000066] mb-1">
            {metricLabel} × 行权价
          </div>
          <div className="h-52">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={byStrike} margin={{ top: 8, right: 8, left: 0, bottom: 4 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="strike" tick={{ fontSize: 10 }} />
                <YAxis tick={{ fontSize: 10 }} tickFormatter={fmtTick} width={48} />
                <Tooltip formatter={(v: number) => fmtTick(v)} />
                <Legend wrapperStyle={{ fontSize: 10 }} />
                {cp === 'P' ? null : (
                  <Bar dataKey="call" name="Call" fill="#000066" stackId={cp === 'all' ? 'a' : undefined} />
                )}
                {cp === 'C' ? null : (
                  <Bar
                    dataKey="put"
                    name="Put"
                    fill="#0f766e"
                    stackId={cp === 'all' ? 'a' : undefined}
                  />
                )}
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="border border-slate-200 rounded-md p-2">
          <div className="text-[10px] font-bold text-[#000066] mb-1">
            {metricLabel} × Tenor（到期日）
          </div>
          <div className="h-52">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={byTenor} margin={{ top: 8, right: 8, left: 0, bottom: 4 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="label" tick={{ fontSize: 10 }} />
                <YAxis tick={{ fontSize: 10 }} tickFormatter={fmtTick} width={48} />
                <Tooltip formatter={(v: number) => fmtTick(v)} />
                <Bar dataKey="value" name={metricLabel} fill="#000066" />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>

      <div className="border border-slate-200 rounded-md p-2">
        <div className="text-[10px] font-bold text-[#000066] mb-1">
          各 Greeks × Tenor（当前 Call/Put / 近远月筛选仍生效）
        </div>
        <div className="h-56">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={byGreek} margin={{ top: 8, right: 8, left: 0, bottom: 4 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis dataKey="expiry" tick={{ fontSize: 10 }} />
              <YAxis tick={{ fontSize: 10 }} tickFormatter={fmtTick} width={48} />
              <Tooltip formatter={(v: number) => fmtTick(v)} />
              <Legend wrapperStyle={{ fontSize: 10 }} />
              <Bar dataKey="Γ_c" fill="#000066" />
              <Bar dataKey={DOLLAR_DELTA_KEY} fill="#0369a1" />
              <Bar dataKey="ν" fill="#a16207" />
              <Bar dataKey="Θ" fill="#9f1239" />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>
      </>
      ) : null}
    </div>
  );
}

function pickSpotForward(rows: QisLedgerRow[]) {
  let spot: number | null = null;
  let forward: number | null = null;
  for (const r of rows) {
    if (spot == null && r.spot != null && Number.isFinite(Number(r.spot))) spot = Number(r.spot);
    if (
      forward == null &&
      r.forward != null &&
      Number.isFinite(Number(r.forward)) &&
      String(r.asset_type || '').toUpperCase() !== 'FUTURE'
    ) {
      forward = Number(r.forward);
    }
  }
  if (forward == null) {
    for (const r of rows) {
      if (
        String(r.asset_type || '').toUpperCase() === 'FUTURE' &&
        r.close_price != null &&
        Number.isFinite(Number(r.close_price))
      ) {
        forward = Number(r.close_price);
        break;
      }
    }
  }
  return { spot, forward };
}

export function LedgerFormulaPanel({
  rows,
  summary,
  params,
}: {
  rows: QisLedgerRow[];
  summary: QisLedgerSummary | null | undefined;
  params: QisVolRvParams & QisHomParams & { strategy_id?: string };
}) {
  const { spot, forward } = useMemo(() => pickSpotForward(rows), [rows]);
  const mOpt = rows.find((r) => String(r.asset_type).toUpperCase() === 'OPTION')?.multiplier;
  const mFut = rows.find((r) => String(r.asset_type).toUpperCase() === 'FUTURE')?.multiplier;
  const thr = params.long_delta_threshold;
  const otm = params.target_otm_delta;

  return (
    <details className="mb-4 border border-slate-200 rounded-md open:shadow-sm">
      <summary className="cursor-pointer select-none px-3 py-2 text-[11px] font-bold text-[#000066]">
        Greeks / 保证金公式与当前参数
      </summary>
      <div className="px-3 pb-3 text-[10px] text-slate-700 space-y-3 border-t border-slate-100 pt-2">
        <div>
          <div className="font-bold text-slate-500 mb-1">当前参数（本页回测 / 当日标记）</div>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-x-3 gap-y-1 font-mono tabular-nums">
            <div>universe = {String(params.universe ?? '—')}</div>
            <div>tilt = {String(params.tilt ?? '—')}</div>
            <div>hedger = {String(params.hedger_mode ?? 'eod_close')}</div>
            <div>target_otm_δ = {otm != null ? Number(otm).toFixed(2) : '—'}</div>
            <div>long_δ_band = {thr != null ? Number(thr).toFixed(2) : '—'}</div>
            <div>m_opt = {mOpt != null ? Number(mOpt) : '—'}</div>
            <div>m_fut = {mFut != null ? Number(mFut) : '—'}</div>
            <div>S (spot) = {spot != null ? spot.toFixed(2) : '—'}</div>
            <div>F (fwd/fut) = {forward != null ? forward.toFixed(2) : '—'}</div>
            <div>λ = {params.lambda_tilt != null ? Number(params.lambda_tilt).toFixed(2) : '—'}</div>
            <div>
              L∈[{params.l_min != null ? Number(params.l_min).toFixed(2) : '—'},{' '}
              {params.l_max != null ? Number(params.l_max).toFixed(2) : '—'}]
            </div>
            <div>margin_rate = 0.12</div>
          </div>
        </div>

        <div>
          <div className="font-bold text-slate-500 mb-1">原始 Black-76（对 F）</div>
          <p className="leading-relaxed">
            δ_F = ∂V/∂F（Call N(d₁)，Put N(d₁)−1）；γ_F = φ(d₁)/(F·σ√t)；ν = e<sup>−rt</sup> F φ(d₁)√t
            （每 1.0 绝对 vol）；Θ = 日历年 ∂V/∂t。期货：δ=1，γ=ν=Θ=0。
          </p>
        </div>

        <div>
          <div className="font-bold text-slate-500 mb-1">报表：Dollar Δ / Cash Gamma</div>
          <ul className="list-disc pl-4 space-y-1 leading-relaxed">
            <li>
              <b>Dollar Δ</b> = Σ n·δ_F·m·F（当日同到期 F，不 ÷100）。日终期货按 Dollar Δ 对齐，跨到期 F 不同时仍把账面合计对到 ≈ 0。
              与 Γ_c 同为「绝对 dollar-delta」单位：Γ_c ≈ F +1% 时 Dollar Δ 的变化量。
            </li>
            <li>
              <b>Γ_c</b> = Σ n·γ_F·m_opt·F² × 0.01（纯二阶；用 F；期货为 0）。
            </li>
            <li>
              <b>ν₁pt</b> = n·(ν/100)·m；<b>Θ₁d</b> = n·(Θ/365)·m。
            </li>
          </ul>
          {summary && (
            <p className="mt-1 font-mono text-slate-600">
              今日合计：Dollar Δ={summary.eod_delta?.toFixed(1) ?? '—'} · Γ_c=
              {summary.eod_gamma?.toFixed(2) ?? '—'} · ν={summary.eod_vega?.toFixed(1) ?? '—'} · Θ=
              {summary.eod_theta?.toFixed(1) ?? '—'}
            </p>
          )}
        </div>

        <div>
          <div className="font-bold text-slate-500 mb-1">保证金（中金所 IO/HO/MO 卖方估算）</div>
          <ul className="list-disc pl-4 space-y-1 leading-relaxed">
            <li>
              期权空头：|Q|·m · [权利金 + max(0.12·S − OTM, 0.07·S)]；OTM = Call max(K−S,0) / Put
              max(S−K,0)。非中金所期权不估。
            </li>
            <li>期货：|Q|·m_fut·F·margin_rate（默认 rate=0.12）。</li>
            <li>合计 / NAV = (期权空头保证金 + 期货保证金) / 当日 NAV。</li>
          </ul>
          {summary && (
            <p className="mt-1 font-mono text-slate-600">
              期权空头={summary.option_short_margin != null ? summary.option_short_margin.toFixed(0) : '—'} ·
              期货={summary.futures_margin != null ? summary.futures_margin.toFixed(0) : '—'} · 合计=
              {summary.total_margin_required != null ? summary.total_margin_required.toFixed(0) : '—'} ·
              /NAV=
              {summary.margin_to_nav_ratio != null
                ? `${(summary.margin_to_nav_ratio * 100).toFixed(2)}%`
                : '—'}
              {summary.margin_note ? ` · ${summary.margin_note}` : ''}
            </p>
          )}
        </div>
      </div>
    </details>
  );
}
