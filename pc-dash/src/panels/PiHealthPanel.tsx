/**
 * PiHealthPanel — CPU, RAM, SoC temp, Wi-Fi RSSI, uptime + sparklines.
 */

import { Cpu, MemoryStick, Thermometer, Wifi, Clock } from 'lucide-react';
import { useRobotStore, selectSystemStats } from '../store/robotStore';
import Sparkline from '../components/Sparkline';
import StatusBadge from '../components/StatusBadge';

function formatUptime(seconds: number): string {
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m ${s}s`;
  return `${s}s`;
}

function rssiColor(dbm: number): string {
  if (dbm >= -50) return 'text-emerald-400';
  if (dbm >= -70) return 'text-amber-400';
  return 'text-red-400';
}

export default function PiHealthPanel() {
  const stats = useRobotStore(selectSystemStats);
  const history = useRobotStore((s) => s.history);

  const status = stats?.status ?? 'disabled';
  const cpuPct = stats?.cpu_pct ?? 0;
  const ramPct = stats?.ram_pct ?? 0;
  const socTemp = stats?.soc_temp_c ?? 0;
  const rssi = stats?.wifi_rssi_dbm ?? 0;
  const uptime = stats?.uptime_s ?? 0;

  const cpuHistory = history.map((h) => h.cpu_pct);
  const tempHistory = history.map((h) => h.soc_temp_c);

  return (
    <div className="bg-slate-900 border border-slate-800 rounded-lg p-3 flex flex-col gap-2 h-full">
      <div className="flex items-center gap-2">
        <Cpu size={14} className="text-sky-400" />
        <h2 className="text-sm font-semibold text-slate-300">Pi Health</h2>
        <StatusBadge status={status} />
      </div>

      {status === 'ok' ? (
        <>
          {/* Readouts grid */}
          <div className="grid grid-cols-2 gap-x-3 gap-y-1.5 text-[11px] font-mono">
            <div className="flex items-center gap-1.5 whitespace-nowrap">
              <Cpu size={11} className="text-slate-500 shrink-0" />
              <span className="text-slate-500">CPU</span>
              <span className={cpuPct > 80 ? 'text-red-400' : cpuPct > 50 ? 'text-amber-400' : 'text-emerald-400'}>
                {cpuPct.toFixed(1)}%
              </span>
            </div>
            <div className="flex items-center gap-1.5 whitespace-nowrap">
              <MemoryStick size={11} className="text-slate-500 shrink-0" />
              <span className="text-slate-500">RAM</span>
              <span className={ramPct > 80 ? 'text-red-400' : ramPct > 50 ? 'text-amber-400' : 'text-emerald-400'}>
                {ramPct.toFixed(1)}%
              </span>
            </div>
            <div className="flex items-center gap-1.5 whitespace-nowrap">
              <Thermometer size={11} className="text-slate-500 shrink-0" />
              <span className="text-slate-500">SoC</span>
              <span className={socTemp > 70 ? 'text-red-400' : socTemp > 55 ? 'text-amber-400' : 'text-emerald-400'}>
                {socTemp.toFixed(1)}°C
              </span>
            </div>
            <div className="flex items-center gap-1.5 whitespace-nowrap">
              <Wifi size={11} className="text-slate-500 shrink-0" />
              <span className="text-slate-500">WiFi</span>
              <span className={rssiColor(rssi)}>{rssi} dBm</span>
            </div>
            <div className="flex items-center gap-1.5 col-span-2 whitespace-nowrap">
              <Clock size={11} className="text-slate-500 shrink-0" />
              <span className="text-slate-500">Uptime</span>
              <span className="text-slate-300">{formatUptime(uptime)}</span>
            </div>
          </div>

          {/* Sparklines — stacked vertically, each in its own row */}
          <div className="flex flex-col gap-1.5 mt-1">
            <div className="flex items-center gap-2">
              <span className="text-[10px] font-mono text-slate-500 w-8 shrink-0">CPU</span>
              <Sparkline data={cpuHistory} width={140} height={24} color="#38bdf8" min={0} max={100} />
            </div>
            <div className="flex items-center gap-2">
              <span className="text-[10px] font-mono text-slate-500 w-8 shrink-0">SoC</span>
              <Sparkline data={tempHistory} width={140} height={24} color="#f97316" min={0} max={100} />
            </div>
          </div>
        </>
      ) : (
        <div className="text-slate-600 text-sm">
          {status === 'error' && stats?.error ? stats.error : 'System stats unavailable'}
        </div>
      )}
    </div>
  );
}
