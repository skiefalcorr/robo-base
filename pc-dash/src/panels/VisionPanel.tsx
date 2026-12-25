/**
 * VisionPanel — MJPEG stream + HUD + 2D aim pad + WASD jog + Center/Sweep.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { Camera, Crosshair, RotateCcw, Move, Video, VideoOff } from 'lucide-react';
import { useRobotStore, selectCamera, selectServoBus, selectEstop, selectAuthority } from '../store/robotStore';
import { streamUrl, snapshotUrl, postAction } from '../api/rest';
import StatusBadge from '../components/StatusBadge';

interface VisionPanelProps {
  sendPose: (panDeg: number, tiltDeg: number, speed?: number) => void;
  flushPose: () => void;
}

export default function VisionPanel({ sendPose, flushPose }: VisionPanelProps) {
  const host = useRobotStore((s) => s.host);
  const manifest = useRobotStore((s) => s.manifest);
  const camera = useRobotStore(selectCamera);
  const estop = useRobotStore(selectEstop);
  const authority = useRobotStore(selectAuthority);
  const pushLog = useRobotStore((s) => s.pushLog);
  const connection = useRobotStore((s) => s.connection);
  const servoBus = useRobotStore(selectServoBus);

  const [streamTs, setStreamTs] = useState(() => Date.now());
  const [jogMode, setJogMode] = useState(false);
  const [aimPos, setAimPos] = useState<{ x: number; y: number } | null>(null);
  const [dragging, setDragging] = useState(false);
  const aimPadRef = useRef<HTMLDivElement>(null);
  const mjpegRetryRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const camCfg = manifest?.modules.camera;
  const servoCfg = manifest?.modules.servo_bus.servos;
  const panCfg = servoCfg?.pan;
  const tiltCfg = servoCfg?.tilt;

  const panMin = panCfg?.min_deg ?? -135;
  const panMax = panCfg?.max_deg ?? 135;
  const tiltMin = tiltCfg?.min_deg ?? -45;
  const tiltMax = tiltCfg?.max_deg ?? 60;

  const controlsDisabled = estop || authority === 'locked';

  // --- MJPEG stream URL with cache-buster ---
  const mjpegUrl = streamUrl(host, streamTs);

  // Refresh streamTs when connection transitions to 'connected'
  useEffect(() => {
    if (connection === 'connected') {
      setStreamTs(Date.now());
    }
  }, [connection]);

  // Debounced MJPEG retry on error
  const handleMjpegError = useCallback(() => {
    if (mjpegRetryRef.current) return; // already scheduled
    mjpegRetryRef.current = setTimeout(() => {
      mjpegRetryRef.current = null;
      setStreamTs(Date.now());
    }, 1500);
  }, []);

  // Cleanup retry timer on unmount
  useEffect(() => {
    return () => {
      if (mjpegRetryRef.current) clearTimeout(mjpegRetryRef.current);
    };
  }, []);

  // --- Aim pad: convert pixel position to degrees ---
  const pixelToDeg = useCallback(
    (clientX: number, clientY: number) => {
      const el = aimPadRef.current;
      if (!el) return null;
      const rect = el.getBoundingClientRect();
      const nx = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
      const ny = Math.max(0, Math.min(1, (clientY - rect.top) / rect.height));
      const pan = panMin + nx * (panMax - panMin);
      const tilt = tiltMax - ny * (tiltMax - tiltMin); // invert Y
      return { pan, tilt, nx, ny };
    },
    [panMin, panMax, tiltMin, tiltMax],
  );

  const handleAimPointerDown = (e: React.PointerEvent) => {
    if (controlsDisabled) return;
    (e.target as HTMLElement).setPointerCapture(e.pointerId);
    setDragging(true);
    const pos = pixelToDeg(e.clientX, e.clientY);
    if (pos) {
      setAimPos({ x: pos.nx, y: pos.ny });
      sendPose(pos.pan, pos.tilt);
    }
  };

  const handleAimPointerMove = (e: React.PointerEvent) => {
    if (!dragging || controlsDisabled) return;
    const pos = pixelToDeg(e.clientX, e.clientY);
    if (pos) {
      setAimPos({ x: pos.nx, y: pos.ny });
      sendPose(pos.pan, pos.tilt);
    }
  };

  const handleAimPointerUp = () => {
    setDragging(false);
    flushPose();
  };

  // --- WASD jog ---
  const jogRef = useRef<{ pan: number; tilt: number }>({ pan: 0, tilt: 0 });
  const jogIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null);

  useEffect(() => {
    if (!jogMode) return;

    // Sync jogRef from latest servo_bus telemetry so WASD starts from actual position
    const servos = servoBus?.servos;
    if (servos) {
      const pan = servos.pan?.deg;
      const tilt = servos.tilt?.deg;
      if (pan !== undefined) jogRef.current.pan = pan;
      if (tilt !== undefined) jogRef.current.tilt = tilt;
    }

    const JOG_SPEED = 30; // degrees per second
    const STEP = JOG_SPEED / 20; // 20 Hz updates

    const keys = new Set<string>();

    const keydown = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;
      const k = e.key.toLowerCase();
      if (['w', 'a', 's', 'd', 'arrowup', 'arrowdown', 'arrowleft', 'arrowright'].includes(k)) {
        keys.add(k);
        e.preventDefault();
      }
    };
    const keyup = (e: KeyboardEvent) => {
      keys.delete(e.key.toLowerCase());
    };

    jogIntervalRef.current = setInterval(() => {
      if (controlsDisabled) return;
      let dPan = 0;
      let dTilt = 0;
      if (keys.has('a') || keys.has('arrowleft')) dPan -= STEP;
      if (keys.has('d') || keys.has('arrowright')) dPan += STEP;
      if (keys.has('w') || keys.has('arrowup')) dTilt += STEP;
      if (keys.has('s') || keys.has('arrowdown')) dTilt -= STEP;
      if (dPan !== 0 || dTilt !== 0) {
        jogRef.current.pan = Math.max(panMin, Math.min(panMax, jogRef.current.pan + dPan));
        jogRef.current.tilt = Math.max(tiltMin, Math.min(tiltMax, jogRef.current.tilt + dTilt));
        sendPose(jogRef.current.pan, jogRef.current.tilt);
      }
    }, 50);

    window.addEventListener('keydown', keydown);
    window.addEventListener('keyup', keyup);

    return () => {
      window.removeEventListener('keydown', keydown);
      window.removeEventListener('keyup', keyup);
      if (jogIntervalRef.current) clearInterval(jogIntervalRef.current);
    };
  }, [jogMode, controlsDisabled, panMin, panMax, tiltMin, tiltMax, sendPose]);

  // --- Actions ---
  const handleSnapshot = async () => {
    try {
      const resp = await fetch(snapshotUrl(host));
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `snapshot-${Date.now()}.jpg`;
      a.click();
      URL.revokeObjectURL(url);
      pushLog('MANUAL', 'Snapshot saved');
    } catch (err) {
      pushLog('ERR', `Snapshot failed: ${(err as Error).message}`);
    }
  };

  const handleCenter = async () => {
    try {
      await postAction(host, 'pan_tilt', 'center', { source: 'manual', params: {} });
      pushLog('MANUAL', 'Center command sent');
    } catch (err) {
      pushLog('ERR', `Center failed: ${(err as Error).message}`);
    }
  };

  const handleSweep = async () => {
    try {
      await postAction(host, 'pan_tilt', 'sweep', { source: 'manual', params: {} });
      pushLog('MANUAL', 'Sweep command sent');
    } catch (err) {
      pushLog('ERR', `Sweep failed: ${(err as Error).message}`);
    }
  };

  const camStatus = camera?.status ?? 'disabled';
  const camFps = camera?.fps;
  const camW = camera?.width ?? camCfg?.width;
  const camH = camera?.height ?? camCfg?.height;

  return (
    <div className="flex flex-col gap-2 bg-slate-900 border border-slate-800 rounded-lg p-3 flex-1 min-h-0">
      {/* Header */}
      <div className="flex items-center gap-2">
        <Video size={14} className="text-sky-400" />
        <h2 className="text-sm font-semibold text-slate-300">Vision</h2>
        <StatusBadge status={camStatus} />
        <div className="flex-1" />
        {camW && camH && (
          <span className="text-[11px] font-mono text-slate-500">
            {camW}×{camH}
            {camFps !== undefined && ` @ ${camFps.toFixed(1)} fps`}
          </span>
        )}
      </div>

      {/* MJPEG stream */}
      <div className="relative flex-1 min-h-0 bg-slate-950 rounded overflow-hidden">
        {camStatus === 'ok' ? (
          <img
            src={mjpegUrl}
            alt="Camera stream"
            className="w-full h-full object-contain"
            onError={handleMjpegError}
          />
        ) : (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 text-slate-500">
            <VideoOff size={32} />
            <span className="text-sm">
              {camStatus === 'error' ? 'Camera error' : 'Camera disabled'}
            </span>
            {camera?.error && (
              <span className="text-xs font-mono text-red-400">{camera.error}</span>
            )}
          </div>
        )}

        {/* HUD overlay */}
        <div className="absolute top-2 left-2 flex gap-2">
          {camW && camH && (
            <span className="px-1.5 py-0.5 text-[10px] font-mono bg-black/60 rounded text-slate-300">
              {camW}×{camH}
            </span>
          )}
          {camFps !== undefined && (
            <span className="px-1.5 py-0.5 text-[10px] font-mono bg-black/60 rounded text-emerald-400">
              {camFps.toFixed(1)} fps
            </span>
          )}
        </div>
      </div>

      {/* Bottom toolbar */}
      <div className="flex items-center gap-2">
        <button
          onClick={handleSnapshot}
          disabled={camStatus !== 'ok'}
          className="flex items-center gap-1 px-2 py-1.5 text-xs font-mono bg-slate-800 hover:bg-slate-700 disabled:opacity-40 disabled:cursor-not-allowed rounded transition-colors"
        >
          <Camera size={13} />
          Snapshot
        </button>
        <button
          onClick={handleCenter}
          disabled={controlsDisabled}
          className="flex items-center gap-1 px-2 py-1.5 text-xs font-mono bg-slate-800 hover:bg-slate-700 disabled:opacity-40 disabled:cursor-not-allowed rounded transition-colors"
        >
          <Crosshair size={13} />
          Center
        </button>
        <button
          onClick={handleSweep}
          disabled={controlsDisabled}
          className="flex items-center gap-1 px-2 py-1.5 text-xs font-mono bg-slate-800 hover:bg-slate-700 disabled:opacity-40 disabled:cursor-not-allowed rounded transition-colors"
        >
          <RotateCcw size={13} />
          Sweep
        </button>
        <button
          onClick={() => setJogMode(!jogMode)}
          className={`flex items-center gap-1 px-2 py-1.5 text-xs font-mono rounded transition-colors ${
            jogMode
              ? 'bg-sky-600 text-white'
              : 'bg-slate-800 hover:bg-slate-700 text-slate-300'
          }`}
        >
          <Move size={13} />
          WASD
        </button>

        <div className="flex-1" />

        {/* 2D Aim Pad */}
        <div className="flex items-center gap-2">
          <span className="text-[10px] font-mono text-slate-500">Aim Pad</span>
          <div
            ref={aimPadRef}
            className={`relative w-24 h-16 rounded border ${
              controlsDisabled
                ? 'border-slate-800 bg-slate-950 cursor-not-allowed'
                : 'border-slate-600 bg-slate-950 cursor-crosshair'
            }`}
            onPointerDown={handleAimPointerDown}
            onPointerMove={handleAimPointerMove}
            onPointerUp={handleAimPointerUp}
            onPointerLeave={handleAimPointerUp}
          >
            {/* Crosshair lines */}
            <div className="absolute left-1/2 top-0 bottom-0 w-px bg-slate-700" />
            <div className="absolute top-1/2 left-0 right-0 h-px bg-slate-700" />
            {/* Aim dot */}
            {aimPos && (
              <div
                className="absolute w-2.5 h-2.5 rounded-full bg-sky-400 border border-sky-200 transform -translate-x-1/2 -translate-y-1/2 pointer-events-none"
                style={{
                  left: `${aimPos.x * 100}%`,
                  top: `${aimPos.y * 100}%`,
                }}
              />
            )}
          </div>
        </div>
      </div>

      {jogMode && (
        <div className="text-[11px] font-mono text-sky-400 text-center">
          WASD / Arrow Keys jog active — press WASD to move
        </div>
      )}
    </div>
  );
}
