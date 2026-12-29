import React, { useMemo, useState } from 'react';
import { fetchHomCompare, listHomExperiments, type HomCompare, type HomExperimentMeta, type HomSummary, type Row } from '../../../services/api_v1/homResearch';
import { BRAND, UI } from '../../../utils/brand';
import { QIS_OVERLAY } from '../qisTheme';
import { costModeText, REGIME_LABEL } from './labels';
import { metricCols } from './Research';
import { CsvButton, fmt, Lines, pct, Table, Tag, useAsync, type Series } from './ui';

const MAX = 7;
export const expLabel = (m: { id: string; name: string | null; created_at?: string }) =>
  `${m.name || m.id}${m.created_at ? ` · ${m.created_at.slice(5, 16).replace('T', ' ')}` : ''}`;

export const ComparePicker: React.FC<{ s: HomSummary; history: HomExperimentMeta[]; value: string[]; onChange: (v: string[]) => void }> = ({ s, history, value, onChange }) => {
  const [all, setAll] = useState(false);
  const others = useAsync(() => (all ? listHomExperiments(undefined, 200) : Promise.resolve({ items: history })), [all, history]);
  const list = (others.data?.items || []).filter((m) => m.status === 'done');
  const shown = list.filter((m, i) => i < 8 || m.id === s.id || value.includes(m.id));
  const rest = list.filter((m) => !shown.includes(m));
  return (
    <div className="flex flex-wrap items-center gap-2" data-testid="hom-compare">
      <span className="text-[10px] font-bold uppercase tracking-wide text-slate-500">Compare</span>
      <div className="flex flex-wrap gap-1">
        {shown.map((m) => {
          const primary = m.id === s.id;
          const k = value.indexOf(m.id);
          const sel = k >= 0;
          return (
            <button key={m.id} type="button" disabled={primary || (!sel && value.length >= MAX)} aria-pressed={sel || primary}
              title={primary ? '当前主曲线' : `叠加净值：${expLabel(m)}`}
              onClick={() => onChange(sel ? value.filter((x) => x !== m.id) : [...value, m.id])}
              className={`px-2 py-1 text-[10px] font-bold rounded border ${sel || primary ? 'bg-[#000066] text-white border-[#000066]' : 'bg-white text-slate-600 border-slate-200 hover:bg-slate-50'} ${primary ? 'opacity-70' : ''} disabled:cursor-default`}
              style={sel ? { boxShadow: `inset 0 -2px 0 ${QIS_OVERLAY[(k + 1) % QIS_OVERLAY.length]}` } : undefined}>
              {expLabel(m)}{primary ? ' · 主' : ''}{m.strategy_id !== s.strategy_id ? ` [${m.strategy_id.split('_').pop()}]` : ''}
            </button>
          );
        })}
      </div>
      {rest.length > 0 && value.length < MAX && (
        <select aria-label="更多对比实验" className={`${UI.input} px-1 py-0.5 text-[10px]`} value="" onChange={(e) => e.target.value && onChange([...value, e.target.value])}>
          <option value="">更多实验…</option>
          {rest.map((m) => <option key={m.id} value={m.id}>{expLabel(m)}{m.strategy_id !== s.strategy_id ? ` [${m.strategy_id.split('_').pop()}]` : ''}</option>)}
        </select>
      )}
      <label className="text-[10px] text-slate-600 flex items-center gap-1"><input type="checkbox" className="accent-[#000066]" checked={all} onChange={(e) => setAll(e.target.checked)} />含另一策略</label>
      {value.length > 0 && <button type="button" className="text-[10px] underline text-slate-500" onClick={() => onChange([])}>清空</button>}
    </div>
  );
};

export function useCompare(id: string, ids: string[]) {
  const key = ids.join(',');
  return useAsync<HomCompare | null>(() => (key ? fetchHomCompare([id, ...key.split(',')]) : Promise.resolve(null)), [id, key]);
}

export const NavChart: React.FC<{ s: HomSummary; cmp: HomCompare | null; active: boolean; regime: string; regimes: Record<string, any> | null }> = ({ s, cmp, active, regime, regimes }) => {
  const [theo, setTheo] = useState(true);
  const nav0 = s.config.initial_nav;
  const overlays = active && cmp && cmp.items[0]?.id === s.id ? cmp.items.slice(1) : [];
  const data = useMemo(() => {
    const at = new Map<string, number>(s.daily.date.map((d: string, i: number) => [d, i]));
    const maps = overlays.map((o) => {
      // Later-starting overlays are anchored to the primary level entering their first session.
      const first = at.get(o.dates[0]) || 0;
      const anchor = first > 0 ? s.daily.nav[first - 1] / nav0 : 1;
      return new Map(o.dates.map((d, i) => [d, o.nav[i] * anchor]));
    });
    return s.daily.date.map((date: string, i: number) => {
      const r: Row = { date, nav: s.daily.nav[i] / nav0 };
      if (s.theoretical) r.theo = s.theoretical.daily.nav[i] / nav0;
      overlays.forEach((o, j) => { r[`compare_${j + 1}`] = maps[j].get(date) ?? null; });
      return r;
    });
  }, [s, cmp, active]); // eslint-disable-line react-hooks/exhaustive-deps
  const bands = useMemo(() => {
    const f = regimes?.[regime];
    if (!f) return [];
    const out: { from: string; to: string }[] = [];
    const ds: string[] = regimes!.dates;
    ds.forEach((d, i) => {
      if (!f[i]) return;
      // Each session spans up to the next one so single days stay visible on a category axis.
      const next = ds[Math.min(ds.length - 1, i + 1)];
      if (i > 0 && f[i - 1]) out[out.length - 1].to = next;
      else out.push({ from: d, to: next });
    });
    return out;
  }, [regimes, regime]);
  const showT = !!s.theoretical && theo && !overlays.length;
  const series: Series[] = [
    { key: 'nav', label: `${s.name || '主'} · 主`, color: BRAND.blue, width: 2 },
    ...(showT ? [{ key: 'theo', label: '理论权重组合', color: BRAND.navy40, dash: true }] : []),
    ...overlays.map((o, j) => ({ key: `compare_${j + 1}`, label: `#${j + 1} ${o.name || o.id}（${o.strategy_id === s.strategy_id ? '' : `${o.strategy_id.split('_').pop()} · `}${costModeText(o.cost_mode)}）`, color: QIS_OVERLAY[(j + 1) % QIS_OVERLAY.length], dash: true })),
  ];
  return (
    <div>
      <div className="flex flex-wrap items-center gap-3 mb-1">
        {s.theoretical && <label className="text-[10px] text-slate-600 flex items-center gap-1"><input type="checkbox" className="accent-[#000066]" checked={theo} disabled={!!overlays.length} onChange={(e) => setTheo(e.target.checked)} />理论权重组合{overlays.length ? '（对比时隐藏）' : ''}</label>}
        {regime !== 'none' && regimes && <Tag>{REGIME_LABEL[regime]} 区间着色</Tag>}
        <span className="ml-auto"><CsvButton name={`hom_nav_${s.id}.csv`} cols={['date', ...series.map((x) => x.key)]} data={data} /></span>
      </div>
      <Lines data={data} series={series} zero={false} height={320} zoom recalc="rebase" yFmt={(v) => fmt(v, 3)} bands={bands} testId="hom-nav" />
    </div>
  );
};

export const CompareTable: React.FC<{ c: HomCompare }> = ({ c }) => (
  <div className="mt-3" data-testid="hom-compare-table">
    <p className={`${UI.subtitle} mb-1`}>对比实验裁剪到主实验区间 {c.align_start} → {c.align_end}，指标只按重叠区间计算。晚于主实验开始的曲线在图上接在主曲线前一日的净值上。</p>
    <Table data={c.items.map((it, i) => ({ ...it.metrics, who: i === 0 ? `${it.name || it.id} · 主` : `#${i} ${it.name || it.id}`, mode: it.cost_mode, corr: it.corr, coverage: it.coverage }))}
      cols={[
        { key: 'who', label: '实验', left: true },
        { key: 'mode', label: '成本模式', left: true, f: (v) => <Tag strong={v !== 'default'}>{costModeText(v)}</Tag> },
        ...metricCols.filter((m) => ['total_return', 'ann_return', 'ann_vol', 'sharpe', 'mdd', 'calmar', 'pnl', 'n_days'].includes(m.key)),
        { key: 'coverage', label: '覆盖', f: (v) => pct(v, 0) },
        { key: 'corr', label: '与主相关', f: (v) => fmt(v) },
      ]} />
  </div>
);
