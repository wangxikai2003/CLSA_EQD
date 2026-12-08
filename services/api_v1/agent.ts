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
  gemini_ready?: boolean; // legacy alias
  provider?: string;
  rag_chunks: number;
  rag_backend: string;
  agent_model?: string;
};

export async function getAgentHealth(signal?: AbortSignal): Promise<AgentHealth> {
  const res = await fetch(`${API_BASE}/api/v1/agent/health`, { signal });
  if (!res.ok) throw new Error(`${res.status} /api/v1/agent/health`);
  return res.json();
}

export async function streamAgentChat(
  messages: Array<{ role: string; content: string }>,
  uiContext: AgentUiContext,
  onFrame: (frame: AgentSseFrame) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(`${API_BASE}/api/v1/agent/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify({
      messages,
      ui_context: toApiUiContext(uiContext),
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
