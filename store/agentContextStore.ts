/**
 * Lightweight UI context for Quant Copilot (<3KB serialized snapshot).
 * useSyncExternalStore-friendly; no zustand dependency.
 */
import { useSyncExternalStore } from 'react';

export type AgentModuleTag =
  | 'qis'
  | 'exotic_pricer'
  | 'vol_surface'
  | 'greeks'
  | 'correlation'
  | 'event_driven'
  | 'vol_spread'
  | 'general';

export interface AgentUiContext {
  viewName: string;
  moduleTag: AgentModuleTag;
  activeParams: Record<string, string | number | boolean | null>;
  activeRunId: string | null;
  kpiSummary: Record<string, string | number | boolean | null>;
  focusTarget: string | null;
}

type Listener = () => void;

const EMPTY: AgentUiContext = {
  viewName: '',
  moduleTag: 'general',
  activeParams: {},
  activeRunId: null,
  kpiSummary: {},
  focusTarget: null,
};

let state: AgentUiContext = { ...EMPTY, activeParams: {}, kpiSummary: {} };
let drawerOpen = false;
let draftPrompt: string | null = null;

const listeners = new Set<Listener>();
const drawerListeners = new Set<Listener>();

function emit() {
  listeners.forEach((l) => l());
}

function emitDrawer() {
  drawerListeners.forEach((l) => l());
}

function trimSnapshot(next: AgentUiContext): AgentUiContext {
  const slim: AgentUiContext = {
    viewName: String(next.viewName || '').slice(0, 80),
    moduleTag: next.moduleTag || 'general',
    activeParams: {},
    activeRunId: next.activeRunId ? String(next.activeRunId).slice(0, 64) : null,
    kpiSummary: {},
    focusTarget: next.focusTarget ? String(next.focusTarget).slice(0, 160) : null,
  };
  for (const [k, v] of Object.entries(next.activeParams || {})) {
    if (Object.keys(slim.activeParams).length >= 24) break;
    if (v == null || typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean') {
      slim.activeParams[k] = typeof v === 'string' ? v.slice(0, 80) : v;
    }
  }
  for (const [k, v] of Object.entries(next.kpiSummary || {})) {
    if (Object.keys(slim.kpiSummary).length >= 24) break;
    if (v == null || typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean') {
      slim.kpiSummary[k] = typeof v === 'string' ? v.slice(0, 80) : v;
    }
  }
  const size = JSON.stringify(slim).length;
  if (size > 3000) {
    slim.kpiSummary = {};
    slim.activeParams = Object.fromEntries(Object.entries(slim.activeParams).slice(0, 8));
  }
  return slim;
}

export function getAgentContext(): AgentUiContext {
  return state;
}

export function setAgentContext(partial: Partial<AgentUiContext>) {
  state = trimSnapshot({ ...state, ...partial, activeParams: { ...state.activeParams, ...(partial.activeParams || {}) }, kpiSummary: { ...state.kpiSummary, ...(partial.kpiSummary || {}) } });
  emit();
}

export function replaceAgentContext(next: AgentUiContext) {
  state = trimSnapshot(next);
  emit();
}

export function subscribeAgentContext(listener: Listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useAgentContextStore(): AgentUiContext {
  return useSyncExternalStore(subscribeAgentContext, getAgentContext, getAgentContext);
}

export function getCopilotDrawerOpen() {
  return drawerOpen;
}

export function setCopilotDrawerOpen(open: boolean) {
  drawerOpen = open;
  emitDrawer();
}

export function subscribeCopilotDrawer(listener: Listener) {
  drawerListeners.add(listener);
  return () => drawerListeners.delete(listener);
}

export function useCopilotDrawerOpen(): boolean {
  return useSyncExternalStore(subscribeCopilotDrawer, getCopilotDrawerOpen, getCopilotDrawerOpen);
}

export function getDraftPrompt() {
  return draftPrompt;
}

export function setDraftPrompt(prompt: string | null) {
  draftPrompt = prompt;
  emitDrawer();
}

export function useDraftPrompt(): string | null {
  return useSyncExternalStore(subscribeCopilotDrawer, getDraftPrompt, getDraftPrompt);
}

export function openCopilotWithPrompt(prompt: string, focus?: string) {
  if (focus) setAgentContext({ focusTarget: focus });
  setDraftPrompt(prompt);
  setCopilotDrawerOpen(true);
}

export function toApiUiContext(ctx: AgentUiContext) {
  return {
    view_name: ctx.viewName,
    module_tag: ctx.moduleTag,
    active_params: ctx.activeParams,
    active_run_id: ctx.activeRunId,
    kpi_summary: ctx.kpiSummary,
    focus_target: ctx.focusTarget,
  };
}
