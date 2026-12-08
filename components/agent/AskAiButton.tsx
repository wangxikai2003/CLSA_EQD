import React from 'react';
import { Sparkles } from 'lucide-react';
import { openCopilotWithPrompt } from '../../store/agentContextStore';

type Props = {
  prompt: string;
  focus?: string;
  label?: string;
  className?: string;
  compact?: boolean;
};

const AskAiButton: React.FC<Props> = ({
  prompt,
  focus,
  label = 'Ask AI',
  className = '',
  compact = true,
}) => {
  return (
    <button
      type="button"
      title={prompt}
      onClick={(e) => {
        e.stopPropagation();
        openCopilotWithPrompt(prompt, focus);
      }}
      className={
        className ||
        `inline-flex items-center gap-1 rounded border border-slate-200 bg-white/90 text-[#000066] hover:bg-[#FFF100] hover:border-[#000066] transition ${
          compact ? 'px-1.5 py-0.5 text-[10px] font-semibold' : 'px-2.5 py-1 text-xs font-bold'
        }`
      }
    >
      <Sparkles size={compact ? 11 : 14} />
      {label}
    </button>
  );
};

export default AskAiButton;
