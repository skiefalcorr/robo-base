/**
 * LogAndActionsPanel — bottom collapsible drawer with two tabs:
 *   Tab 1: Event Log (timestamped scrollable feed)
 *   Tab 2: Action Tester (auto-generated form from manifest)
 */

import { useEffect, useRef, useState } from 'react';
import { Terminal, FlaskConical, ChevronDown, ChevronUp, Trash2, Play } from 'lucide-react';
import { useRobotStore } from '../store/robotStore';
import { postAction } from '../api/rest';
import type { LogLevel } from '../types/protocol';

const LOG_COLORS: Record<LogLevel, string> = {
  MANUAL: 'text-sky-400',
  LLM: 'text-violet-400',
  SYS: 'text-slate-400',
  ERR: 'text-red-400',
};

function formatTime(ts: number): string {
  const d = new Date(ts);
  return d.toLocaleTimeString('en-GB', {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
    fractionalSecondDigits: 3,
  });
}

export default function LogAndActionsPanel() {
  const [collapsed, setCollapsed] = useState(false);
  const [activeTab, setActiveTab] = useState<'log' | 'actions'>('log');
  const log = useRobotStore((s) => s.log);
  const clearLog = useRobotStore((s) => s.clearLog);
  const pushLog = useRobotStore((s) => s.pushLog);
  const manifest = useRobotStore((s) => s.manifest);
  const host = useRobotStore((s) => s.host);

  const logScrollRef = useRef<HTMLDivElement>(null);

  // Auto-scroll log to bottom when new entries arrive
  useEffect(() => {
    if (logScrollRef.current) {
      logScrollRef.current.scrollTop = logScrollRef.current.scrollHeight;
    }
  }, [log]);

  // --- Action Tester state ---
  const [selectedController, setSelectedController] = useState('');
  const [selectedAction, setSelectedAction] = useState('');
  const [actionParams, setActionParams] = useState<Record<string, string>>({});
  const [actionSource, setActionSource] = useState<'manual' | 'llm'>('manual');
  const [actionResult, setActionResult] = useState<string | null>(null);

  const controllers = manifest?.controllers ?? [];
  const currentController = controllers.find((c) => c.name === selectedController);
  const currentAction = currentController?.actions.find((a) => a.name === selectedAction);
  const paramDefs = currentAction?.parameters.properties ?? {};

  const handleActionSubmit = async () => {
    if (!selectedController || !selectedAction) return;
    const params: Record<string, unknown> = {};
    for (const [key, value] of Object.entries(actionParams)) {
      const def = paramDefs[key];
      if (def?.type === 'number') params[key] = Number(value);
      else if (def?.type === 'integer') params[key] = parseInt(value, 10);
      else if (def?.type === 'boolean') params[key] = value === 'true';
      else params[key] = value;
    }
    try {
      const resp = await postAction(host, selectedController, selectedAction, {
        source: actionSource,
        params,
      });
      setActionResult(JSON.stringify(resp, null, 2));
      pushLog(actionSource === 'manual' ? 'MANUAL' : 'LLM', `${selectedController}.${selectedAction} → ok`);
    } catch (err) {
      const msg = (err as Error).message;
      setActionResult(`ERROR: ${msg}`);
      pushLog('ERR', `${selectedController}.${selectedAction} → ${msg}`);
    }
  };

  return (
    <div className="bg-slate-900 border border-slate-800 rounded-lg overflow-hidden">
      {/* Header */}
      <div className="flex items-center gap-2 px-3 py-1.5 border-b border-slate-800">
        <button
          onClick={() => setCollapsed(!collapsed)}
          className="flex items-center gap-1 text-xs font-mono text-slate-400 hover:text-slate-200"
        >
          {collapsed ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
        </button>

        {/* Tabs */}
        <div className="flex gap-1">
          <button
            onClick={() => setActiveTab('log')}
            className={`flex items-center gap-1 px-2 py-0.5 text-xs font-mono rounded ${
              activeTab === 'log'
                ? 'bg-sky-600 text-white'
                : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800'
            }`}
          >
            <Terminal size={12} />
            Event Log
          </button>
          <button
            onClick={() => setActiveTab('actions')}
            className={`flex items-center gap-1 px-2 py-0.5 text-xs font-mono rounded ${
              activeTab === 'actions'
                ? 'bg-sky-600 text-white'
                : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800'
            }`}
          >
            <FlaskConical size={12} />
            Action Tester
          </button>
        </div>

        <div className="flex-1" />

        {activeTab === 'log' && (
          <button
            onClick={clearLog}
            className="flex items-center gap-1 px-2 py-0.5 text-xs font-mono text-slate-500 hover:text-red-400"
          >
            <Trash2 size={12} />
            Clear
          </button>
        )}
      </div>

      {!collapsed && (
        <div className="h-36 overflow-hidden">
          {activeTab === 'log' ? (
            /* --- Event Log --- */
            <div
              ref={logScrollRef}
              className="h-full overflow-y-auto px-3 py-1 font-mono text-[11px] leading-relaxed"
            >
              {log.length === 0 ? (
                <div className="text-slate-600">No events yet.</div>
              ) : (
                log.map((entry) => (
                  <div key={entry.id} className="flex gap-2">
                    <span className="text-slate-600 shrink-0">{formatTime(entry.ts)}</span>
                    <span className={`shrink-0 font-bold ${LOG_COLORS[entry.level]}`}>
                      [{entry.level}]
                    </span>
                    <span className="text-slate-300 break-all">{entry.message}</span>
                  </div>
                ))
              )}
            </div>
          ) : (
            /* --- Action Tester --- */
            <div className="h-full overflow-y-auto px-3 py-2 flex gap-4">
              <div className="flex flex-col gap-2 w-64 shrink-0">
                {/* Controller select */}
                <select
                  value={selectedController}
                  onChange={(e) => {
                    setSelectedController(e.target.value);
                    setSelectedAction('');
                    setActionParams({});
                  }}
                  className="px-2 py-1 text-xs font-mono bg-slate-800 border border-slate-700 rounded text-slate-200"
                >
                  <option value="">Select controller…</option>
                  {controllers.map((c) => (
                    <option key={c.name} value={c.name}>
                      {c.name}
                    </option>
                  ))}
                </select>

                {/* Action select */}
                <select
                  value={selectedAction}
                  onChange={(e) => {
                    setSelectedAction(e.target.value);
                    setActionParams({});
                  }}
                  disabled={!selectedController}
                  className="px-2 py-1 text-xs font-mono bg-slate-800 border border-slate-700 rounded text-slate-200 disabled:opacity-40"
                >
                  <option value="">Select action…</option>
                  {currentController?.actions.map((a) => (
                    <option key={a.name} value={a.name}>
                      {a.name}
                    </option>
                  ))}
                </select>

                {/* Source toggle */}
                <div className="flex gap-1">
                  {(['manual', 'llm'] as const).map((src) => (
                    <button
                      key={src}
                      onClick={() => setActionSource(src)}
                      className={`px-2 py-0.5 text-xs font-mono rounded ${
                        actionSource === src
                          ? src === 'manual'
                            ? 'bg-sky-600 text-white'
                            : 'bg-violet-600 text-white'
                          : 'bg-slate-800 text-slate-400 hover:text-slate-200'
                      }`}
                    >
                      {src}
                    </button>
                  ))}
                </div>

                {/* Params */}
                {Object.entries(paramDefs).map(([key, def]) => (
                  <div key={key} className="flex items-center gap-2">
                    <label className="text-[11px] font-mono text-slate-400 w-20 truncate">
                      {key}
                    </label>
                    {def.enum ? (
                      <select
                        value={actionParams[key] ?? ''}
                        onChange={(e) =>
                          setActionParams((p) => ({ ...p, [key]: e.target.value }))
                        }
                        className="flex-1 px-1.5 py-0.5 text-xs font-mono bg-slate-800 border border-slate-700 rounded text-slate-200"
                      >
                        <option value="">—</option>
                        {def.enum.map((v) => (
                          <option key={v} value={v}>
                            {v}
                          </option>
                        ))}
                      </select>
                    ) : def.type === 'boolean' ? (
                      <select
                        value={actionParams[key] ?? ''}
                        onChange={(e) =>
                          setActionParams((p) => ({ ...p, [key]: e.target.value }))
                        }
                        className="flex-1 px-1.5 py-0.5 text-xs font-mono bg-slate-800 border border-slate-700 rounded text-slate-200"
                      >
                        <option value="">—</option>
                        <option value="true">true</option>
                        <option value="false">false</option>
                      </select>
                    ) : (
                      <input
                        type={def.type === 'number' || def.type === 'integer' ? 'number' : 'text'}
                        value={actionParams[key] ?? ''}
                        onChange={(e) =>
                          setActionParams((p) => ({ ...p, [key]: e.target.value }))
                        }
                        placeholder={def.default !== undefined ? String(def.default) : ''}
                        className="flex-1 px-1.5 py-0.5 text-xs font-mono bg-slate-800 border border-slate-700 rounded text-slate-200"
                      />
                    )}
                  </div>
                ))}

                {/* Submit */}
                <button
                  onClick={handleActionSubmit}
                  disabled={!selectedController || !selectedAction}
                  className="flex items-center justify-center gap-1 px-3 py-1.5 text-xs font-mono bg-sky-600 hover:bg-sky-500 disabled:opacity-40 disabled:cursor-not-allowed text-white rounded transition-colors"
                >
                  <Play size={12} />
                  Execute
                </button>
              </div>

              {/* Result */}
              <div className="flex-1 min-w-0">
                {actionResult ? (
                  <pre className="text-[11px] font-mono text-slate-300 bg-slate-950 border border-slate-800 rounded p-2 overflow-auto h-full whitespace-pre-wrap">
                    {actionResult}
                  </pre>
                ) : (
                  <div className="text-slate-600 text-xs font-mono">
                    Select a controller and action, fill in parameters, then Execute.
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
