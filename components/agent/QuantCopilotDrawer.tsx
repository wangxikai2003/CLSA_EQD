import React, { useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { X, Sparkles, Loader2 } from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import remarkMath from 'remark-math';
import rehypeKatex from 'rehype-katex';
import {
  setCopilotDrawerOpen,
  setDraftPrompt,
  useAgentContextStore,
  useCopilotDrawerOpen,
  useDraftPrompt,
} from '../../store/agentContextStore';
import { getAgentHealth, streamAgentChat, AgentHealth } from '../../services/api_v1/agent';

type ChatTurn = { role: 'user' | 'assistant'; content: string };
type Citation = { path?: string; symbol?: string; module?: string };

const QUICK: Record<string, string[]> = {
  qis: [
    '解释当前策略信号与变量公式',
    '分析最大回撤区间的 Greeks PnL 归因',
    '当前 run 的 regime 切换含义是什么？',
  ],
  vol_surface: ['当前曲面参数口径说明', '解释 JWSVI 参数化与校准公式'],
  exotic_pricer: ['解释当前产品定价路径与关键 Greeks', '障碍/敲入敲出约定在代码里如何实现？'],
  greeks: ['解释 Greeks term structure 的计算约定'],
  correlation: ['解释隐含相关与已实现相关风险溢价定义'],
  event_driven: ['解释 earnings WLS strip 与事件研究口径'],
  vol_spread: ['解释当前 IV-RV / vol spread 图表轴与变量'],
  general: ['这个页面在量化上做什么？关键公式是什么？'],
};

const QuantCopilotDrawer: React.FC = () => {
  const open = useCopilotDrawerOpen();
  const ctx = useAgentContextStore();
  const draft = useDraftPrompt();
  const [input, setInput] = useState('');
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [status, setStatus] = useState<string>('');
  const [citations, setCitations] = useState<Citation[]>([]);
  const [streaming, setStreaming] = useState(false);
  const [health, setHealth] = useState<AgentHealth | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    getAgentHealth().then(setHealth).catch(() => setHealth(null));
  }, [open]);

  useEffect(() => {
    if (draft) {
      setInput(draft);
      setDraftPrompt(null);
    }
  }, [draft]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [turns, status, streaming]);

  const chips = useMemo(() => QUICK[ctx.moduleTag] || QUICK.general, [ctx.moduleTag]);

  if (!open) return null;

  const send = async (text: string) => {
    const q = text.trim();
    if (!q || streaming) return;
    setInput('');
    const nextTurns: ChatTurn[] = [...turns, { role: 'user', content: q }];
    setTurns(nextTurns);
    setStreaming(true);
    setStatus('连接中…');
    setCitations([]);
    let assistant = '';
    setTurns([...nextTurns, { role: 'assistant', content: '' }]);
    abortRef.current?.abort();
    const ac = new AbortController();
    abortRef.current = ac;
    try {
      await streamAgentChat(
        nextTurns.map((t) => ({ role: t.role, content: t.content })),
        ctx,
        (frame) => {
          if (frame.type === 'status') setStatus(String(frame.content || ''));
          if (frame.type === 'citation' && Array.isArray((frame as any).sources)) {
            setCitations((frame as any).sources);
          }
          if (frame.type === 'token') {
            assistant += String(frame.content || '');
            setTurns([...nextTurns, { role: 'assistant', content: assistant }]);
          }
          if (frame.type === 'done') setStatus('');
        },
        ac.signal,
      );
    } catch (e: any) {
      if (e?.name !== 'AbortError') {
        setTurns([
          ...nextTurns,
          { role: 'assistant', content: `请求失败：${e?.message || e}` },
        ]);
      }
    } finally {
      setStreaming(false);
    }
  };

  return createPortal(
    <div className="fixed inset-0 z-[90] flex justify-end bg-black/20" onClick={() => setCopilotDrawerOpen(false)}>
      <aside
        className="h-full w-full max-w-md bg-white shadow-2xl border-l border-slate-200 flex flex-col"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="px-4 py-3 border-b border-slate-200 bg-[#000066] text-white flex items-start justify-between gap-3">
          <div>
            <div className="flex items-center gap-2 font-bold text-sm">
              <Sparkles size={16} className="text-[#FFF100]" />
              Quant Copilot
            </div>
            <div className="mt-1 text-[11px] text-blue-100">
              {ctx.viewName || '—'} · {ctx.moduleTag}
              {ctx.activeRunId ? ` · run ${ctx.activeRunId.slice(0, 8)}…` : ''}
            </div>
            {health && (
              <div className="mt-1 text-[10px] text-blue-200">
                RAG {health.rag_chunks} ({health.rag_backend}) · Grok{' '}
                {(health.grok_ready ?? health.gemini_ready) ? 'ready' : 'missing XAI_API_KEY'}
              </div>
            )}
          </div>
          <button type="button" className="text-blue-100 hover:text-white" onClick={() => setCopilotDrawerOpen(false)}>
            <X size={18} />
          </button>
        </div>

        <div className="px-3 py-2 border-b border-slate-100 flex flex-wrap gap-1.5">
          {chips.map((c) => (
            <button
              key={c}
              type="button"
              className="text-[10px] px-2 py-1 rounded-full border border-slate-200 text-slate-600 hover:border-[#000066] hover:text-[#000066]"
              onClick={() => send(c)}
            >
              {c}
            </button>
          ))}
        </div>

        <div className="flex-1 overflow-y-auto px-4 py-3 space-y-3 bg-slate-50">
          {turns.length === 0 && (
            <p className="text-xs text-slate-500 leading-relaxed">
              针对当前模块提问：公式、变量口径、或回测归因。回答会引用后端源码路径，并在有 run_id 时用真实数字解释。
            </p>
          )}
          {turns.map((t, i) => (
            <div
              key={i}
              className={`rounded-lg px-3 py-2 text-sm leading-relaxed ${
                t.role === 'user' ? 'bg-[#000066] text-white ml-8' : 'bg-white border border-slate-200 mr-4'
              }`}
            >
              {t.role === 'assistant' ? (
                <div className="prose prose-sm max-w-none prose-p:my-1 prose-headings:my-2">
                  <ReactMarkdown remarkPlugins={[remarkMath]} rehypePlugins={[rehypeKatex]}>
                    {t.content || (streaming ? '…' : '')}
                  </ReactMarkdown>
                </div>
              ) : (
                t.content
              )}
            </div>
          ))}
          {citations.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {citations.map((c, i) => (
                <details key={`${c.path}-${c.symbol}-${i}`} className="text-[10px] bg-white border border-slate-200 rounded px-2 py-1">
                  <summary className="cursor-pointer text-[#000066] font-semibold">
                    {(c.symbol || 'symbol') + ' @ ' + (c.path || '?')}
                  </summary>
                  <div className="text-slate-500 mt-1">{c.module}</div>
                </details>
              ))}
            </div>
          )}
          {status && (
            <div className="flex items-center gap-2 text-[11px] text-slate-500">
              <Loader2 size={12} className="animate-spin" />
              {status}
            </div>
          )}
          <div ref={bottomRef} />
        </div>

        <form
          className="p-3 border-t border-slate-200 flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void send(input);
          }}
        >
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="问公式、变量或当前回测…"
            className="flex-1 text-sm border border-slate-200 rounded px-3 py-2 focus:outline-none focus:border-[#000066]"
          />
          <button
            type="submit"
            disabled={streaming || !input.trim()}
            className="px-3 py-2 text-xs font-bold rounded bg-[#000066] text-white disabled:opacity-40"
          >
            发送
          </button>
        </form>
      </aside>
    </div>,
    document.body,
  );
};

export default QuantCopilotDrawer;
