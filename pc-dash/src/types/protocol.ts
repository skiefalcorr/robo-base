/**
 * TypeScript interfaces matching shared/protocol.md (frozen API contract).
 */

// ---------------------------------------------------------------------------
// REST — Manifest
// ---------------------------------------------------------------------------

export interface RobotConfig {
  name: string;
  type: string;
  control_hz: number;
  telemetry_hz: number;
  watchdog_timeout_ms: number;
}

export interface ServoConfig {
  id: number;
  center_tick: number;
  min_deg: number;
  max_deg: number;
  default_speed: number;
  max_temp_c: number;
}

export interface ServoBusConfig {
  enabled: boolean;
  port: string;
  baudrate: number;
  servos: Record<string, ServoConfig>;
}

export interface CameraConfig {
  enabled: boolean;
  device: number;
  width: number;
  height: number;
  fps: number;
  jpeg_quality: number;
}

export interface AudioInConfig {
  enabled: boolean;
  device: number | null;
  sample_rate: number;
  channels: number;
}

export interface SystemStatsConfig {
  enabled: boolean;
}

export interface ModulesConfig {
  system_stats: SystemStatsConfig;
  servo_bus: ServoBusConfig;
  camera: CameraConfig;
  audio_in: AudioInConfig;
}

export interface ActionSchema {
  name: string;
  description: string;
  parameters: {
    type: string;
    properties: Record<string, {
      type: string;
      description?: string;
      default?: number | string | boolean;
      enum?: string[];
    }>;
    required?: string[];
  };
}

export interface ControllerInfo {
  name: string;
  actions: ActionSchema[];
}

export type Authority = 'manual' | 'llm' | 'locked';

export interface Manifest {
  robot: RobotConfig;
  modules: ModulesConfig;
  controllers: ControllerInfo[];
  authority: Authority;
  estop: boolean;
}

// ---------------------------------------------------------------------------
// REST — Actions
// ---------------------------------------------------------------------------

export interface ActionRequest {
  source: 'manual' | 'llm';
  params: Record<string, unknown>;
}

export interface ActionResponse {
  ok: boolean;
  clamped?: boolean;
  state?: Record<string, unknown>;
}

// ---------------------------------------------------------------------------
// REST — Authority / E-STOP
// ---------------------------------------------------------------------------

export interface AuthorityRequest {
  mode: Authority;
}

export interface AuthorityResponse {
  ok: boolean;
  authority: Authority;
}

export interface EstopRequest {
  source?: 'manual' | 'llm';
}

export interface EstopResponse {
  ok: boolean;
  estop: boolean;
  authority: Authority;
}

// ---------------------------------------------------------------------------
// WS — Telemetry
// ---------------------------------------------------------------------------

export type ModuleStatus = 'ok' | 'error' | 'disabled';

export interface SystemStatsTelemetry {
  status: ModuleStatus;
  cpu_pct?: number;
  ram_pct?: number;
  soc_temp_c?: number;
  wifi_rssi_dbm?: number;
  uptime_s?: number;
  error?: string;
}

export interface ServoTelemetry {
  id: number;
  deg: number;
  target_deg: number;
  load_pct: number;
  voltage_v: number;
  temp_c: number;
  torque: boolean;
}

export interface ServoBusTelemetry {
  status: ModuleStatus;
  servos?: Record<string, ServoTelemetry>;
  error?: string;
}

export interface CameraTelemetry {
  status: ModuleStatus;
  fps?: number;
  width?: number;
  height?: number;
  error?: string;
}

export interface AudioInTelemetry {
  status: ModuleStatus;
  rms_db?: number;
  peak?: number;
  clipping?: boolean;
  error?: string;
}

export interface TelemetrySnapshot {
  ts: number;
  authority: Authority;
  estop: boolean;
  modules: {
    system_stats: SystemStatsTelemetry;
    servo_bus: ServoBusTelemetry;
    camera: CameraTelemetry;
    audio_in: AudioInTelemetry;
    [key: string]: unknown;
  };
}

// ---------------------------------------------------------------------------
// WS — Control messages (Client → Server)
// ---------------------------------------------------------------------------

export interface SetPoseMessage {
  type: 'set_pose';
  pan_deg: number;
  tilt_deg: number;
  speed?: number;
  ts?: number;
}

export interface SetTorqueMessage {
  type: 'set_torque';
  servo: string;
  enabled: boolean;
}

export interface HeartbeatMessage {
  type: 'heartbeat';
  ts?: number;
}

export type ControlMessage = SetPoseMessage | SetTorqueMessage | HeartbeatMessage;

// ---------------------------------------------------------------------------
// WS — Audio stream
// ---------------------------------------------------------------------------

export interface AudioConfigMessage {
  type: 'audio_config';
  sample_rate: number;
  channels: number;
  format: 'pcm_s16le';
  chunk_samples: number;
}

// ---------------------------------------------------------------------------
// Connection state
// ---------------------------------------------------------------------------

export type ConnectionState = 'disconnected' | 'connecting' | 'connected' | 'reconnecting' | 'stale';

// ---------------------------------------------------------------------------
// Event log
// ---------------------------------------------------------------------------

export type LogLevel = 'MANUAL' | 'LLM' | 'SYS' | 'ERR';

export interface LogEntry {
  id: number;
  ts: number;
  level: LogLevel;
  message: string;
}
