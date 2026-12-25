/**
 * Central Zustand store for pc-dash.
 *
 * Holds connection state, manifest, live telemetry, 60-second history
 * buffers for sparklines, and the event log.
 */

import { create } from 'zustand';
import type {
  Authority,
  ConnectionState,
  LogEntry,
  LogLevel,
  Manifest,
  TelemetrySnapshot,
} from '../types/protocol';

// ---------------------------------------------------------------------------
// History buffer (60 seconds at telemetry_hz — we store per-second samples)
// ---------------------------------------------------------------------------

export interface HistoryPoint {
  ts: number;
  cpu_pct: number;
  soc_temp_c: number;
  rms_db: number;
}

const MAX_HISTORY = 60;

// ---------------------------------------------------------------------------
// Store shape
// ---------------------------------------------------------------------------

interface RobotState {
  // Connection
  host: string;
  connection: ConnectionState;
  pingMs: number | null;
  lastTelemetryTs: number | null;

  // Manifest
  manifest: Manifest | null;

  // Live telemetry
  telemetry: TelemetrySnapshot | null;

  // History (for sparklines)
  history: HistoryPoint[];

  // Event log
  log: LogEntry[];
  logId: number;

  // Actions
  setHost: (host: string) => void;
  setConnection: (state: ConnectionState) => void;
  setPing: (ms: number | null) => void;
  setManifest: (manifest: Manifest | null) => void;
  setTelemetry: (snapshot: TelemetrySnapshot) => void;
  pushLog: (level: LogLevel, message: string) => void;
  clearLog: () => void;
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function pushHistoryPoint(
  history: HistoryPoint[],
  snapshot: TelemetrySnapshot,
): HistoryPoint[] {
  // Downsample to 1 point per second so MAX_HISTORY=60 spans 60 seconds
  const last = history[history.length - 1];
  if (last && snapshot.ts - last.ts < 1.0) {
    return history;
  }

  const stats = snapshot.modules.system_stats;
  const audio = snapshot.modules.audio_in;

  const point: HistoryPoint = {
    ts: snapshot.ts,
    cpu_pct: stats.cpu_pct ?? 0,
    soc_temp_c: stats.soc_temp_c ?? 0,
    rms_db: audio.rms_db ?? -60,
  };

  const next = [...history, point];
  if (next.length > MAX_HISTORY) next.shift();
  return next;
}

// ---------------------------------------------------------------------------
// Store
// ---------------------------------------------------------------------------

const storedHost = localStorage.getItem('pc-dash:host') ?? 'localhost:8000';

export const useRobotStore = create<RobotState>((set, get) => ({
  host: storedHost,
  connection: 'disconnected',
  pingMs: null,
  lastTelemetryTs: null,
  manifest: null,
  telemetry: null,
  history: [],
  log: [],
  logId: 0,

  setHost: (host) => {
    localStorage.setItem('pc-dash:host', host);
    set({ host });
  },

  setConnection: (connection) => set({ connection }),

  setPing: (pingMs) => set({ pingMs }),

  setManifest: (manifest) => set({ manifest }),

  setTelemetry: (snapshot) => {
    const { history } = get();
    set({
      telemetry: snapshot,
      lastTelemetryTs: Date.now(),
      history: pushHistoryPoint(history, snapshot),
    });
  },

  pushLog: (level, message) => {
    const { log, logId } = get();
    const entry: LogEntry = {
      id: logId + 1,
      ts: Date.now(),
      level,
      message,
    };
    const nextLog = [...log, entry];
    if (nextLog.length > 200) nextLog.shift();
    set({ log: nextLog, logId: logId + 1 });
  },

  clearLog: () => set({ log: [] }),
}));

// ---------------------------------------------------------------------------
// Selectors (convenience)
// ---------------------------------------------------------------------------

export const selectAuthority = (s: RobotState): Authority =>
  s.telemetry?.authority ?? s.manifest?.authority ?? 'manual';

export const selectEstop = (s: RobotState): boolean =>
  s.telemetry?.estop ?? s.manifest?.estop ?? false;

export const selectServoBus = (s: RobotState) => s.telemetry?.modules.servo_bus;
export const selectCamera = (s: RobotState) => s.telemetry?.modules.camera;
export const selectAudioIn = (s: RobotState) => s.telemetry?.modules.audio_in;
export const selectSystemStats = (s: RobotState) => s.telemetry?.modules.system_stats;
