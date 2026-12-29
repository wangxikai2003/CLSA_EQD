import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  deleteHomExperiment, fetchHomDataRange, fetchHomOptions, fetchHomResearch, type HomResearch, fetchHomStatus, fetchHomSummary, HOM_KURTOSIS, HOM_SKEWNESS,
  listHomExperiments, runHomExperiment, submitHomBacktest, updateHomExperiment, type HomConfig, type HomExperimentMeta, type HomOptions, type HomSummary,
} from '../../../services/api_v1/homResearch';
import { BRAND, UI } from '../../../utils/brand';
import { ConfigForm, CostModeSwitch, flattenConfig } from './ConfigForm';
import { costModeOf, costModeText, hedgeText, lab, WEIGHT_LABEL } from './labels';
import { LedgerDrawer } from './Ledger';
import { MarketView } from './MarketView';
import { Overview } from './Overview';
import { ResearchContext } from './Research';
import { PnlView, type Drill } from './PnlView';
import { PositionsView } from './PositionsView';
import { RiskView } from './RiskView';
import { Card, cny, DrillContext, fmt, Notice, pct, Segments, Table, Tag, Toggles, useAsync } from './ui';
import { WeightsView } from './WeightsView';

const TABS = [
  { key: 'overview', label: 'Overview' }, { key: 'market', label: 'Market' }, { key: 'pnl', label: 'P&L' }, { key: 'positions', label: 'Positions' },
  { key: 'weights', label: 'Weights' }, { key: 'risk', label: 'Risk' }, { key: 'config', label: 'Configuration' },
  { key: 'history', label: '实验历史' },
];

const DESC: Record<string, string> = {
  [HOM_SKEWNESS]: 'Long Skewness：卖出 OTM Put 翼、买入 OTM Call 翼；Short 整体反向。默认 25Δ/15Δ 两档，两侧 Gross Vega 相等。',
  [HOM_KURTOSIS]: 'Short Kurtosis：卖出两侧尾部；Long 买入两侧尾部。默认 Short，20Δ/10Δ 尾部，可选 ATM 反向腿。',
};

const msg = (e: any) => String(e?.message || e).replace(/^\d+ [^:]+: \{"detail":"(.*)"\}$/, '$1');

function withDefaults(def: HomConfig, c: HomConfig): HomConfig {
  const out: HomConfig = JSON.parse(JSON.stringify(def));
  const merge = (a: any, b: any) => Object.keys(b || {}).forEach((k) => {
    if (!(k in a)) return;
    if (a[k] && typeof a[k] === 'object' && !Array.isArray(a[k]) && b[k] && typeof b[k] === 'object') merge(a[k], b[k]);
    else a[k] = b[k];
  });
  merge(out, c);
  return out;
}

const busy = (m?: HomExperimentMeta | null) => !!m && (m.status === 'queued' || m.status === 'running');

// Cloud Run only grants CPU while a request is open, so queued cloud jobs are driven from here.
const driving = new Set<string>();
function drive(m: HomExperimentMeta) {
  if (m.driver !== 'request' || m.status !== 'queued' || driving.has(m.id)) return;
  driving.add(m.id);
  runHomExperiment(m.id).catch(() => undefined).finally(() => driving.delete(m.id));
}

type Memo = { tab: string; cfg: HomConfig; id?: string; compare?: string[] };

const StrategyPage: React.FC<{ sid: string; options: HomOptions; memo: Record<string, Memo> }> = ({ sid, options, memo }) => {
  const def = options.defaults[sid];
  const kept = memo[sid];
  const [tab, setTab] = useState(kept?.tab || 'overview');
  const [cfg, setCfg] = useState<HomConfig>(() => kept?.cfg || withDefaults(def, def));
  const [name, setName] = useState('');
  const [save, setSave] = useState(true);
  const [summary, setSummary] = useState<HomSummary | null>(null);
  const [history, setHistory] = useState<HomExperimentMeta[]>([]);
  const [job, setJob] = useState<HomExperimentMeta | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [drill, setDrill] = useState<Drill | null>(null);
  const [drawer, setDrawer] = useState<string | null>(null);
  const [compare, setCompare] = useState<string[]>(kept?.compare || []);
  const closeDrawer = useCallback(() => setDrawer(null), []);
  const openDrawer = useCallback((d: string) => setDrawer(d), []);
  const resId = summary?.id;
  const research = useAsync<HomResearch | null>(() => (resId ? fetchHomResearch(resId) : Promise.resolve(null)), [resId]);
  const rstate = { data: research.data?.id === resId ? research.data : null, err: research.err, loading: !!resId && research.loading };
  const [range, setRange] = useState<string>('');
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);

  const refresh = useCallback(async () => {
    const r = await listHomExperiments(sid, 100);
    if (alive.current) setHistory(r.items);
    return r.items;
  }, [sid]);

  const open = useCallback(async (id: string) => {
    setLoading(true);
    setError(null);
    try {
      const s = await fetchHomSummary(id);
      if (!alive.current) return;
      setSummary(s);
      setCfg(withDefaults(def, s.config));
      setDrill(null);
      setDrawer(null);
      setCompare((c) => c.filter((x) => x !== id));
    } catch (e) {
      if (alive.current) setError(msg(e));
    } finally {
      if (alive.current) setLoading(false);
    }
  }, [def]);

  // Resume the latest experiment for this strategy.
  useEffect(() => {
    refresh().then(async (items) => {
      const running = items.find(busy);
      if (running) setJob(running);
      const done = items.find((x) => x.id === kept?.id && x.status === 'done') || items.find((x) => x.status === 'done');
      if (done) {
        await open(done.id);
        if (kept && kept.id === done.id && alive.current) setCfg(kept.cfg);
        return;
      }
      setLoading(false);
      fetchHomDataRange(def.universe).then((r) => {
        if (!alive.current) return;
        setRange(`${r.start} 至 ${r.end}`);
        setCfg((c) => (c.start_date ? c : { ...c, start_date: `${Number(r.end.slice(0, 4)) - 1}${r.end.slice(4)}`, end_date: r.end }));
      }).catch(() => undefined);
    }).catch((e) => { setError(msg(e)); setLoading(false); });

  }, [refresh, open, def]);

  useEffect(() => {
    if (!loading) memo[sid] = { tab, cfg, id: summary?.id, compare };
  }, [memo, sid, tab, cfg, summary, loading, compare]);

  useEffect(() => {
    if (!busy(job)) return;
    drive(job!);
    const t = setTimeout(async () => {
      try {
        const st = await fetchHomStatus(job!.id);
        if (!alive.current) return;
        setJob(st);
        if (st.status === 'done') {
          setJob(null);
          await refresh();
          await open(st.id);
          setTab('overview');
        } else if (st.status === 'error') {
          setError(st.error || '回测失败');
          setJob(null);
          refresh().catch(() => undefined);
        }
      } catch (e) {
        if (alive.current) { setError(msg(e)); setJob((j) => (j ? { ...j } : j)); }
      }
    }, 800);
    return () => clearTimeout(t);
  }, [job, open, refresh]);

  const run = async () => {
    setError(null);
    try {
      const mode = costModeOf(cfg);
      const auto = `${cfg.universe} ${cfg.direction} ${cfg.construction.weight_method}${mode === 'default' ? '' : ` ${costModeText(mode)}`}`;
      const st = await submitHomBacktest(sid, flattenConfig(cfg), name.trim() || auto, save);
      drive(st);
      setJob(st);
      setName('');
      refresh().catch(() => undefined);
    } catch (e) {
      setError(msg(e));
    }
  };

  const meta = history.find((h) => h.id === summary?.id);
  const toggleSave = async (h: HomExperimentMeta) => {
    try {
      await updateHomExperiment(h.id, { saved: !h.saved });
      await refresh();
    } catch (e) { setError(msg(e)); }
  };
  const rename = async (h: HomExperimentMeta) => {
    const n = window.prompt('实验名称', h.name || '');
    if (!n) return;
    await updateHomExperiment(h.id, { name: n, saved: true });
    if (summary?.id === h.id) setSummary({ ...summary, name: n });
    refresh();
  };
  const remove = async (h: HomExperimentMeta) => {
    if (!window.confirm(`删除实验 ${h.name || h.id}？`)) return;
    try {
      await deleteHomExperiment(h.id);
      setCompare((c) => c.filter((x) => x !== h.id));
      const items = await refresh();
      if (summary?.id === h.id) {
        const next = items.find((x) => x.status === 'done');
        if (next) open(next.id); else { setSummary(null); setCfg(withDefaults(def, def)); }
      }
    } catch (e) { setError(msg(e)); }
  };

  const runBar = (
    <div className="flex flex-wrap items-center gap-2">
      <input aria-label="实验名称" placeholder="实验名称（可选）" className={`${UI.input} px-2 py-1.5 text-xs w-44`} value={name} onChange={(e) => setName(e.target.value)} />
      <label className="text-xs flex items-center gap-1"><input type="checkbox" className="accent-[#000066]" checked={save} onChange={(e) => setSave(e.target.checked)} />保存实验</label>
      <button type="button" disabled={busy(job)} onClick={run} className={`${UI.btnAccent} px-4 py-1.5 text-xs disabled:opacity-50`}>
        {busy(job) ? '回测中…' : summary ? '重新回测' : '运行回测'}
      </button>
    </div>
  );

  const res = summary;
  const dirty = !!res && JSON.stringify(flattenConfig(cfg)) !== JSON.stringify(flattenConfig(withDefaults(def, res.config)));
  const edit = (f: (c: HomConfig) => void) => { const n = JSON.parse(JSON.stringify(cfg)); f(n); setCfg(n); };
  return (
    <ResearchContext.Provider value={rstate}>
    <DrillContext.Provider value={openDrawer}>
    <div className="space-y-4">
      <div className={`${UI.card} p-4 flex flex-wrap items-center justify-between gap-3`}>
        <div>
          <div className={`${UI.title} text-base`}>{res ? `${res.strategy_name} · ${res.product} · ${res.direction === 'long' ? 'Long' : 'Short'}` : options.strategies.find((s) => s.id === sid)?.name}</div>
          <p className={UI.subtitle}>{DESC[sid]}</p>
          {res && (
            <p className={`${UI.subtitle} mt-0.5`}>
              当前实验：{res.name || res.id} · {res.performance.start} 至 {res.performance.end} · {lab(WEIGHT_LABEL, res.weights.method)} · 期权乘数 {res.multipliers.option} / 期货乘数 {res.multipliers.futures} · 耗时 {fmt(res.runtime_sec, 1)}s
              {!meta?.saved && meta && ' · 未保存'}
            </p>
          )}
        </div>
        <div className="flex gap-2 items-center">
          {meta && !meta.saved && <button type="button" onClick={() => toggleSave(meta)} className={`${UI.btnPrimary} px-3 py-1.5 text-xs`}>保存当前实验</button>}
          <button type="button" onClick={() => setTab('config')} className={`${UI.btnPrimary} px-3 py-1.5 text-xs`}>修改配置</button>
          {res && tab !== 'config' && (
            <button type="button" disabled={busy(job)} onClick={run} className={`${dirty ? UI.btnAccent : UI.btnPrimary} px-3 py-1.5 text-xs disabled:opacity-50`}>
              {busy(job) ? '回测中…' : dirty ? '应用修改并回测' : '重新回测'}
            </button>
          )}
        </div>
        {res && tab !== 'config' && (
          <div className="w-full flex flex-wrap items-center gap-3 border-t border-slate-100 pt-3" data-testid="hom-quick">
            <Toggles label="Index" items={options.universes.map((u) => ({ key: u.key, label: u.label }))} value={cfg.universe} onChange={(k) => edit((c) => { c.universe = k; })} />
            <Toggles label="Side" items={options.directions.map((k) => ({ key: k, label: k === 'long' ? 'Long' : 'Short' }))} value={cfg.direction} onChange={(k) => edit((c) => { c.direction = k; })} />
            <Toggles label="Delta Hedge" items={[{ key: 'on', label: 'On' }, { key: 'off', label: 'Off' }]} value={cfg.hedge.enabled ? 'on' : 'off'} onChange={(k) => edit((c) => { c.hedge.enabled = k === 'on'; })} />
            <Toggles label="Risk" items={[{ key: 'on', label: 'On' }, { key: 'off', label: 'Off' }]} value={cfg.risk.enabled ? 'on' : 'off'} onChange={(k) => edit((c) => { c.risk.enabled = k === 'on'; })} />
            {options.cost_modes?.length ? <Toggles label="Cost" items={options.cost_modes} value={costModeOf(cfg)} onChange={(k) => edit((c) => { c.costs.mode = k; })} /> : null}
            {dirty && <button type="button" className="text-[10px] text-slate-500 underline" onClick={() => setCfg(withDefaults(def, res.config))}>撤销修改</button>}
          </div>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <Segments name="HOM Research 子页" items={TABS} value={tab} onChange={setTab} />
        {res && (
          <span data-testid="hom-cost-mode-result" className="rounded border border-[#000066] px-2.5 py-1 text-xs font-bold"
            style={costModeOf(res.config) === 'default' ? { background: BRAND.white, color: BRAND.blue } : { background: BRAND.yellow, color: BRAND.blue }}>
            当前结果成本模式：{costModeText(costModeOf(res.config))}
          </span>
        )}
        {res && <span data-testid="hom-hedge-status" className="rounded border border-[#000066] px-2.5 py-1 text-xs font-bold" style={{ color: BRAND.blue }}>{hedgeText(res.config)}</span>}
        {res && costModeOf(cfg) !== costModeOf(res.config) && (
          <span className={UI.subtitle}>已选 {costModeText(costModeOf(cfg))}，重新回测后生效</span>
        )}
      </div>

      {busy(job) && (
        <div className={`${UI.card} p-3 text-xs`} role="status">
          <div className="flex justify-between mb-1"><span>回测进行中：{job!.stage || job!.status}</span><span className="font-mono">{pct(job!.progress || 0, 0)}</span></div>
          <div className="h-1.5 bg-slate-100 rounded"><div className="h-1.5 rounded" style={{ width: `${(job!.progress || 0) * 100}%`, background: BRAND.blue }} /></div>
        </div>
      )}
      {error && <div className={`${UI.card} p-3 text-xs ${UI.neg}`} role="alert">{error}</div>}
      {res && tab !== 'config' && tab !== 'history' && rstate.data?.notices?.map((n) => <Notice key={n}>{n}</Notice>)}

      {tab === 'config' ? (
        <div className="space-y-4">
          <div className={`${UI.card} p-3 flex flex-wrap items-center justify-between gap-2 sticky top-16 z-20`}>
            <button type="button" className="text-xs text-slate-500 underline" onClick={() => setCfg({ ...withDefaults(def, def), start_date: cfg.start_date, end_date: cfg.end_date })}>恢复默认配置</button>
            {runBar}
          </div>
          <ConfigForm options={options} strategy={sid} value={cfg} onChange={setCfg} />
        </div>
      ) : tab === 'history' ? (
        <Card title="实验历史" hint={`${options.storage === 'cloud' ? '实验结果与逐日持仓保存在云端，所有访问者共享；未保存的实验 7 天后清理。' : '实验结果与逐日持仓保存在 data/hom_research.sqlite。'}点击查看；勾选“对比”叠加到净值曲线。`}
          right={compare.length && res ? <button type="button" className={`${UI.btnPrimary} px-3 py-1 text-xs`} onClick={() => setTab('overview')}>查看对比（{compare.length}）</button> : undefined}>
          <Table maxH={640} data={history.map((h) => ({ ...h, ...(h.metrics || {}), cost_mode: h.cost_mode || h.metrics?.cost_mode || 'default', meta: h }))} active={(r) => r.id === res?.id}
            onRow={(r) => { if (r.status === 'done') { open(r.id); setTab('overview'); } }} empty="尚无实验" cols={[
              { key: 'cmp', label: '对比', left: true, f: (_v, r) => (r.status === 'done' && r.id !== res?.id ? (
                <input type="checkbox" aria-label={`对比 ${r.name || r.id}`} className="accent-[#000066]" checked={compare.includes(r.id)} onClick={(e) => e.stopPropagation()}
                  onChange={() => setCompare((c) => (c.includes(r.id) ? c.filter((x) => x !== r.id) : c.length < 7 ? [...c, r.id] : c))} />
              ) : r.id === res?.id ? '主' : null) },
              { key: 'name', label: '名称', left: true, f: (v, r) => v || r.id },
              { key: 'created_at', label: '创建时间', left: true, f: (v) => String(v).replace('T', ' ') },
              { key: 'status', label: '状态', left: true, f: (v, r) => (v === 'error' ? <span className={UI.neg} title={r.error || ''}>失败</span> : v) },
              { key: 'universe', label: '标的' }, { key: 'direction', label: '方向', left: true },
              { key: 'weight_method', label: '权重', left: true, f: (v) => lab(WEIGHT_LABEL, v) },
              { key: 'cost_mode', label: '成本模式', left: true, f: (v) => <Tag strong={v !== 'default'}>{costModeText(v)}</Tag> },
              { key: 'start', label: '区间', left: true, f: (v, r) => (v ? `${v} ~ ${r.end}` : '—') },
              { key: 'total_return', label: '总收益', f: (v) => pct(v), sign: true },
              { key: 'annualized_return', label: '年化收益', f: (v) => pct(v), sign: true },
              { key: 'annualized_vol', label: '年化波动', f: (v) => pct(v) },
              { key: 'sharpe', label: 'Sharpe', f: (v) => fmt(v), sign: true },
              { key: 'calmar', label: 'Calmar', f: (v) => fmt(v) },
              { key: 'max_drawdown', label: '最大回撤', f: (v) => pct(v) },
              { key: 'total_pnl', label: '总 P&L', f: cny, sign: true },
              { key: 'theoretical_total_return', label: '理论总收益', f: (v) => pct(v) },
              { key: 'saved', label: '保存', f: (v, r) => (
                <button type="button" className="underline" onClick={(e) => { e.stopPropagation(); toggleSave(r.meta); }}>{v ? '已保存' : '保存'}</button>
              ) },
              { key: 'id', label: '操作', f: (_v, r) => (
                <span className="space-x-2">
                  <button type="button" className="underline" onClick={(e) => { e.stopPropagation(); rename(r.meta); }}>重命名</button>
                  <button type="button" className={`${UI.neg} underline`} onClick={(e) => { e.stopPropagation(); remove(r.meta); }}>删除</button>
                </span>
              ) },
            ]} />
        </Card>
      ) : loading ? (
        <div className={`${UI.card} p-8 text-center text-sm text-slate-500`}>加载中…</div>
      ) : !res ? (
        <Card title="尚无回测结果" hint={`数据范围 ${range || '加载中'}。可以直接运行默认配置，或先到 Configuration 调整。`}>
          <div className="mb-3 rounded-lg border border-[#000066] px-3 py-2"><CostModeSwitch options={options} value={cfg} onChange={setCfg} /></div>
          <div className="flex flex-wrap gap-3 items-end">
            <div>
              <label htmlFor="hom-quick-start" className="block text-[10px] text-slate-500">开始日期</label>
              <input id="hom-quick-start" type="date" className={`${UI.input} px-2 py-1 text-xs`} value={cfg.start_date || ''} onChange={(e) => setCfg({ ...cfg, start_date: e.target.value || null })} />
            </div>
            <div>
              <label htmlFor="hom-quick-end" className="block text-[10px] text-slate-500">结束日期</label>
              <input id="hom-quick-end" type="date" className={`${UI.input} px-2 py-1 text-xs`} value={cfg.end_date || ''} onChange={(e) => setCfg({ ...cfg, end_date: e.target.value || null })} />
            </div>
            {runBar}
          </div>
        </Card>
      ) : tab === 'overview' ? <Overview key={res.id} s={res} history={history} compare={compare} onCompare={setCompare} />
        : tab === 'market' ? <MarketView key={res.id} s={res} />
        : tab === 'pnl' ? <PnlView key={res.id} s={res} onDrill={(d) => { setDrill(d); setTab('positions'); }} />
          : tab === 'positions' ? <PositionsView key={`${res.id}:${JSON.stringify(drill)}`} s={res} drill={drill} />
            : tab === 'weights' ? <WeightsView key={res.id} s={res} options={options} />
              : <RiskView key={res.id} s={res} />}
      {tab !== 'config' && res?.execution && (
        <p className={UI.subtitle}>成本模式 {costModeText(costModeOf(res.config))} · 执行模式 {res.execution.mode}{res.execution.lag_days ? `，滞后 ${res.execution.lag_days} 日` : ''}。{res.execution.proxy}</p>
      )}
      {res && drawer && <LedgerDrawer s={res} date={drawer} onClose={closeDrawer} onFull={(d) => { setDrawer(null); setDrill({ date: d }); setTab('positions'); }} />}
    </div>
    </DrillContext.Provider>
    </ResearchContext.Provider>
  );
};

export default function HomResearchView() {
  const [sid, setSid] = useState(HOM_SKEWNESS);
  const memo = useRef<Record<string, Memo>>({}).current;
  const [options, setOptions] = useState<HomOptions | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    setError(null);
    fetchHomOptions().then(setOptions).catch((e) => setError(msg(e)));
  }, []);
  useEffect(load, [load]);

  return (
    <div className="space-y-4" style={{ color: BRAND.ink }}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className={`${UI.title} text-xl`}>HOM Research</h1>
          <p className={UI.subtitle}>A 股股指期权高阶矩策略研究：逐日盯市的实际期权与期货组合 P&L（扣除交易成本）。</p>
        </div>
        <Segments name="HOM Research 策略" value={sid} onChange={setSid}
          items={[{ key: HOM_SKEWNESS, label: 'Skewness' }, { key: HOM_KURTOSIS, label: 'Kurtosis' }]} />
      </div>
      <div data-testid="hom-notice" className="rounded-lg px-4 py-2 text-xs border border-[#000066]" style={{ background: BRAND.yellow, color: BRAND.blue }}>
        <Tag>估算</Tag>{' '}
        <b>成交价格为估算：</b>本地 A 股期权数据没有 bid/ask，成交价按收盘价加减代理半价差与滑点估算。
        <b className="ml-2">复制说明：</b>实际交易组合只使用可交易合约并经筛选、合并、预算缩放、风控和取整，不是完整的理论矩组合复制。
      </div>
      {error && (
        <div className={`${UI.card} p-4 text-xs`}>
          <span className={UI.neg}>无法连接 HOM Research 后端：{error}</span>
          <button type="button" onClick={load} className="ml-2 underline">重试</button>
        </div>
      )}
      {!options && !error && <div className={`${UI.card} p-8 text-center text-sm text-slate-500`}>加载中…</div>}
      {options && <StrategyPage key={sid} sid={sid} options={options} memo={memo} />}
    </div>
  );
}
