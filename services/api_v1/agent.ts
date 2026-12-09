import { API_BASE } from './http';
import { AgentUiContext, toApiUiContext } from '../../store/agentContextStore';

export type AgentSseFrame =
  | { type: 'status'; content: string }
  | { type: 'citation'; sources: Array<{ path?: string; symbol?: string; module?: string }> }
  | { type: 'token'; content: string }
  | { type: 'done' }
  | { type: string; [k: string]: unknown };

export type AgentHealth = {
  ok: boolean;
  grok_ready?: boolean;
  gemini_ready?: boolean;
  provider?: string;
  rag_chunks: number;
  rag_backend: string;
  agent_model?: string;
  max_tool_rounds_per_question?: number;
  chat_persistence?: boolean;
  default_workspace_key?: string;
  chat_sharing?: string;
};

export type AgentStoredMessage = {
  message_id?: string;
  role: string;
  content: string;
  ui_context?: unknown;
  citations?: unknown;
  created_at?: string | null;
};

export type AgentSessionSummary = {
  session_id: string;
  workspace_key?: string;
  client_key?: string | null;
  author_label?: string | null;
  module_tag?: string | null;
  view_name?: string | null;
  title?: string | null;
  message_count?: number;
  first_user_message?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
};

const CLIENT_KEY_LS = 'clsa_copilot_client_key';
const SESSION_LS = 'clsa_copilot_session_id';
const WORKSPACE_LS = 'clsa_copilot_workspace_key';
const AUTHOR_LS = 'clsa_copilot_author_label';
export const DEFAULT_WORKSPACE_KEY = 'clsa-eqd';

export function getOrCreateClientKey(): string {
  try {
    let k = localStorage.getItem(CLIENT_KEY_LS);
    if (!k) {
      k = crypto.randomUUID();
      localStorage.setItem(CLIENT_KEY_LS, k);
    }
    return k;
  } catch {
    return crypto.randomUUID();
  }
}

export function loadWorkspaceKey(): string {
  try {
    const v = localStorage.getItem(WORKSPACE_LS);
    if (v && v.trim()) return v.trim().slice(0, 64);
  } catch {
    /* ignore */
  }
  return DEFAULT_WORKSPACE_KEY;
}

export function storeWorkspaceKey(key: string) {
  try {
    localStorage.setItem(WORKSPACE_LS, (key || DEFAULT_WORKSPACE_KEY).trim().slice(0, 64));
  } catch {
    /* ignore */
  }
}

export function loadAuthorLabel(): string {
  try {
    return localStorage.getItem(AUTHOR_LS) || '';
  } catch {
    return '';
  }
}

export function storeAuthorLabel(label: string) {
  try {
    localStorage.setItem(AUTHOR_LS, (label || '').trim().slice(0, 80));
  } catch {
    /* ignore */
  }
}

export function loadStoredSessionId(): string | null {
  try {
    return localStorage.getItem(SESSION_LS);
  } catch {
    return null;
  }
}

export function storeSessionId(id: string) {
  try {
    localStorage.setItem(SESSION_LS, id);
  } catch {
    /* ignore */
  }
}

export function clearStoredSessionId() {
  try {
    localStorage.removeItem(SESSION_LS);
  } catch {
    /* ignore */
  }
}

export async function getAgentHealth(signal?: AbortSignal): Promise<AgentHealth> {
  const res = await fetch(`${API_BASE}/api/v1/agent/health`, { signal });
  if (!res.ok) throw new Error(`${res.status} /api/v1/agent/health`);
  return res.json();
}

export async function listAgentSessions(opts?: {
  workspace_key?: string;
  limit?: number;
  signal?: AbortSignal;
}): Promise<{ workspace_key: string; sessions: AgentSessionSummary[] }> {
  const wk = opts?.workspace_key || loadWorkspaceKey();
  const qs = new URLSearchParams({
    workspace_key: wk,
    limit: String(opts?.limit ?? 50),
  });
  const res = await fetch(`${API_BASE}/api/v1/agent/sessions?${qs}`, { signal: opts?.signal });
  if (!res.ok) throw new Error(`${res.status} list sessions`);
  const body = await res.json();
  return {
    workspace_key: String(body.workspace_key || wk),
    sessions: Array.isArray(body.sessions) ? body.sessions : [],
  };
}

export async function createAgentSession(opts: {
  module_tag?: string;
  view_name?: string;
  title?: string;
  workspace_key?: string;
  author_label?: string;
  signal?: AbortSignal;
}): Promise<string> {
  const res = await fetch(`${API_BASE}/api/v1/agent/sessions`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      client_key: getOrCreateClientKey(),
      workspace_key: opts.workspace_key || loadWorkspaceKey(),
      author_label: (opts.author_label ?? loadAuthorLabel()) || undefined,
      module_tag: opts.module_tag,
      view_name: opts.view_name,
      title: opts.title,
    }),
    signal: opts.signal,
  });
  if (!res.ok) throw new Error(`${res.status} create session`);
  const body = await res.json();
  return String(body.session_id);
}

export async function fetchAgentSessionMessages(
  sessionId: string,
  signal?: AbortSignal,
): Promise<AgentStoredMessage[]> {
  const res = await fetch(
    `${API_BASE}/api/v1/agent/sessions/${encodeURIComponent(sessionId)}/messages`,
    { signal },
  );
  if (!res.ok) throw new Error(`${res.status} load messages`);
  const body = await res.json();
  return Array.isArray(body.messages) ? body.messages : [];
}

export async function appendAgentSessionMessages(
  sessionId: string,
  messages: Array<{
    role: string;
    content: string;
    ui_context?: unknown;
    citations?: unknown;
  }>,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(
    `${API_BASE}/api/v1/agent/sessions/${encodeURIComponent(sessionId)}/messages`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ messages }),
      signal,
    },
  );
  if (!res.ok) throw new Error(`${res.status} append messages`);
}

export async function streamAgentChat(
  messages: Array<{ role: string; content: string }>,
  uiContext: AgentUiContext,
  onFrame: (frame: AgentSseFrame) => void,
  signal?: AbortSignal,
  sessionId?: string | null,
): Promise<void> {
  const res = await fetch(`${API_BASE}/api/v1/agent/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify({
      messages,
      ui_context: toApiUiContext(uiContext),
      session_id: sessionId || undefined,
    }),
    signal,
  });
  if (!res.ok || !res.body) {
    const text = await res.text().catch(() => '');
    throw new Error(`${res.status} /api/v1/agent/chat: ${text}`);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = '';
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let idx: number;
    while ((idx = buf.indexOf('\n\n')) >= 0) {
      const raw = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      const line = raw
        .split('\n')
        .map((l) => l.trim())
        .find((l) => l.startsWith('data:'));
      if (!line) continue;
      const payload = line.replace(/^data:\s*/, '');
      try {
        onFrame(JSON.parse(payload) as AgentSseFrame);
      } catch {
        // ignore malformed
      }
    }
  }
}
