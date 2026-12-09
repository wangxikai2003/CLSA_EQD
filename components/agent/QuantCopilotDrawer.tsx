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
import {
  appendAgentSessionMessages,
  clearStoredSessionId,
  createAgentSession,
  fetchAgentSessionMessages,
  getAgentHealth,
  loadStoredSessionId,
  storeSessionId,
  streamAgentChat,
  AgentHealth,
} from '../../services/api_v1/agent';

type ChatTurn = { role: 'user' | 'assistant'; content: string };
type Citation = { path?: string; symbol?: string; module?: string };
type Lang = 'zh' | 'en';

const LANG_LS = 'clsa_copilot_lang';

const UI = {
  zh: {
    title: 'Quant Copilot',
    send: '发送',
    clear: '新会话',
    placeholder: '问公式、变量或当前回测…',
    empty:
      '针对当前模块提问：公式、变量口径或回测归因。每问独立最多 6 轮工具调用。回答会引用后端源码；有 run_id 时用真实数字解释。',
    connecting: '连接中…',
    persistOn: '聊天已写入 Cloud SQL',
    persistOff: '未连接库 · 仅内存会话',
    toolBudget: '每问工具上限 6 轮',
  },
  en: {
    title: 'Quant Copilot',
    send: 'Send',
    clear: 'New chat',
    placeholder: 'Ask about formulas, conventions, or this backtest…',
    empty:
      'Ask about this module: formulas, field conventions, or backtest attribution. Each question gets up to 6 tool rounds. Answers cite backend paths; with a run_id they use real numbers.',
    connecting: 'Connecting…',
    persistOn: 'Chats saved to Cloud SQL',
    persistOff: 'DB offline · in-memory only',
    toolBudget: '6 tool rounds / question',
  },
} as const;

const QUICK: Record<string, { zh: string[]; en: string[] }> = {
  qis: {
    zh: [
      '解释当前策略信号与变量公式',
      '分析最大回撤区间的 Greeks PnL 归因',
      '当前 run 的 regime 切换含义是什么？',
    ],
    en: [
      'Explain the current strategy signal and variable formulas',
      'Attribute Greeks PnL over the max-drawdown window',
      'What do regime switches mean for this run?',
    ],
  },
  vol_surface: {
    zh: ['当前曲面参数口径说明', '解释 JWSVI 参数化与校准公式'],
    en: ['Explain current surface parameter conventions', 'Explain JWSVI parameterization and calibration'],
  },
  exotic_pricer: {
    zh: ['解释当前产品定价路径与关键 Greeks', '障碍/敲入敲出约定在代码里如何实现？'],
    en: [
      'Explain this product’s pricing path and key Greeks',
      'How are barrier / KI–KO conventions implemented in code?',
    ],
  },
  greeks: {
    zh: ['解释 Greeks term structure 的计算约定'],
    en: ['Explain Greeks term-structure calculation conventions'],
  },
  correlation: {
    zh: ['解释隐含相关与已实现相关风险溢价定义'],
    en: ['Explain implied vs realized correlation risk premium'],
  },
  event_driven: {
    zh: ['解释 earnings WLS strip 与事件研究口径', '如何解读当前选中事件的 BgVol 与 IE？'],
    en: [
      'Explain earnings WLS strip and event-study conventions',
      'How should I read BgVol and IE for the selected event?',
    ],
  },
  vol_spread: {
    zh: ['解释当前 IV-RV / vol spread 图表轴与变量'],
    en: ['Explain the IV–RV / vol-spread chart axes and variables'],
  },
  general: {
    zh: ['这个页面在量化上做什么？关键公式是什么？'],
    en: ['What does this page do quantitatively, and what are the key formulas?'],
  },
};

function loadLang(): Lang {
  try {
    const v = localStorage.getItem(LANG_LS);
    if (v === 'en' || v === 'zh') return v;
  } catch {
    /* ignore */
  }
  return 'zh';
}

const QuantCopilotDrawer: React.FC = () => {
  const open = useCopilotDrawerOpen();
  const ctx = useAgentContextStore();
  const draft = useDraftPrompt();
  const [lang, setLang] = useState<Lang>(loadLang);
  const [input, setInput] = useState('');
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [status, setStatus] = useState<string>('');
  const [citations, setCitations] = useState<Citation[]>([]);
  const [streaming, setStreaming] = useState(false);
  const [health, setHealth] = useState<AgentHealth | null>(null);
  const [sessionId, setSessionId] = useState<string | null>(loadStoredSessionId());
  const [persistOk, setPersistOk] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const hydratedRef = useRef(false);

  const copy = UI[lang];
  const chips = useMemo(() => {
    const pack = QUICK[ctx.moduleTag] || QUICK.general;
    return pack[lang];
  }, [ctx.moduleTag, lang]);

  useEffect(() => {
    try {
      localStorage.setItem(LANG_LS, lang);
    } catch {
      /* ignore */
    }
  }, [lang]);

  useEffect(() => {
    if (!open) return;
    getAgentHealth()
      .then((h) => {
        setHealth(h);
        setPersistOk(!!h.chat_persistence);
      })
      .catch(() => setHealth(null));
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

  // Hydrate from Cloud SQL once per mount when a stored session exists
  useEffect(() => {
    if (!open || hydratedRef.current) return;
    hydratedRef.current = true;
    const sid = loadStoredSessionId();
    if (!sid) return;
    const ac = new AbortController();
    fetchAgentSessionMessages(sid, ac.signal)
      .then((msgs) => {
        const restored: ChatTurn[] = msgs
          .filter((m) => m.role === 'user' || m.role === 'assistant')
          .map((m) => ({ role: m.role as 'user' | 'assistant', content: m.content }));
        if (restored.length) {
          setTurns(restored);
          setSessionId(sid);
          setPersistOk(true);
        }
      })
      .catch(() => {
        clearStoredSessionId();
        setSessionId(null);
      });
    return () => ac.abort();
  }, [open]);

  if (!open) return null;

  const ensureSession = async (): Promise<string | null> => {
    if (sessionId) return sessionId;
    try {
      const sid = await createAgentSession({
        module_tag: ctx.moduleTag,
        view_name: ctx.viewName,
        title: `${ctx.moduleTag || 'general'} · ${new Date().toISOString().slice(0, 16)}`,
      });
      storeSessionId(sid);
      setSessionId(sid);
      setPersistOk(true);
      return sid;
    } catch {
      setPersistOk(false);
      return null;
    }
  };

  const persistTurn = async (
    sid: string | null,
    userText: string,
    assistantText: string,
    cites: Citation[],
  ) => {
    if (!sid) return;
    try {
      await appendAgentSessionMessages(sid, [
        { role: 'user', content: userText, ui_context: ctx },
        { role: 'assistant', content: assistantText, citations: cites },
      ]);
      setPersistOk(true);
    } catch {
      setPersistOk(false);
    }
  };

  const startNewChat = () => {
    clearStoredSessionId();
    setSessionId(null);
    setTurns([]);
    setCitations([]);
    setStatus('');
    hydratedRef.current = true;
  };

  const send = async (text: string) => {
    const q = text.trim();
    if (!q || streaming) return;
    setInput('');
    const nextTurns: ChatTurn[] = [...turns, { role: 'user', content: q }];
    setTurns(nextTurns);
    setStreaming(true);
    setStatus(copy.connecting);
    setCitations([]);
    let assistant = '';
    let localCites: Citation[] = [];
    setTurns([...nextTurns, { role: 'assistant', content: '' }]);
    abortRef.current?.abort();
    const ac = new AbortController();
    abortRef.current = ac;
    const sid = await ensureSession();
    try {
      // Each send = one question; server resets the 6-round tool budget on this request.
      await streamAgentChat(
        nextTurns.map((t) => ({ role: t.role, content: t.content })),
        ctx,
        (frame) => {
          if (frame.type === 'status') setStatus(String(frame.content || ''));
          if (frame.type === 'citation' && Array.isArray((frame as any).sources)) {
            localCites = (frame as any).sources;
            setCitations(localCites);
          }
          if (frame.type === 'token') {
            assistant += String(frame.content || '');
            setTurns([...nextTurns, { role: 'assistant', content: assistant }]);
          }
          if (frame.type === 'done') setStatus('');
        },
        ac.signal,
        sid,
      );
      await persistTurn(sid, q, assistant, localCites);
    } catch (e: any) {
      if (e?.name !== 'AbortError') {
        setTurns([
          ...nextTurns,
          { role: 'assistant', content: `请求失败 / Request failed：${e?.message || e}` },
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
          <div className="min-w-0">
            <div className="flex items-center gap-2 font-bold text-sm">
              <Sparkles size={16} className="text-[#FFF100]" />
              {copy.title}
            </div>
            <div className="mt-1 text-[11px] text-blue-100 truncate">
              {ctx.viewName || '—'} · {ctx.moduleTag}
              {ctx.activeRunId ? ` · run ${ctx.activeRunId.slice(0, 8)}…` : ''}
            </div>
            {health && (
              <div className="mt-1 text-[10px] text-blue-200">
                RAG {health.rag_chunks} ({health.rag_backend}) · Grok{' '}
                {(health.grok_ready ?? health.gemini_ready) ? 'ready' : 'missing XAI_API_KEY'} ·{' '}
                {copy.toolBudget}
              </div>
            )}
            <div className="mt-1 text-[10px] text-blue-200/90">
              {persistOk ? copy.persistOn : copy.persistOff}
              {sessionId ? ` · ${sessionId.slice(0, 8)}…` : ''}
            </div>
          </div>
          <div className="flex flex-col items-end gap-1.5 shrink-0">
            <div className="flex rounded border border-blue-300/40 overflow-hidden text-[10px] font-bold">
              <button
                type="button"
                className={`px-2 py-0.5 ${lang === 'zh' ? 'bg-[#FFF100] text-[#000066]' : 'text-blue-100'}`}
                onClick={() => setLang('zh')}
              >
                中文
              </button>
              <button
                type="button"
                className={`px-2 py-0.5 ${lang === 'en' ? 'bg-[#FFF100] text-[#000066]' : 'text-blue-100'}`}
                onClick={() => setLang('en')}
              >
                EN
              </button>
            </div>
            <button
              type="button"
              className="text-[10px] text-blue-100 hover:text-white underline"
              onClick={startNewChat}
            >
              {copy.clear}
            </button>
            <button type="button" className="text-blue-100 hover:text-white" onClick={() => setCopilotDrawerOpen(false)}>
              <X size={18} />
            </button>
          </div>
        </div>

        <div className="px-3 py-2 border-b border-slate-100 flex flex-wrap gap-1.5">
          {chips.map((c) => (
            <button
              key={c}
              type="button"
              className="text-[10px] px-2 py-1 rounded border border-slate-200 text-slate-600 hover:border-[#000066] hover:text-[#000066] text-left"
              onClick={() => send(c)}
            >
              {c}
            </button>
          ))}
        </div>

        <div className="flex-1 overflow-y-auto px-4 py-3 space-y-3 bg-slate-50">
          {turns.length === 0 && (
            <p className="text-xs text-slate-500 leading-relaxed">{copy.empty}</p>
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
            placeholder={copy.placeholder}
            className="flex-1 text-sm border border-slate-200 rounded px-3 py-2 focus:outline-none focus:border-[#000066]"
          />
          <button
            type="submit"
            disabled={streaming || !input.trim()}
            className="px-3 py-2 text-xs font-bold rounded bg-[#000066] text-white disabled:opacity-40"
          >
            {copy.send}
          </button>
        </form>
      </aside>
    </div>,
    document.body,
  );
};

export default QuantCopilotDrawer;
