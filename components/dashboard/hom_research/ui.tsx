import React, { createContext, useContext, useEffect, useMemo, useState } from 'react';
import {
  Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, ReferenceArea, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import ChartZoomFrame, { type ChartRecalcMode, type ChartWindow } from '../ChartZoomFrame';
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
  if (a < 0.5) return '0';
  if (a >= 1e6) return `${(n / 1e6).toFixed(2)}M`;
  if (a >= 1e4) return `${(n / 1e3).toFixed(1)}K`;
  return n.toLocaleString('en-US', { maximumFractionDigits: 0 });
}
/** Lots: whole numbers stay integers, fractional lots keep two decimals. */
export const lots = (v: any) => fmt(v, num(v) !== null && Math.abs(v - Math.round(v)) > 1e-9 ? 2 : 0);
export const signClass = (v: any) => {
  const n = num(v);
  return n === null || Math.abs(n) < 1e-5 ? '' : n > 0 ? UI.pos : UI.neg;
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

/** Same as rows() for QIS-style columns keyed by `dates` or `d`. */
export function seriesRows(cols: Record<string, any> | undefined | null, keys?: string[]): Row[] {
  const axis: string[] | undefined = cols?.dates || cols?.d || cols?.date;
  if (!cols || !axis) return [];
  const ks = (keys || Object.keys(cols)).filter((k) => Array.isArray(cols[k]) && cols[k].length === axis.length && !['dates', 'd', 'date'].includes(k));
  return axis.map((date, i) => {
    const r: Row = { date };
    for (const k of ks) r[k] = cols[k][i];
    return r;
  });
}

export function useAsync<T>(fn: () => Promise<T>, deps: any[]) {
  const [state, set] = useState<{ data: T | null; err: string | null; loading: boolean }>({ data: null, err: null, loading: true });
  useEffect(() => {
    let live = true;
    set((s) => ({ ...s, loading: true, err: null }));
    fn().then((data) => live && set({ data, err: null, loading: false }))
      .catch((e) => live && set({ data: null, err: String(e.message || e), loading: false }));
    return () => { live = false; };

  }, deps);
  return state;
}

/** Click on a date chart opens that day's ledger. */
export const DrillContext = createContext<((date: string) => void) | null>(null);
export const useDrill = () => useContext(DrillContext);

export function downloadCsv(name: string, cols: string[], data: Row[]) {
  const esc = (v: any) => {
    const s = v == null ? '' : String(v);
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  const body = [cols.join(','), ...data.map((r) => cols.map((c) => esc(r[c])).join(','))].join('\n');
  const url = URL.createObjectURL(new Blob(['﻿' + body], { type: 'text/csv;charset=utf-8' }));
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

export const CsvButton: React.FC<{ name: string; cols: string[]; data: Row[]; label?: string }> = ({ name, cols, data, label = 'CSV' }) => (
  <button type="button" disabled={!data.length} onClick={() => downloadCsv(name, cols, data)}
    className="px-2 py-1 text-[10px] font-bold border border-slate-200 rounded text-[#000066] bg-white disabled:opacity-40">{label}</button>
);

/** QIS-style compact toggle group. */
export const Toggles: React.FC<{ label?: string; items: { key: string; label: string; color?: string; title?: string; disabled?: boolean }[];
  value: string | string[]; onChange: (k: string) => void }> = ({ label, items, value, onChange }) => {
  const on = (k: string) => (Array.isArray(value) ? value.includes(k) : value === k);
  return (
    <div className="flex items-center gap-1.5 flex-wrap">
      {label && <span className="text-[10px] font-bold text-slate-500">{label}</span>}
      <div className="flex flex-wrap rounded-md border border-slate-200 overflow-hidden" role="group" aria-label={label}>
        {items.map((it) => (
          <button key={it.key} type="button" title={it.title} disabled={it.disabled} aria-pressed={on(it.key)} onClick={() => onChange(it.key)}
            className={`px-2 py-1 text-[10px] font-bold disabled:opacity-40 ${on(it.key) ? 'bg-[#000066] text-white' : 'bg-white text-slate-600 hover:bg-slate-50'}`}
            style={on(it.key) && it.color ? { boxShadow: `inset 0 -2px 0 ${it.color}` } : undefined}>{it.label}</button>
        ))}
      </div>
    </div>
  );
};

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

export type Series = { key: string; label: string; color?: string; dash?: boolean; right?: boolean; width?: number };
export type Band = { from: string; to: string };

const axisTick = { fontSize: 10, fill: CHART_AXIS };

const Frame: React.FC<{ data: Row[]; x: string; keys: string[]; zoom: boolean; recalc?: ChartRecalcMode; height: number;
  children: (w: ChartWindow) => React.ReactNode }> = ({ data, x, keys, zoom, recalc = 'none', height, children }) => {
  const sig = keys.join('|');
  const yKeys = useMemo(() => sig.split('|').filter(Boolean), [sig]);
  if (!zoom) return <div style={{ width: '100%', height }}>{children({ data, yDomain: null, xZoom: 1, yZoom: 1 })}</div>;
  return <ChartZoomFrame data={data} dateKey={x} yKeys={yKeys} height={height} recalcMode={recalc}>{children}</ChartZoomFrame>;
};

const onDate = (drill: ((d: string) => void) | null) => (drill ? (st: any) => {
  const label = st?.activeLabel;
  if (typeof label === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(label)) drill(label);
} : undefined);

export const Lines: React.FC<{
  data: Row[];
  series: Series[];
  height?: number;
  x?: string;
  xLabel?: string;
  yFmt?: (v: any) => string;
  rFmt?: (v: any) => string;
  zero?: boolean;
  numericX?: boolean;
  zoom?: boolean;
  recalc?: ChartRecalcMode;
  bands?: Band[];
  testId?: string;
  rDomain?: [number, number];
}> = ({ data, series, height = 240, x = 'date', xLabel = '日期', yFmt = cny, rFmt, zero = true, numericX = false,
  zoom, recalc, bands, testId, rDomain }) => {
  const drill = useDrill();
  const dated = x === 'date' && !numericX;
  const right = new Set(series.filter((s) => s.right).map((s) => s.key));
  const rf = rFmt || yFmt;
  return (
    <div data-testid={testId} style={{ cursor: dated && drill ? 'crosshair' : undefined }}>
      <Frame data={data} x={x} keys={series.filter((s) => !s.right).map((s) => s.key)} zoom={zoom ?? (dated && data.length > 30)} recalc={recalc} height={height}>
        {(w) => {
          const lo = w.data[0]?.[x] as string, hi = w.data[w.data.length - 1]?.[x] as string;
          return (
            <ResponsiveContainer>
              <LineChart data={w.data} onClick={dated ? onDate(drill) : undefined} margin={{ top: 5, right: 16, left: 4, bottom: 14 }}>
                <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID} />
                {bands?.filter((b) => b.to >= lo && b.from <= hi).map((b) => (
                  <ReferenceArea key={b.from} yAxisId="l" x1={b.from < lo ? lo : b.from} x2={b.to > hi ? hi : b.to}
                    fill={BRAND.navy20} fillOpacity={0.45} stroke="none" />
                ))}
                <XAxis
                  dataKey={x} tick={axisTick} minTickGap={40} stroke={CHART_AXIS}
                  {...(numericX ? { type: 'number' as const, domain: ['dataMin', 'dataMax'] } : {})}
                  label={{ value: xLabel, position: 'insideBottom', offset: -10, fontSize: 10, fill: BRAND.muted }}
                />
                <YAxis yAxisId="l" tick={axisTick} width={58} stroke={CHART_AXIS} tickFormatter={yFmt}
                  domain={w.yDomain || ['auto', 'auto']} allowDataOverflow={!!w.yDomain} />
                {right.size > 0 && <YAxis yAxisId="r" orientation="right" tick={axisTick} width={54} stroke={CHART_AXIS} tickFormatter={rf} domain={rDomain || ['auto', 'auto']} />}
                <Tooltip contentStyle={CHART_TOOLTIP} formatter={(v: any, _n: any, it: any) => (right.has(it?.dataKey) ? rf(v) : yFmt(v))} />
                <Legend verticalAlign="top" wrapperStyle={{ fontSize: 10, color: BRAND.ink }} />
                {zero && !w.yDomain && <ReferenceLine yAxisId="l" y={0} stroke={BRAND.muted} />}
                {series.map((s, i) => {
                  const c = s.color || seriesColor(i);
                  return (
                    <Line
                      key={s.key} yAxisId={s.right ? 'r' : 'l'} dataKey={s.key} name={s.label} stroke={c}
                      strokeWidth={s.width || (i === 0 ? 1.8 : 1.3)}
                      strokeDasharray={s.dash ? '4 3' : undefined} dot={false}
                      connectNulls isAnimationActive={false}
                    />
                  );
                })}
              </LineChart>
            </ResponsiveContainer>
          );
        }}
      </Frame>
    </div>
  );
};

export const Bars: React.FC<{
  data: Row[];
  x: string;
  xLabel: string;
  series: Series[];
  height?: number;
  signed?: boolean;
  yFmt?: (v: any) => string;
  stacked?: boolean;
  zoom?: boolean;
}> = ({ data, x, xLabel, series, height = 240, signed = false, yFmt = cny, stacked = false, zoom }) => {
  const drill = useDrill();
  const dated = x === 'date';
  const right = series.some((s) => s.right);
  // Keep zero at the same height on both axes.
  const aligned = (rowsIn: Row[]): [[number, number], [number, number]] => {
    const span = (r: boolean) => {
      const ks = series.filter((s) => !!s.right === r).map((s) => s.key);
      let lo = 0;
      let hi = 0;
      for (const row of rowsIn) {
        const vs = ks.map((k) => Number(row[k]) || 0);
        lo = Math.min(lo, stacked ? vs.reduce((a, v) => a + Math.min(v, 0), 0) : Math.min(0, ...vs));
        hi = Math.max(hi, stacked ? vs.reduce((a, v) => a + Math.max(v, 0), 0) : Math.max(0, ...vs));
      }
      return [-lo, hi, Math.max(-lo, hi) || 1] as const;
    };
    const l = span(false);
    const r = span(true);
    const up = Math.max(l[1] / l[2], r[1] / r[2]) || 0.01;
    const dn = Math.max(l[0] / l[2], r[0] / r[2]) || 0.01;
    const dom = (v: readonly [number, number, number]): [number, number] => {
      const k = Math.max(v[0] / dn, v[1] / up) || 1;
      return [-dn * k, up * k];
    };
    return [dom(l), dom(r)];
  };
  return (
    <Frame data={data} x={x} keys={series.filter((s) => !s.right).map((s) => s.key)} zoom={zoom ?? (dated && data.length > 30)} height={height}>
      {(w) => {
        const ax = right ? aligned(w.data as Row[]) : null;
        return (
        <ResponsiveContainer>
          <BarChart data={w.data} onClick={dated ? onDate(drill) : undefined} stackOffset="sign" barCategoryGap={w.data.length > 200 ? 0 : '10%'}
            margin={{ top: 5, right: 16, left: 4, bottom: 14 }}>
            <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID} />
            <XAxis dataKey={x} tick={axisTick} stroke={CHART_AXIS} minTickGap={8}
              label={{ value: xLabel, position: 'insideBottom', offset: -10, fontSize: 10, fill: BRAND.muted }} />
            <YAxis yAxisId="l" tick={axisTick} width={58} stroke={CHART_AXIS} tickFormatter={yFmt}
              {...(w.yDomain ? { domain: w.yDomain, allowDataOverflow: true } : ax ? { domain: ax[0] } : {})} />
            {ax && <YAxis yAxisId="r" orientation="right" domain={ax[1]} tick={axisTick} width={54} stroke={CHART_AXIS} tickFormatter={yFmt} />}
            <Tooltip contentStyle={CHART_TOOLTIP} formatter={(v: any) => yFmt(v)} />
            {series.length > 1 && <Legend verticalAlign="top" wrapperStyle={{ fontSize: 10 }} />}
            {!w.yDomain && <ReferenceLine yAxisId="l" y={0} stroke={BRAND.muted} />}
            {series.map((s, i) => (
              <Bar key={s.key} yAxisId={s.right ? 'r' : 'l'} dataKey={s.key} name={s.label} fill={s.color || seriesColor(i)} isAnimationActive={false}
                stackId={stacked ? (s.right ? 'r' : 'a') : undefined}>
                {signed && (w.data as Row[]).map((r, j) => <Cell key={j} fill={(r[s.key] || 0) >= 0 ? BRAND.blue : BRAND.citicRed} />)}
              </Bar>
            ))}
          </BarChart>
        </ResponsiveContainer>
        );
      }}
    </Frame>
  );
};

export const Notice: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <div role="note" className="rounded border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] text-slate-600">{children}</div>
);

export const Tag: React.FC<{ children: React.ReactNode; strong?: boolean }> = ({ children, strong }) => (
  <span
    className="inline-block px-1.5 py-0.5 rounded text-[10px] font-bold"
    style={strong ? { background: BRAND.yellow, color: BRAND.blue } : { background: BRAND.surface, color: BRAND.muted }}
  >
    {children}
  </span>
);
