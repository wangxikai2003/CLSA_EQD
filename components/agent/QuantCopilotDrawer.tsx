import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { X, Sparkles, Loader2, History, RefreshCw, PanelLeftClose, PanelLeft } from 'lucide-react';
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
  AgentHealth,
  AgentSessionSummary,
  appendAgentSessionMessages,
  clearStoredSessionId,
  createAgentSession,
  DEFAULT_WORKSPACE_KEY,
  fetchAgentSessionMessages,
  getAgentHealth,
  listAgentSessions,
  loadAuthorLabel,
  loadStoredSessionId,
  loadWorkspaceKey,
  storeAuthorLabel,
  storeSessionId,
  storeWorkspaceKey,
  streamAgentChat,
} from '../../services/api_v1/agent';

type ChatTurn = { role: 'user' | 'assistant'; content: string };
type Citation = { path?: string; symbol?: string; module?: string };
type Lang = 'zh' | 'en';

const LANG_LS = 'clsa_copilot_lang';
const HISTORY_OPEN_LS = 'clsa_copilot_history_open';

const UI = {
  zh: {
    title: 'Quant Copilot',
    send: '发送',
    clear: '新会话',
    placeholder: '问公式、变量或当前回测…',
    empty:
      '针对当前模块提问：公式、变量口径或回测归因。每问独立最多 6 轮工具调用。回答会引用后端源码；有 run_id 时用真实数字解释。',
    connecting: '连接中…',
    persistOn: '已写入共享工作区',
    persistOff: '未连接库 · 仅内存会话',
    toolBudget: '每问工具上限 6 轮',
    history: '历史',
    historyTitle: '共享历史',
    historyHint: '同工作区密钥下，跨设备 / 跨人可见',
    workspace: '工作区',
    author: '显示名',
    authorPh: '你的名字（他人可见）',
    refresh: '刷新',
    openId: '打开会话 ID',
    openIdPh: '粘贴 session UUID…',
    open: '打开',
    emptyHistory: '尚无共享会话。发一条消息后会出现在这里。',
    mine: '我',
    msgs: '条',
    copyId: '复制 ID',
    shared: '团队共享',
  },
  en: {
    title: 'Quant Copilot',
    send: 'Send',
    clear: 'New chat',
    placeholder: 'Ask about formulas, conventions, or this backtest…',
    empty:
      'Ask about this module: formulas, field conventions, or backtest attribution. Each question gets up to 6 tool rounds. Answers cite backend paths; with a run_id they use real numbers.',
    connecting: 'Connecting…',
    persistOn: 'Saved to shared workspace',
    persistOff: 'DB offline · in-memory only',
    toolBudget: '6 tool rounds / question',
    history: 'History',
    historyTitle: 'Shared history',
    historyHint: 'Same workspace key → visible across devices & people',
    workspace: 'Workspace',
    author: 'Display name',
    authorPh: 'Your name (visible to others)',
    refresh: 'Refresh',
    openId: 'Open session ID',
    openIdPh: 'Paste session UUID…',
    open: 'Open',
    emptyHistory: 'No shared sessions yet. Send a message to create one.',
    mine: 'me',
    msgs: 'msgs',
    copyId: 'Copy ID',
    shared: 'Team shared',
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

function loadHistoryOpen(): boolean {
  try {
    return localStorage.getItem(HISTORY_OPEN_LS) !== '0';
  } catch {
    return true;
  }
}

function fmtWhen(iso: string | null | undefined, lang: Lang): string {
  if (!iso) return '';
  try {
    const d = new Date(iso);
    return d.toLocaleString(lang === 'zh' ? 'zh-CN' : 'en-US', {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });
  } catch {
    return iso.slice(0, 16);
  }
}

function sessionLabel(s: AgentSessionSummary): string {
  const t = (s.title || '').trim();
  if (t && !t.startsWith('general ·') && !t.includes('T')) return t;
  const first = (s.first_user_message || '').trim();
  if (first) return first.length > 48 ? `${first.slice(0, 48)}…` : first;
  if (t) return t;
  return s.session_id.slice(0, 8);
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
  const [historyOpen, setHistoryOpen] = useState(loadHistoryOpen);
  const [workspaceKey, setWorkspaceKey] = useState(loadWorkspaceKey);
  const [authorLabel, setAuthorLabel] = useState(loadAuthorLabel);
  const [sessions, setSessions] = useState<AgentSessionSummary[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [openIdDraft, setOpenIdDraft] = useState('');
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
    try {
      localStorage.setItem(HISTORY_OPEN_LS, historyOpen ? '1' : '0');
    } catch {
      /* ignore */
    }
  }, [historyOpen]);

  const refreshSessions = useCallback(
    async (signal?: AbortSignal) => {
      if (!persistOk && health && !health.chat_persistence) return;
      setHistoryLoading(true);
      try {
        const res = await listAgentSessions({ workspace_key: workspaceKey, limit: 50, signal });
        setSessions(res.sessions);
        setPersistOk(true);
      } catch {
        /* keep prior list */
      } finally {
        setHistoryLoading(false);
      }
    },
    [workspaceKey, persistOk, health],
  );

  useEffect(() => {
    if (!open) return;
    getAgentHealth()
      .then((h) => {
        setHealth(h);
        setPersistOk(!!h.chat_persistence);
        if (h.default_workspace_key && workspaceKey === DEFAULT_WORKSPACE_KEY) {
          /* keep local override */
        }
      })
      .catch(() => setHealth(null));
  }, [open, workspaceKey]);

  useEffect(() => {
    if (!open || !historyOpen) return;
    const ac = new AbortController();
    void refreshSessions(ac.signal);
    return () => ac.abort();
  }, [open, historyOpen, workspaceKey, refreshSessions]);

  useEffect(() => {
    if (draft) {
      setInput(draft);
      setDraftPrompt(null);
    }
  }, [draft]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [turns, status, streaming]);

  const loadSession = useCallback(async (sid: string) => {
    const id = sid.trim();
    if (!id) return;
    setStatus(copy.connecting);
    try {
      const msgs = await fetchAgentSessionMessages(id);
      const restored: ChatTurn[] = msgs
        .filter((m) => m.role === 'user' || m.role === 'assistant')
        .map((m) => ({ role: m.role as 'user' | 'assistant', content: m.content }));
      storeSessionId(id);
      setSessionId(id);
      setTurns(restored);
      setCitations([]);
      setPersistOk(true);
      setStatus('');
      setOpenIdDraft('');
    } catch (e: any) {
      setStatus(`Load failed: ${e?.message || e}`);
    }
  }, [copy.connecting]);

  // Hydrate from Cloud SQL once when drawer first opens
  useEffect(() => {
    if (!open || hydratedRef.current) return;
    hydratedRef.current = true;
    const sid = loadStoredSessionId();
    if (!sid) return;
    void loadSession(sid);
  }, [open, loadSession]);

  if (!open) return null;

  const ensureSession = async (): Promise<string | null> => {
    if (sessionId) return sessionId;
    try {
      const sid = await createAgentSession({
        module_tag: ctx.moduleTag,
        view_name: ctx.viewName,
        title: `${ctx.moduleTag || 'general'} · ${new Date().toISOString().slice(0, 16)}`,
        workspace_key: workspaceKey,
        author_label: authorLabel,
      });
      storeSessionId(sid);
      setSessionId(sid);
      setPersistOk(true);
      void refreshSessions();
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
      void refreshSessions();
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

  const applyWorkspace = (v: string) => {
    const k = (v || DEFAULT_WORKSPACE_KEY).trim().slice(0, 64) || DEFAULT_WORKSPACE_KEY;
    setWorkspaceKey(k);
    storeWorkspaceKey(k);
  };

  const applyAuthor = (v: string) => {
    const a = v.trim().slice(0, 80);
    setAuthorLabel(a);
    storeAuthorLabel(a);
  };

  return createPortal(
    <div className="fixed inset-0 z-[90] flex justify-end bg-black/20" onClick={() => setCopilotDrawerOpen(false)}>
      <aside
        className={`h-full bg-white shadow-2xl border-l border-slate-200 flex ${
          historyOpen ? 'w-full max-w-3xl' : 'w-full max-w-md'
        }`}
        onClick={(e) => e.stopPropagation()}
      >
        {historyOpen && (
          <div className="w-[220px] shrink-0 border-r border-slate-200 bg-slate-50 flex flex-col">
            <div className="px-3 py-2 border-b border-slate-200">
              <div className="flex items-center justify-between gap-1">
                <div className="text-[11px] font-bold text-[#000066] flex items-center gap-1">
                  <History size={12} /> {copy.historyTitle}
                </div>
                <button
                  type="button"
                  className="text-slate-400 hover:text-[#000066]"
                  title={copy.refresh}
                  onClick={() => void refreshSessions()}
                >
                  <RefreshCw size={12} className={historyLoading ? 'animate-spin' : ''} />
                </button>
              </div>
              <p className="mt-1 text-[9px] text-slate-500 leading-snug">{copy.historyHint}</p>
              <label className="mt-2 block text-[9px] font-bold uppercase tracking-wide text-slate-400">
                {copy.workspace}
              </label>
              <input
                value={workspaceKey}
                onChange={(e) => setWorkspaceKey(e.target.value)}
                onBlur={(e) => applyWorkspace(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') applyWorkspace(workspaceKey);
                }}
                className="mt-0.5 w-full text-[10px] font-mono border border-slate-200 rounded px-1.5 py-1 bg-white"
              />
              <label className="mt-2 block text-[9px] font-bold uppercase tracking-wide text-slate-400">
                {copy.author}
              </label>
              <input
                value={authorLabel}
                onChange={(e) => setAuthorLabel(e.target.value)}
                onBlur={(e) => applyAuthor(e.target.value)}
                placeholder={copy.authorPh}
                className="mt-0.5 w-full text-[10px] border border-slate-200 rounded px-1.5 py-1 bg-white"
              />
            </div>

            <div className="flex-1 overflow-y-auto">
              {sessions.length === 0 && (
                <p className="px-3 py-3 text-[10px] text-slate-500 leading-relaxed">{copy.emptyHistory}</p>
              )}
              {sessions.map((s) => {
                const active = s.session_id === sessionId;
                return (
                  <button
                    key={s.session_id}
                    type="button"
                    onClick={() => void loadSession(s.session_id)}
                    className={`w-full text-left px-3 py-2 border-b border-slate-100 hover:bg-white ${
                      active ? 'bg-white border-l-2 border-l-[#000066]' : ''
                    }`}
                  >
                    <div className="text-[11px] text-[#000066] font-semibold leading-snug line-clamp-2">
                      {sessionLabel(s)}
                    </div>
                    <div className="mt-0.5 text-[9px] text-slate-500 flex flex-wrap gap-x-1.5">
                      <span>{s.author_label || '—'}</span>
                      <span>·</span>
                      <span>{s.module_tag || 'general'}</span>
                      <span>·</span>
                      <span>
                        {s.message_count ?? 0} {copy.msgs}
                      </span>
                    </div>
                    <div className="text-[9px] text-slate-400">{fmtWhen(s.updated_at, lang)}</div>
                  </button>
                );
              })}
            </div>

            <div className="p-2 border-t border-slate-200 space-y-1">
              <div className="text-[9px] font-bold uppercase tracking-wide text-slate-400">{copy.openId}</div>
              <div className="flex gap-1">
                <input
                  value={openIdDraft}
                  onChange={(e) => setOpenIdDraft(e.target.value)}
                  placeholder={copy.openIdPh}
                  className="flex-1 min-w-0 text-[10px] font-mono border border-slate-200 rounded px-1.5 py-1"
                />
                <button
                  type="button"
                  className="shrink-0 text-[10px] px-2 py-1 rounded bg-[#000066] text-white font-bold"
                  onClick={() => void loadSession(openIdDraft)}
                >
                  {copy.open}
                </button>
              </div>
            </div>
          </div>
        )}

        <div className="flex-1 min-w-0 flex flex-col">
          <div className="px-4 py-3 border-b border-slate-200 bg-[#000066] text-white flex items-start justify-between gap-3">
            <div className="min-w-0">
              <div className="flex items-center gap-2 font-bold text-sm">
                <button
                  type="button"
                  className="text-blue-100 hover:text-white"
                  title={copy.history}
                  onClick={() => setHistoryOpen((v) => !v)}
                >
                  {historyOpen ? <PanelLeftClose size={16} /> : <PanelLeft size={16} />}
                </button>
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
                {` · ${copy.shared} · ${workspaceKey}`}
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
              {sessionId && (
                <button
                  type="button"
                  className="text-[10px] text-blue-100 hover:text-white underline"
                  onClick={() => {
                    void navigator.clipboard?.writeText(sessionId);
                  }}
                >
                  {copy.copyId}
                </button>
              )}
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
        </div>
      </aside>
    </div>,
    document.body,
  );
};

export default QuantCopilotDrawer;
