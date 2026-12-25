/**
 * TopBar — sticky header with host input, connection status,
 * authority switch, and E-STOP button.
 */

import { useState } from 'react';
import { OctagonX, Wifi, WifiOff, RefreshCw, AlertTriangle } from 'lucide-react';
import { useRobotStore, selectAuthority, selectEstop } from '../store/robotStore';
import { postAuthority, postEstop } from '../api/rest';
import type { Authority, ConnectionState } from '../types/protocol';

const CONNECTION_STYLES: Record<ConnectionState, { icon: React.ReactNode; text: string; color: string }> = {
  disconnected: {
    icon: <WifiOff size={14} />,
    text: 'Disconnected',
    color: 'text-slate-400',
  },
  connecting: {
    icon: <RefreshCw size={14} className="animate-spin" />,
    text: 'Connecting…',
    color: 'text-amber-400',
  },
  connected: {
    icon: <Wifi size={14} />,
    text: 'Connected',
    color: 'text-emerald-400',
  },
  reconnecting: {
    icon: <RefreshCw size={14} className="animate-spin" />,
    text: 'Reconnecting…',
    color: 'text-amber-400',
  },
  stale: {
    icon: <AlertTriangle size={14} />,
    text: 'Stale',
    color: 'text-red-400',
  },
};

const AUTHORITY_OPTIONS: { value: Authority; label: string }[] = [
  { value: 'manual', label: 'Manual' },
  { value: 'llm', label: 'LLM' },
  { value: 'locked', label: 'Locked' },
];

export default function TopBar() {
  const host = useRobotStore((s) => s.host);
  const setHost = useRobotStore((s) => s.setHost);
  const connection = useRobotStore((s) => s.connection);
  const pingMs = useRobotStore((s) => s.pingMs);
  const authority = useRobotStore(selectAuthority);
  const estop = useRobotStore(selectEstop);
  const pushLog = useRobotStore((s) => s.pushLog);

  const [hostInput, setHostInput] = useState(host);

  const connStyle = CONNECTION_STYLES[connection];

  const handleHostChange = () => {
    if (hostInput.trim() && hostInput !== host) {
      setHost(hostInput.trim());
      pushLog('SYS', `Host changed to ${hostInput.trim()}`);
    }
  };

  const handleAuthorityChange = async (mode: Authority) => {
    try {
      await postAuthority(host, mode);
      pushLog('SYS', `Authority → ${mode}`);
    } catch (err) {
      pushLog('ERR', `Authority change failed: ${(err as Error).message}`);
    }
  };

  const handleEstop = async () => {
    try {
      await postEstop(host, 'manual');
      pushLog('ERR', 'E-STOP triggered');
    } catch (err) {
      pushLog('ERR', `E-STOP failed: ${(err as Error).message}`);
    }
  };

  const handleUnlock = async () => {
    try {
      await postAuthority(host, 'manual');
      pushLog('SYS', 'Unlocked → Manual');
    } catch (err) {
      pushLog('ERR', `Unlock failed: ${(err as Error).message}`);
    }
  };

  return (
    <header className="sticky top-0 z-50 flex items-center gap-4 px-4 py-2 bg-slate-900 border-b border-slate-800">
      {/* Host input */}
      <div className="flex items-center gap-2">
        <label className="text-xs text-slate-400 font-mono">Host:</label>
        <input
          type="text"
          value={hostInput}
          onChange={(e) => setHostInput(e.target.value)}
          onBlur={handleHostChange}
          onKeyDown={(e) => e.key === 'Enter' && handleHostChange()}
          className="w-40 px-2 py-1 text-xs font-mono bg-slate-800 border border-slate-700 rounded text-slate-200 focus:border-sky-500 focus:outline-none"
        />
      </div>

      {/* Connection badge */}
      <div className={`flex items-center gap-1.5 text-xs font-mono ${connStyle.color}`}>
        {connStyle.icon}
        {connStyle.text}
        {pingMs !== null && connection === 'connected' && (
          <span className="text-slate-500">{pingMs} ms</span>
        )}
      </div>

      <div className="flex-1" />

      {/* Authority switch */}
      <div className="flex items-center gap-1 bg-slate-800 rounded-lg p-0.5">
        {AUTHORITY_OPTIONS.map((opt) => (
          <button
            key={opt.value}
            onClick={() => handleAuthorityChange(opt.value)}
            disabled={estop && opt.value !== 'manual'}
            className={`
              px-3 py-1 text-xs font-mono rounded-md transition-colors
              ${authority === opt.value
                ? opt.value === 'llm'
                  ? 'bg-violet-600 text-white'
                  : opt.value === 'locked'
                    ? 'bg-red-600 text-white'
                    : 'bg-sky-600 text-white'
                : 'text-slate-400 hover:text-slate-200 hover:bg-slate-700'
              }
              ${estop && opt.value !== 'manual' ? 'opacity-40 cursor-not-allowed' : ''}
            `}
          >
            {opt.label}
          </button>
        ))}
      </div>

      {/* E-STOP */}
      {estop ? (
        <button
          onClick={handleUnlock}
          className="flex items-center gap-1.5 px-3 py-1.5 text-xs font-mono font-bold bg-emerald-600 hover:bg-emerald-500 text-white rounded-lg transition-colors"
        >
          Unlock → Manual
        </button>
      ) : (
        <button
          onClick={handleEstop}
          className="flex items-center gap-1.5 px-3 py-1.5 text-xs font-mono font-bold bg-red-600 hover:bg-red-500 text-white rounded-lg transition-colors"
        >
          <OctagonX size={14} />
          E-STOP (SPACE)
        </button>
      )}
    </header>
  );
}
