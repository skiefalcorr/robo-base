/**
 * ServoPanel — dynamic STS3215 servo cards from manifest.
 * Zero hardcoded servo names — iterates manifest.modules.servo_bus.servos.
 */

import { useEffect, useRef, useState } from 'react';
import { Cog, Power } from 'lucide-react';
import { useRobotStore, selectServoBus, selectEstop, selectAuthority } from '../store/robotStore';
import StatusBadge from '../components/StatusBadge';
import type { ServoConfig, ServoTelemetry } from '../types/protocol';

interface ServoPanelProps {
  sendPose: (panDeg: number, tiltDeg: number, speed?: number) => void;
  sendTorque: (servo: string, enabled: boolean) => void;
}

function tempColor(tempC: number): string {
  if (tempC < 55) return 'text-emerald-400';
  if (tempC < 65) return 'text-amber-400';
  return 'text-red-400';
}

function tempBg(tempC: number): string {
  if (tempC < 55) return 'bg-emerald-500/20 border-emerald-500/40';
  if (tempC < 65) return 'bg-amber-500/20 border-amber-500/40';
  return 'bg-red-500/20 border-red-500/40';
}

export default function ServoPanel({ sendPose, sendTorque }: ServoPanelProps) {
  const manifest = useRobotStore((s) => s.manifest);
  const servoBus = useRobotStore(selectServoBus);
  const estop = useRobotStore(selectEstop);
  const authority = useRobotStore(selectAuthority);

  const controlsDisabled = estop || authority === 'locked';
  const servosCfg: Record<string, ServoConfig> = manifest?.modules.servo_bus.servos ?? {};
  const servoNames = Object.keys(servosCfg);

  const [speed, setSpeed] = useState(600);

  // Local slider state per servo — updates immediately on drag, syncs from telemetry when idle
  const [localDeg, setLocalDeg] = useState<Record<string, number>>({});
  const draggingRef = useRef<Record<string, boolean>>({});

  // Sync localDeg from telemetry when not dragging
  useEffect(() => {
    const servos = servoBus?.servos;
    if (!servos) return;
    setLocalDeg((prev) => {
      const next = { ...prev };
      for (const name of servoNames) {
        if (!draggingRef.current[name]) {
          const tel = servos[name];
          if (tel) next[name] = tel.deg;
        }
      }
      return next;
    });
  }, [servoBus, servoNames]);

  const busStatus = servoBus?.status ?? 'disabled';

  if (servoNames.length === 0) {
    return (
      <div className="bg-slate-900 border border-slate-800 rounded-lg p-3">
        <div className="flex items-center gap-2">
          <Cog size={14} className="text-sky-400" />
          <h2 className="text-sm font-semibold text-slate-300">Servos</h2>
          <StatusBadge status={busStatus} />
        </div>
        <div className="text-slate-600 text-sm mt-2">No servo configuration in manifest.</div>
      </div>
    );
  }

  return (
    <div className="bg-slate-900 border border-slate-800 rounded-lg p-3 flex flex-col gap-3">
      {/* Header */}
      <div className="flex items-center gap-2">
        <Cog size={14} className="text-sky-400" />
        <h2 className="text-sm font-semibold text-slate-300">Servos</h2>
        <StatusBadge status={busStatus} />
        <div className="flex-1" />
        {/* Shared speed slider */}
        <div className="flex items-center gap-2">
          <span className="text-[10px] font-mono text-slate-500">Speed</span>
          <input
            type="range"
            min={100}
            max={1023}
            value={speed}
            onChange={(e) => setSpeed(Number(e.target.value))}
            disabled={controlsDisabled}
            className="w-20"
          />
          <span className="text-[11px] font-mono text-slate-400 w-8">{speed}</span>
        </div>
      </div>

      {/* Servo cards */}
      {servoNames.map((name) => {
        const cfg = servosCfg[name];
        const tel: ServoTelemetry | undefined = servoBus?.servos?.[name];
        const targetDeg = tel?.target_deg ?? 0;
        const loadPct = tel?.load_pct ?? 0;
        const voltageV = tel?.voltage_v ?? 0;
        const tempC = tel?.temp_c ?? 0;
        const torque = tel?.torque ?? true;
        const sliderDeg = localDeg[name] ?? tel?.deg ?? 0;

        return (
          <div key={name} className="bg-slate-950 border border-slate-800 rounded-lg p-2.5 flex flex-col gap-2">
            {/* Name + ID + Torque toggle */}
            <div className="flex items-center gap-2">
              <span className="text-xs font-mono font-semibold text-slate-200 uppercase">{name}</span>
              <span className="text-[10px] font-mono text-slate-500">ID {cfg.id}</span>
              <div className="flex-1" />
              <button
                onClick={() => sendTorque(name, !torque)}
                disabled={controlsDisabled}
                className={`flex items-center gap-1 px-2 py-0.5 text-[10px] font-mono rounded transition-colors ${
                  torque
                    ? 'bg-emerald-600/20 text-emerald-400 border border-emerald-500/40'
                    : 'bg-red-600/20 text-red-400 border border-red-500/40'
                } ${controlsDisabled ? 'opacity-40 cursor-not-allowed' : 'hover:brightness-125'}`}
              >
                <Power size={11} />
                {torque ? 'ON' : 'OFF'}
              </button>
            </div>

            {/* Angle slider */}
            <div className="flex items-center gap-2">
              <input
                type="range"
                min={cfg.min_deg}
                max={cfg.max_deg}
                step={0.5}
                value={sliderDeg}
                onChange={(e) => {
                  const newDeg = Number(e.target.value);
                  setLocalDeg((prev) => ({ ...prev, [name]: newDeg }));
                  if (name === 'pan') {
                    const tiltDeg = servoBus?.servos?.tilt?.deg ?? 0;
                    sendPose(newDeg, tiltDeg, speed);
                  } else if (name === 'tilt') {
                    const panDeg = servoBus?.servos?.pan?.deg ?? 0;
                    sendPose(panDeg, newDeg, speed);
                  }
                }}
                onPointerDown={() => { draggingRef.current[name] = true; }}
                onPointerUp={() => { draggingRef.current[name] = false; }}
                onPointerLeave={() => { draggingRef.current[name] = false; }}
                disabled={controlsDisabled}
                className="flex-1"
              />
              <span className="text-[11px] font-mono text-slate-300 w-20 text-right">
                {sliderDeg.toFixed(1)}° → {targetDeg.toFixed(1)}°
              </span>
            </div>

            {/* Readouts */}
            <div className="flex items-center gap-3 text-[11px] font-mono">
              {/* Voltage */}
              <span className="text-slate-400">
                <span className="text-slate-500">V:</span> {voltageV.toFixed(1)}
              </span>
              {/* Load bar */}
              <div className="flex items-center gap-1 flex-1">
                <span className="text-slate-500">Load:</span>
                <div className="flex-1 h-1.5 bg-slate-800 rounded overflow-hidden">
                  <div
                    className={`h-full rounded transition-all ${
                      loadPct > 80 ? 'bg-red-500' : loadPct > 50 ? 'bg-amber-500' : 'bg-emerald-500'
                    }`}
                    style={{ width: `${Math.min(100, loadPct)}%` }}
                  />
                </div>
                <span className="text-slate-400 w-8">{loadPct.toFixed(0)}%</span>
              </div>
              {/* Temperature badge */}
              <span className={`px-1.5 py-0.5 rounded border text-[10px] ${tempBg(tempC)} ${tempColor(tempC)}`}>
                {tempC}°C
              </span>
            </div>
          </div>
        );
      })}
    </div>
  );
}
