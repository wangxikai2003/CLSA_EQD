import { useEffect } from 'react';
import {
  AgentModuleTag,
  AgentUiContext,
  replaceAgentContext,
} from '../store/agentContextStore';

/** Push a slim UI snapshot whenever the active view's key fields change. */
export function useSyncAgentContext(snapshot: AgentUiContext) {
  const {
    viewName,
    moduleTag,
    activeRunId,
    focusTarget,
    activeParams,
    kpiSummary,
  } = snapshot;

  useEffect(() => {
    replaceAgentContext({
      viewName,
      moduleTag: moduleTag as AgentModuleTag,
      activeRunId,
      focusTarget,
      activeParams: { ...activeParams },
      kpiSummary: { ...kpiSummary },
    });
  }, [
    viewName,
    moduleTag,
    activeRunId,
    focusTarget,
    // stringify small objects for stable deps
    JSON.stringify(activeParams),
    JSON.stringify(kpiSummary),
  ]);
}
