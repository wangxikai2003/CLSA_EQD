import React from 'react';
import { CalendarClock, ExternalLink } from 'lucide-react';

const DASHBOARD_SRC = '/event-driven/earnings_vrp_dashboard.html';

/**
 * Top-level Event Driven Study tab: ships the Earnings VRP (Dubinsky strip)
 * interactive board as a static artifact under public/event-driven/.
 */
const EventDrivenStudyView: React.FC = () => {
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold text-[#000066] flex items-center gap-2">
            <CalendarClock size={18} className="text-[#EAB308]" />
            Event Driven Study
          </h2>
          <p className="text-[11px] text-slate-500 max-w-3xl mt-1">
            Earnings VRP · Multi-expiry WLS strip（Dubinsky）· NDX 成分期权 · Implied vs Realized C2C ·
            事件级 EAD / αβ / R² · 历年面板
          </p>
        </div>
        <a
          href={DASHBOARD_SRC}
          target="_blank"
          rel="noreferrer"
          className="inline-flex items-center gap-1.5 text-[11px] font-bold text-[#000066] border border-slate-200 bg-white px-3 py-1.5 rounded hover:bg-slate-50"
        >
          <ExternalLink size={12} />
          新窗口打开看板
        </a>
      </div>

      <div className="bg-white border border-slate-200 rounded-lg overflow-hidden shadow-sm">
        <iframe
          title="Earnings VRP Dashboard"
          src={DASHBOARD_SRC}
          className="w-full border-0 bg-[#f6f3ee]"
          style={{ height: 'min(78vh, 1100px)', minHeight: 720 }}
        />
      </div>
    </div>
  );
};

export default EventDrivenStudyView;
