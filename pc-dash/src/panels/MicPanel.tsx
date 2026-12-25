/**
 * MicPanel — VU meter, peak hold, clipping, Listen toggle, WAV recorder.
 */

import { useEffect, useRef, useState } from 'react';
import { Mic, MicOff, Volume2, Disc3 } from 'lucide-react';
import { useRobotStore, selectAudioIn } from '../store/robotStore';
import { useAudioListener } from '../api/useAudioListener';
import StatusBadge from '../components/StatusBadge';

const VU_MIN_DB = -60;
const VU_MAX_DB = 0;

function dbToPct(db: number): number {
  return Math.max(0, Math.min(100, ((db - VU_MIN_DB) / (VU_MAX_DB - VU_MIN_DB)) * 100));
}

function vuColor(pct: number): string {
  if (pct > 85) return 'bg-red-500';
  if (pct > 65) return 'bg-amber-500';
  return 'bg-emerald-500';
}

export default function MicPanel() {
  const audio = useRobotStore(selectAudioIn);
  const {
    listening,
    volume,
    setVolume,
    toggleListen,
    recording,
    recordWav,
    waveformRef,
  } = useAudioListener();

  const status = audio?.status ?? 'disabled';
  const rmsDb = audio?.rms_db ?? -60;
  const peak = audio?.peak ?? 0;
  const clipping = audio?.clipping ?? false;

  const [peakHold, setPeakHold] = useState(0);
  const peakHoldTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const rafRef = useRef<number>(0);

  // Peak hold: update on new peak, decay after 1s
  useEffect(() => {
    if (peak > peakHold) {
      setPeakHold(peak);
      if (peakHoldTimerRef.current) clearTimeout(peakHoldTimerRef.current);
      peakHoldTimerRef.current = setTimeout(() => setPeakHold(0), 1000);
    }
  }, [peak, peakHold]);

  // Waveform canvas animation
  useEffect(() => {
    if (!listening) return;
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const draw = () => {
      const w = canvas.width;
      const h = canvas.height;
      ctx.clearRect(0, 0, w, h);

      const data = waveformRef.current;
      const midY = h / 2;
      ctx.strokeStyle = '#38bdf8';
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (let x = 0; x < w; x++) {
        const idx = Math.floor((x / w) * data.length);
        const val = data[idx] ?? 0;
        const y = midY - val * midY * 0.9;
        if (x === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.stroke();

      rafRef.current = requestAnimationFrame(draw);
    };

    rafRef.current = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(rafRef.current);
  }, [listening, waveformRef]);

  const vuPct = dbToPct(rmsDb);
  const peakHoldPct = dbToPct(20 * Math.log10(Math.max(peakHold, 1e-6)));

  return (
    <div className="bg-slate-900 border border-slate-800 rounded-lg p-3 flex flex-col gap-2 h-full">
      {/* Header */}
      <div className="flex items-center gap-2">
        {listening ? (
          <Mic size={14} className="text-emerald-400" />
        ) : (
          <MicOff size={14} className="text-slate-500" />
        )}
        <h2 className="text-sm font-semibold text-slate-300">Mic Monitor</h2>
        <StatusBadge status={status} />
        {clipping && (
          <span className="px-1.5 py-0.5 text-[10px] font-mono font-bold bg-red-600 text-white rounded">
            CLIP
          </span>
        )}
      </div>

      {/* VU Meter */}
      <div className="flex flex-col gap-1">
        <div className="flex items-center gap-2">
          <span className="text-[10px] font-mono text-slate-500 w-10 text-right">
            {rmsDb.toFixed(0)} dB
          </span>
          <div className="relative flex-1 h-3 bg-slate-800 rounded overflow-hidden">
            {/* VU fill */}
            <div
              className={`h-full rounded transition-all duration-75 ${vuColor(vuPct)}`}
              style={{ width: `${vuPct}%` }}
            />
            {/* Peak hold marker */}
            <div
              className="absolute top-0 bottom-0 w-0.5 bg-white"
              style={{ left: `${peakHoldPct}%` }}
            />
          </div>
          <span className="text-[10px] font-mono text-slate-500 w-8">
            {peak.toFixed(2)}
          </span>
        </div>
        {/* Scale */}
        <div className="flex justify-between text-[9px] font-mono text-slate-600 px-12">
          <span>-60</span>
          <span>-40</span>
          <span>-20</span>
          <span>0 dB</span>
        </div>
      </div>

      {/* Waveform canvas */}
      {listening && (
        <canvas
          ref={canvasRef}
          width={200}
          height={40}
          className="w-full h-10 bg-slate-950 rounded border border-slate-800"
        />
      )}

      {/* Controls — row 1: buttons */}
      <div className="flex items-center gap-2 mt-auto">
        <button
          onClick={toggleListen}
          disabled={status !== 'ok'}
          className={`flex items-center gap-1 px-2.5 py-1.5 text-xs font-mono rounded transition-colors ${
            listening
              ? 'bg-emerald-600 hover:bg-emerald-500 text-white'
              : 'bg-slate-800 hover:bg-slate-700 text-slate-300'
          } ${status !== 'ok' ? 'opacity-40 cursor-not-allowed' : ''}`}
        >
          {listening ? <Mic size={13} /> : <MicOff size={13} />}
          {listening ? 'Stop' : 'Listen'}
        </button>

        <button
          onClick={recordWav}
          disabled={!listening || recording}
          className={`flex items-center gap-1 px-2 py-1.5 text-xs font-mono rounded transition-colors ${
            recording
              ? 'bg-red-600 text-white animate-pulse'
              : 'bg-slate-800 hover:bg-slate-700 text-slate-300'
          } ${!listening || recording ? 'opacity-40 cursor-not-allowed' : ''}`}
        >
          <Disc3 size={13} />
          {recording ? 'Rec…' : '5s WAV'}
        </button>
      </div>

      {/* Controls — row 2: volume */}
      <div className="flex items-center gap-1.5">
        <Volume2 size={13} className="text-slate-500 shrink-0" />
        <input
          type="range"
          min={0}
          max={100}
          value={volume}
          onChange={(e) => setVolume(Number(e.target.value))}
          disabled={!listening}
          className="flex-1 min-w-0"
        />
        <span className="text-[11px] font-mono text-slate-400 w-8 shrink-0">{volume}%</span>
      </div>
    </div>
  );
}
