import React from 'react';
import {
  Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import type { Columns, Row } from '../../../services/api_v1/homResearch';
import { BRAND, CHART_AXIS, CHART_GRID, CHART_TOOLTIP, seriesColor, UI } from '../../../utils/brand';

export const num = (v: any): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);

export function fmt(v: any, d = 2): string {
  const n = num(v);
  return n === null ? '—' : n.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
}
export function pct(v: any, d = 2): string {
  const n = num(v);
  return n === null ? '—' : `${(n * 100).toFixed(d)}%`;
}
export function cny(v: any): string {
  const n = num(v);
  if (n === null) return '—';
  const a = Math.abs(n);
  if (a >= 1e6) return `${(n / 1e6).toFixed(2)}M`;
  if (a >= 1e4) return `${(n / 1e3).toFixed(1)}K`;
  return n.toLocaleString('en-US', { maximumFractionDigits: 0 });
}
export const signClass = (v: any) => {
  const n = num(v);
  return n === null || n === 0 ? '' : n > 0 ? UI.pos : UI.neg;
};

export function rows(cols: Columns | undefined | null, keys?: string[]): Row[] {
  if (!cols || !cols.date) return [];
  const ks = keys ? ['date', ...keys.filter((k) => k !== 'date' && cols[k])] : Object.keys(cols);
  const out: Row[] = new Array(cols.date.length);
  for (let i = 0; i < out.length; i++) {
    const r: Row = {};
    for (const k of ks) r[k] = cols[k][i];
    out[i] = r;
  }
  return out;
}

export function cumulate(data: Row[], keys: string[]): Row[] {
  const acc: Record<string, number> = Object.fromEntries(keys.map((k) => [k, 0]));
  return data.map((r) => {
    const o: Row = { ...r };
    keys.forEach((k) => {
      acc[k] += r[k] || 0;
      o[k] = acc[k];
    });
    return o;
  });
}

export const Card: React.FC<{ title: React.ReactNode; hint?: React.ReactNode; right?: React.ReactNode; children: React.ReactNode; className?: string }> = ({
  title, hint, right, children, className = '',
}) => (
  <section className={`${UI.card} p-4 ${className}`}>
    <div className="flex flex-wrap items-start justify-between gap-2 mb-3">
      <div>
        <h3 className={`${UI.title} text-sm`}>{title}</h3>
        {hint && <p className={`${UI.subtitle} mt-0.5`}>{hint}</p>}
      </div>
      {right}
    </div>
    {children}
  </section>
);

export type KpiItem = { label: string; value: React.ReactNode; raw?: any; note?: string };

export const Kpis: React.FC<{ items: KpiItem[] }> = ({ items }) => (
  <div className="grid grid-cols-2 sm:grid-cols-4 xl:grid-cols-6 gap-2">
    {items.map((k) => (
      <div key={k.label} className="bg-slate-50 rounded px-3 py-2" title={k.note}>
        <div className="text-[10px] text-slate-500 truncate">{k.label}</div>
        <div className={`text-sm font-mono tabular-nums font-bold ${signClass(k.raw)}`}>{k.value}</div>
        {k.note && <div className="text-[10px] text-slate-400 truncate">{k.note}</div>}
      </div>
    ))}
  </div>
);

export type Col = {
  key: string;
  label: string;
  f?: (v: any, r: Row) => React.ReactNode;
  sign?: boolean;
  left?: boolean;
};

export const Table: React.FC<{
  cols: Col[];
  data: Row[];
  onRow?: (r: Row) => void;
  active?: (r: Row) => boolean;
  maxH?: number;
  empty?: string;
}> = ({ cols, data, onRow, active, maxH = 360, empty = '暂无数据' }) => (
  <div className="overflow-auto" style={{ maxHeight: maxH }}>
    <table className="w-full text-[11px] tabular-nums">
      <thead className="sticky top-0 bg-slate-100 text-slate-600">
        <tr>
          {cols.map((c) => (
            <th key={c.key} className={`px-2 py-1.5 whitespace-nowrap font-semibold ${c.left ? 'text-left' : 'text-right'}`}>
              {c.label}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {data.length === 0 && (
          <tr>
            <td colSpan={cols.length} className="px-2 py-4 text-center text-slate-400">{empty}</td>
          </tr>
        )}
        {data.map((r, i) => (
          <tr
            key={i}
            onClick={onRow ? () => onRow(r) : undefined}
            className={`border-b border-slate-100 ${onRow ? 'cursor-pointer hover:bg-slate-50' : ''}`}
            style={active?.(r) ? { background: BRAND.yellow, color: BRAND.blue } : undefined}
          >
            {cols.map((c) => (
              <td key={c.key} className={`px-2 py-1 whitespace-nowrap ${c.left ? 'text-left' : 'text-right font-mono'} ${c.sign ? signClass(r[c.key]) : ''}`}>
                {c.f ? c.f(r[c.key], r) : r[c.key] ?? '—'}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  </div>
);

export const Segments: React.FC<{ items: { key: string; label: string }[]; value: string; onChange: (k: string) => void; name?: string }> = ({
  items, value, onChange, name,
}) => (
  <div className={UI.segmentWrap} role="tablist" aria-label={name}>
    {items.map((it) => (
      <button
        key={it.key}
        type="button"
        role="tab"
        aria-selected={value === it.key}
        onClick={() => onChange(it.key)}
        className={`px-3 py-1 text-xs rounded ${value === it.key ? UI.segmentOn : UI.segmentOff}`}
      >
        {it.label}
      </button>
    ))}
  </div>
);

export type Series = { key: string; label: string; color?: string; dash?: boolean };

const axisTick = { fontSize: 10, fill: CHART_AXIS };

export const Lines: React.FC<{
  data: Row[];
  series: Series[];
  height?: number;
  x?: string;
  xLabel?: string;
  yFmt?: (v: any) => string;
  zero?: boolean;
  numericX?: boolean;
}> = ({ data, series, height = 240, x = 'date', xLabel = '日期', yFmt = cny, zero = true, numericX = false }) => (
  <div style={{ width: '100%', height }}>
    <ResponsiveContainer>
      <LineChart data={data} margin={{ top: 5, right: 16, left: 4, bottom: 14 }}>
        <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID} />
        <XAxis
          dataKey={x} tick={axisTick} minTickGap={40} stroke={CHART_AXIS}
          {...(numericX ? { type: 'number' as const, domain: ['dataMin', 'dataMax'] } : {})}
          label={{ value: xLabel, position: 'insideBottom', offset: -10, fontSize: 10, fill: BRAND.muted }}
        />
        <YAxis tick={axisTick} width={58} stroke={CHART_AXIS} tickFormatter={yFmt} domain={['auto', 'auto']} />
        <Tooltip contentStyle={CHART_TOOLTIP} formatter={(v: any) => yFmt(v)} />
        <Legend verticalAlign="top" height={24} wrapperStyle={{ fontSize: 10, color: BRAND.ink }} />
        {zero && <ReferenceLine y={0} stroke={BRAND.muted} />}
        {series.map((s, i) => (
          <Line
            key={s.key} dataKey={s.key} name={s.label} stroke={s.color || seriesColor(i)} strokeWidth={i === 0 ? 1.8 : 1.3}
            strokeDasharray={s.dash ? '4 3' : undefined} dot={false} isAnimationActive={false}
          />
        ))}
      </LineChart>
    </ResponsiveContainer>
  </div>
);

export const Bars: React.FC<{
  data: Row[];
  x: string;
  xLabel: string;
  series: Series[];
  height?: number;
  signed?: boolean;
  yFmt?: (v: any) => string;
  stacked?: boolean;
}> = ({ data, x, xLabel, series, height = 240, signed = false, yFmt = cny, stacked = false }) => (
  <div style={{ width: '100%', height }}>
    <ResponsiveContainer>
      <BarChart data={data} margin={{ top: 5, right: 16, left: 4, bottom: 14 }}>
        <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID} />
        <XAxis dataKey={x} tick={axisTick} stroke={CHART_AXIS} minTickGap={8}
          label={{ value: xLabel, position: 'insideBottom', offset: -10, fontSize: 10, fill: BRAND.muted }} />
        <YAxis tick={axisTick} width={58} stroke={CHART_AXIS} tickFormatter={yFmt} />
        <Tooltip contentStyle={CHART_TOOLTIP} formatter={(v: any) => yFmt(v)} />
        {series.length > 1 && <Legend verticalAlign="top" height={24} wrapperStyle={{ fontSize: 10 }} />}
        <ReferenceLine y={0} stroke={BRAND.muted} />
        {series.map((s, i) => (
          <Bar key={s.key} dataKey={s.key} name={s.label} fill={s.color || seriesColor(i)} isAnimationActive={false}
            stackId={stacked ? 'a' : undefined}>
            {signed && data.map((r, j) => <Cell key={j} fill={(r[s.key] || 0) >= 0 ? BRAND.blue : BRAND.citicRed} />)}
          </Bar>
        ))}
      </BarChart>
    </ResponsiveContainer>
  </div>
);

export const Tag: React.FC<{ children: React.ReactNode; strong?: boolean }> = ({ children, strong }) => (
  <span
    className="inline-block px-1.5 py-0.5 rounded text-[10px] font-bold"
    style={strong ? { background: BRAND.yellow, color: BRAND.blue } : { background: BRAND.surface, color: BRAND.muted }}
  >
    {children}
  </span>
);
